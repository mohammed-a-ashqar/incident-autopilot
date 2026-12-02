"""HTTP service: Alertmanager webhook in, incidents and metrics out.

    AUTOPILOT_CONFIG=config.yaml uvicorn autopilot.app:app --port 9095
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest

from autopilot.core import Alert, Autopilot

ALERTS = Counter("autopilot_alerts_total", "Alerts received", ["status"])
ACTIONS = Counter("autopilot_actions_total", "Runbook actions", ["runbook", "executed"])
OPEN = Gauge("autopilot_open_incidents", "Open incidents")

app = FastAPI(title="Incident autopilot")
pilot = Autopilot.from_file(os.getenv("AUTOPILOT_CONFIG", "config.yaml"))


@app.post("/webhook")
def webhook(payload: dict) -> dict:
    touched = {}
    for raw in payload.get("alerts", []):
        alert = Alert.from_alertmanager(raw)
        ALERTS.labels(alert.status).inc()
        before = {i.id: len(i.actions) for i in pilot.incidents}
        inc = pilot.ingest(alert)
        if inc:
            for a in inc.actions[before.get(inc.id, 0):]:
                ACTIONS.labels(a.runbook, str(a.executed).lower()).inc()
            touched[inc.id] = inc.summary()
    OPEN.set(sum(i.open for i in pilot.incidents))
    return {"incidents": list(touched.values())}


@app.get("/incidents")
def incidents() -> dict:
    return {"stats": pilot.stats(), "incidents": [i.summary() for i in pilot.incidents]}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
