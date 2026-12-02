from datetime import datetime, timedelta, timezone

from autopilot.core import Alert, Autopilot

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
CFG = {
    "dry_run": True,
    "correlation_window_minutes": 15,
    "max_actions_per_hour": 2,
    "dependencies": {"api": ["postgres"], "web": ["api"]},
    "runbooks": {"HighErrorRate": {"command": "restart {service}", "cooldown_minutes": 10}},
}


def make():
    clock = {"t": T0}
    return Autopilot(CFG, clock=lambda: clock["t"]), clock


def alert(name, svc, minute=0, status="firing"):
    return Alert(f"{name}:{svc}", name, svc, "critical", status, T0 + timedelta(minutes=minute))


def test_dependent_alerts_become_one_incident():
    p, _ = make()
    p.ingest(alert("PostgresDown", "postgres"))
    p.ingest(alert("HighErrorRate", "api", 1))
    p.ingest(alert("HighErrorRate", "web", 2))
    assert len(p.incidents) == 1
    assert p.incidents[0].summary()["probable_cause"] == "PostgresDown"


def test_unrelated_or_late_alerts_open_new_incident():
    p, _ = make()
    p.ingest(alert("PostgresDown", "postgres"))
    p.ingest(alert("DiskFull", "billing", 1))
    p.ingest(alert("HighErrorRate", "api", 30))
    assert len(p.incidents) == 3


def test_duplicates_are_folded():
    p, _ = make()
    p.ingest(alert("HighErrorRate", "api"))
    p.ingest(alert("HighErrorRate", "api"))
    assert len(p.incidents) == 1 and len(p.incidents[0].alerts) == 1


def test_runbook_respects_cooldown_and_hourly_cap():
    p, clock = make()
    p.ingest(alert("HighErrorRate", "api"))
    inc = p.incidents[0]
    assert inc.actions[0].command == "restart api"
    p.respond(inc, alert("HighErrorRate", "api"))  # inside cooldown: skipped
    assert len(inc.actions) == 1
    clock["t"] += timedelta(minutes=11)
    p.respond(inc, alert("HighErrorRate", "api"))  # second run allowed
    clock["t"] += timedelta(minutes=11)
    p.respond(inc, alert("HighErrorRate", "api"))  # hourly cap of 2 reached
    assert inc.actions[-1].command.startswith("BLOCKED")


def test_incident_resolves_and_reports_times():
    p, clock = make()
    p.ingest(alert("HighErrorRate", "api"))
    clock["t"] = T0 + timedelta(minutes=7)
    p.ingest(alert("HighErrorRate", "api", status="resolved"))
    s = p.incidents[0].summary()
    assert s["status"] == "resolved" and s["time_to_resolve_s"] == 420
