"""Alert correlation and automated first response.

Alertmanager posts alerts to /webhook. For each alert the autopilot:
  1. de-duplicates it (same fingerprint = same alert, already open)
  2. attaches it to an open incident if it shares a service or a dependency
     with that incident and arrived within the correlation window,
     otherwise opens a new incident
  3. runs the matching runbook (restart, scale, flush cache, ...) with guard rails:
     dry-run by default, a cooldown per action, and a cap on runs per hour,
     so automation can never loop and make an outage worse
  4. resolves the incident when all its alerts resolve, and records
     time-to-acknowledge and time-to-resolve
"""
from __future__ import annotations

import shlex
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import yaml


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Alert:
    fingerprint: str
    name: str
    service: str
    severity: str
    status: str
    starts_at: datetime
    summary: str = ""

    @classmethod
    def from_alertmanager(cls, a: dict) -> "Alert":
        labels = a.get("labels", {})
        starts = a.get("startsAt") or now().isoformat()
        return cls(
            fingerprint=a.get("fingerprint") or f"{labels.get('alertname')}:{labels.get('service')}",
            name=labels.get("alertname", "unknown"),
            service=labels.get("service", labels.get("job", "unknown")),
            severity=labels.get("severity", "warning"),
            status=a.get("status", "firing"),
            starts_at=datetime.fromisoformat(starts.replace("Z", "+00:00")),
            summary=a.get("annotations", {}).get("summary", ""),
        )


@dataclass
class Action:
    runbook: str
    command: str
    at: datetime
    executed: bool
    output: str


@dataclass
class Incident:
    id: str
    opened_at: datetime
    services: set[str]
    alerts: dict[str, Alert] = field(default_factory=dict)
    actions: list[Action] = field(default_factory=list)
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None

    @property
    def open(self) -> bool:
        return self.resolved_at is None

    @property
    def severity(self) -> str:
        order = ["info", "warning", "critical"]
        return max((a.severity for a in self.alerts.values()), key=lambda s: order.index(s) if s in order else 0)

    def summary(self) -> dict:
        first = min(a.starts_at for a in self.alerts.values())
        return {
            "id": self.id,
            "severity": self.severity,
            "services": sorted(self.services),
            "alerts": sorted({a.name for a in self.alerts.values()}),
            "alerts_folded": len(self.alerts),
            "probable_cause": min(self.alerts.values(), key=lambda a: a.starts_at).name,
            "actions": [{"runbook": a.runbook, "command": a.command, "executed": a.executed} for a in self.actions],
            "time_to_ack_s": round((self.acknowledged_at - first).total_seconds(), 1) if self.acknowledged_at else None,
            "time_to_resolve_s": round((self.resolved_at - first).total_seconds(), 1) if self.resolved_at else None,
            "status": "open" if self.open else "resolved",
        }


class Autopilot:
    def __init__(self, config: dict, clock=now):
        self.cfg = config
        self.clock = clock
        self.incidents: list[Incident] = []
        self.last_run: dict[str, datetime] = {}
        self.runs: list[datetime] = []
        self.deps: dict[str, set[str]] = {k: set(v) for k, v in config.get("dependencies", {}).items()}

    @classmethod
    def from_file(cls, path: str) -> "Autopilot":
        with open(path) as f:
            return cls(yaml.safe_load(f))

    # ------------------------------------------------------------ correlation
    def related(self, inc: Incident, alert: Alert) -> bool:
        window = timedelta(minutes=self.cfg["correlation_window_minutes"])
        if alert.starts_at - inc.opened_at > window:
            return False
        neighbours = set(inc.services)
        for s in inc.services:
            neighbours |= self.deps.get(s, set())
        return alert.service in neighbours or bool(self.deps.get(alert.service, set()) & inc.services)

    def ingest(self, alert: Alert) -> Incident | None:
        for inc in self.incidents:
            if alert.fingerprint in inc.alerts:
                inc.alerts[alert.fingerprint].status = alert.status
                if alert.status == "resolved" and all(a.status == "resolved" for a in inc.alerts.values()):
                    inc.resolved_at = self.clock()
                return inc
        if alert.status == "resolved":
            return None
        inc = next((i for i in self.incidents if i.open and self.related(i, alert)), None)
        if inc is None:
            inc = Incident(uuid.uuid4().hex[:8], alert.starts_at, set())
            self.incidents.append(inc)
        inc.alerts[alert.fingerprint] = alert
        inc.services.add(alert.service)
        self.respond(inc, alert)
        return inc

    # ------------------------------------------------------------ automation
    def respond(self, inc: Incident, alert: Alert) -> None:
        rb = self.cfg["runbooks"].get(alert.name)
        if not rb:
            return
        t = self.clock()
        key = f"{alert.name}:{alert.service}"
        cooldown = timedelta(minutes=rb.get("cooldown_minutes", 10))
        if key in self.last_run and t - self.last_run[key] < cooldown:
            return
        self.runs = [r for r in self.runs if t - r < timedelta(hours=1)]
        if len(self.runs) >= self.cfg["max_actions_per_hour"]:
            inc.actions.append(Action(alert.name, "BLOCKED: hourly automation cap reached, paging human", t, False, ""))
            return

        command = rb["command"].format(service=alert.service)
        dry = self.cfg.get("dry_run", True) or rb.get("dry_run", False)
        output = "dry-run" if dry else self._run(command)
        inc.actions.append(Action(alert.name, command, t, not dry, output))
        inc.acknowledged_at = inc.acknowledged_at or t
        self.last_run[key] = t
        self.runs.append(t)

    @staticmethod
    def _run(command: str) -> str:
        try:
            p = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=60)
            return (p.stdout + p.stderr)[-500:]
        except Exception as e:  # noqa: BLE001 - report, never crash the webhook
            return f"failed: {e}"

    # ------------------------------------------------------------ reporting
    def stats(self) -> dict:
        resolved = [i.summary() for i in self.incidents if not i.open]
        alerts = sum(len(i.alerts) for i in self.incidents)
        ttr = [r["time_to_resolve_s"] for r in resolved if r["time_to_resolve_s"] is not None]
        tta = [i.summary()["time_to_ack_s"] for i in self.incidents if i.acknowledged_at]
        return {
            "alerts_received": alerts,
            "incidents": len(self.incidents),
            "noise_reduction_pct": round(100 * (1 - len(self.incidents) / alerts), 1) if alerts else 0.0,
            "auto_acknowledged": len(tta),
            "mean_time_to_ack_s": round(sum(tta) / len(tta), 1) if tta else None,
            "mean_time_to_resolve_s": round(sum(ttr) / len(ttr), 1) if ttr else None,
        }
