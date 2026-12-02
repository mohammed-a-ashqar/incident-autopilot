"""Replay a realistic alert storm (a database outage) and print what the on-call engineer receives.

    python replay.py
"""
import json
from datetime import datetime, timedelta, timezone

from autopilot.core import Alert, Autopilot

t0 = datetime(2026, 11, 30, 9, 12, tzinfo=timezone.utc)
clock = {"t": t0}
pilot = Autopilot.from_file("config.yaml")
pilot.clock = lambda: clock["t"]


def event(minute, name, service, severity="critical", status="firing"):
    clock["t"] = t0 + timedelta(minutes=minute)
    return Alert(f"{name}:{service}", name, service, severity, status, t0 + timedelta(minutes=minute))


storm = [
    (0, "PostgresConnectionsHigh", "postgres", "critical"),
    (1, "HighErrorRate", "api", "critical"),
    (1, "LatencyP95High", "api", "warning"),
    (2, "QueueBacklog", "worker", "warning"),
    (2, "HighErrorRate", "web", "critical"),
    (3, "HighErrorRate", "api", "critical"),        # repeat notification, folded
    (4, "LatencyP95High", "web", "warning"),
    (40, "DiskAlmostFull", "billing", "warning"),   # unrelated: separate incident
]
for minute, name, svc, sev in storm:
    pilot.ingest(event(minute, name, svc, sev))

for name, svc, minute in [("PostgresConnectionsHigh", "postgres", 9), ("HighErrorRate", "api", 10),
                          ("LatencyP95High", "api", 10), ("QueueBacklog", "worker", 11),
                          ("HighErrorRate", "web", 11), ("LatencyP95High", "web", 12),
                          ("DiskAlmostFull", "billing", 44)]:
    pilot.ingest(event(minute, name, svc, status="resolved"))

for inc in pilot.incidents:
    print(json.dumps(inc.summary(), indent=2))
print("\nSTATS", json.dumps(pilot.stats(), indent=2))
