# Pushing automation runs into Task Manager

For whoever maintains the automation scripts (`CytSoftware/cyt-automations`,
the self-hosted GitHub Actions runner, client `tools/tm.py`). This is the
contract they push against. TM never pulls, and nothing in TM knows any one
automation: it shows whatever events arrive, grouped by automation and run, at
`/automations`.

## 1. Token

One shared secret, set on **both** sides:

- TM backend: environment variable `AUTOMATIONS_TOKEN` (Dokploy → the backend
  app → Environment). Empty or unset = the endpoint refuses every event (401).
- The runner: the same value, e.g. a GitHub Actions secret exposed as
  `TM_AUTOMATIONS_TOKEN`, plus `TM_URL=https://tm-api.cytsoftware.com`.

Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
Rotating it means changing both and redeploying the backend.

## 2. Send an event

```
POST /api/automations/events/
Authorization: Bearer <AUTOMATIONS_TOKEN>
Content-Type: application/json
```

One event per request. Three types:

```json
{"type": "start", "automation": "mowafeq-release", "run_id": "49935341354", "title": "v2.17.0", "url": "https://github.com/CytSoftware/cyt-automations/actions/runs/49935341354", "timeout_minutes": 90, "at": "2026-12-17T10:00:00Z"}
{"type": "step", "automation": "mowafeq-release", "run_id": "49935341354", "step": "whats-new", "status": "running", "message": "Drafting the notes", "link": "thr_…", "log": "…", "expected_minutes": 15, "at": "2026-12-17T10:01:00Z"}
{"type": "end", "automation": "mowafeq-release", "run_id": "49935341354", "status": "passed", "message": "Released", "at": "2026-12-17T10:30:00Z"}
```

| Field | Events | Rules |
| --- | --- | --- |
| `type` | all | `start`, `step` or `end`. Required. |
| `automation` | all | Required. Lowercase slug: `a-z`, `0-9`, `-`, `_`, starting with a letter or digit, ≤ 100 chars. `events` and `steps` are reserved. |
| `run_id` | all | Required, ≤ 200 chars. The script's id for the run (use `GITHUB_RUN_ID`). Unique per automation. |
| `at` | all | Optional, default now. ISO 8601 **with** a UTC offset (`Z` or `+03:00`); a naive timestamp is refused. A time in the future is clamped to now. |
| `title` | start | Optional, ≤ 200 chars, e.g. the version. |
| `url` | start | Optional http(s) URL, ≤ 1000 chars, e.g. the GitHub run page. |
| `timeout_minutes` | start | Optional integer 1–10080, default 60. |
| `step` | step | Required, ≤ 100 chars. The step name; also its column in the UI. |
| `status` | step | `running`, `passed`, `failed` or `skipped`. Optional: a new step without it is `running`; an existing one keeps its status. |
| `status` | end | Required: `passed` or `failed`. |
| `message` | step, end | Optional short text; anything past 1000 chars is cut. |
| `link` | step | Optional string ≤ 500 chars (a bb thread id, a URL…). URLs render as links. |
| `log` | step | Optional. **Replaces** the stored log (send the whole log, not a delta); TM keeps its last 50 000 characters. |
| `expected_minutes` | step | Optional integer 1–10080, or `null` to clear. |

Unknown fields are ignored.

### Responses

- `200` — the run as TM now sees it:
  `{"automation": "mowafeq-release", "run_id": "49935341354", "number": 4, "status": "running", "step": {"name": "whats-new", "order": 1, "status": "running"}}`
  (`step` only for step events).
- `400` — bad input, not stored: `{"detail": "status: \"bogus\" is not a valid choice.", "errors": {"status": ["…"]}}`.
- `401` — missing or wrong token, or `AUTOMATIONS_TOKEN` unset on TM.

A reporting failure should never fail the automation itself: log it and carry on.

## 3. What TM does with it

- **Everything upserts.** The automation and the run are created by the first
  event that names them, whatever its type. A `step` may arrive before `start`;
  `start` may arrive several times (several processes of one run) and never
  resets the run — it only sets the fields it carries, and moves the run's start
  earlier if its `at` is earlier. Fields an event leaves out are unchanged.
- Runs are numbered `#1, #2, …` per automation in the order TM first sees them.
- Steps are ordered by first appearance in the run.
- A step `running` sets its start time (if not set yet) and clears its end; a
  final status (`passed`/`failed`/`skipped`) sets its end time (a repeated final
  status keeps the first).
- A step `failed` fails the run and sets its end time. `end` sets the run's
  final status and end time (it has the last word). Events after the end still
  update steps.
- Every event moves the run's and the automation's `last_event_at` forward.
- **Lost** is not stored. A run still `running` whose `last_event_at` is older
  than its `timeout_minutes`, or — while a step with `expected_minutes` is
  running — older than that, shows as `lost` (amber); so does that running
  step. Any later event brings it back. So: send `step … running` with
  `expected_minutes` before a long step, and re-send it (e.g. with the log so
  far) if the step can run past that.

## 4. Minimal client

```python
import json, os, urllib.request
from datetime import datetime, timezone

def tm_event(type_, automation, **fields):
    body = {"type": type_, "automation": automation, "run_id": os.environ["GITHUB_RUN_ID"],
            "at": datetime.now(timezone.utc).isoformat(), **fields}
    req = urllib.request.Request(
        f"{os.environ['TM_URL']}/api/automations/events/",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['TM_AUTOMATIONS_TOKEN']}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)
    except Exception as exc:  # never fail the automation over reporting
        print(f"tm: {type_} event not recorded: {exc}")

tm_event("start", "mowafeq-release", title="v2.17.0", timeout_minutes=90)
tm_event("step", "mowafeq-release", step="classify", status="running", expected_minutes=5)
tm_event("step", "mowafeq-release", step="classify", status="passed", log="…")
tm_event("end", "mowafeq-release", status="passed")
```
