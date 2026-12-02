# incident-autopilot

Alertmanager webhook service that **correlates alert storms into incidents and runs the first response automatically**, with guard rails so automation can never make an outage worse.

```
Prometheus ─► Alertmanager ─► /webhook ─► de-duplicate ─► correlate by service dependencies ─► runbook (dry-run / execute)
                                                                                                  │
Grafana ◄──────────────────────────────── /metrics (alerts, incidents, actions) ◄──────────────────┘
```

## Result: replay of a database outage (`python replay.py`)

| metric | value |
|---|---|
| alerts received | 7 |
| incidents opened | **2** |
| noise reduction | **71.4 %** |
| incidents acknowledged automatically | 2 of 2 |
| mean time to acknowledge | **30 s** |
| mean time to resolve | 8 min |

`PostgresConnectionsHigh`, the `api` and `web` 5xx alerts, latency and the worker queue backlog become **one** incident, because `config.yaml` declares that `api` and `worker` depend on `postgres` and `web` depends on `api`. The earliest alert is reported as the probable cause. An unrelated `DiskAlmostFull` on `billing` 40 minutes later opens its own incident.

## Guard rails

* `dry_run: true` by default: commands are recorded, not executed, until each runbook is reviewed
* a cooldown per runbook and service (no restart loops)
* `max_actions_per_hour`: after the cap, the action is replaced by `BLOCKED ... paging human`
* runbooks are argument lists run without a shell

## What is in the repo

| path | purpose |
|---|---|
| `autopilot/core.py` | correlation, runbooks, MTTA / MTTR |
| `autopilot/app.py` | FastAPI webhook, `/incidents`, Prometheus `/metrics` |
| `config.yaml` | dependencies, runbooks (`kubectl rollout restart / undo / scale`) |
| `deploy/prometheus/alerts.yml` | alert rules: 5xx rate, p95 latency, queue backlog, Postgres connections, crash loops, disk |
| `deploy/alertmanager.yml`, `deploy/grafana/` | routing to the webhook, dashboard |
| `docker-compose.yml` | autopilot + Prometheus + Alertmanager + Grafana |

## Run

```bash
pip install -r requirements.txt
pytest -q
python replay.py
uvicorn autopilot.app:app --port 9095       # or: docker compose up
```
