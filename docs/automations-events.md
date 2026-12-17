# Pushing automation runs into Task Manager

For whoever maintains the automation scripts (`CytSoftware/cyt-automations`,
the self-hosted GitHub Actions runner, client `tools/tm.py`). This is the
contract they push against. TM never pulls, and nothing in TM knows any one
automation: it shows whatever events arrive, grouped by automation and run, at
`/automations`.

## 1. Token

Events are authenticated with a TM **personal access token** and act as that
token's user (today: Ali). There is no shared secret and no TM env var.

1. In TM, signed in as that user: **Settings → Connections → Personal access
   tokens → New token**. Name it `cyt-automations`, pick an expiry (or
   "Never expires"), and keep **Allow changes (write access)** checked — a
   read-only token is refused. The token (`cyt_mcp_…`) is shown once; copy it.
2. The user must hold the **operations** permission (staff always do; for
   anyone else, staff grant it on **Settings → Access**). Without it every
   event answers 403.
3. Store it in **Infisical**, project **cyt-automations**, as `TM_TOKEN`, next
   to `TM_URL=https://tm-api.cytsoftware.com`. Never commit it.

To rotate: create a new token, update `TM_TOKEN` in Infisical, then revoke the
old one on the same Settings page. Revoking takes effect immediately.

## 2. Send an event

```
POST /api/automations/events/
Authorization: Bearer <TM_TOKEN>        # cyt_mcp_…, write scope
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
| `automation` | all | Required. Lowercase slug: `a-z`, `0-9`, `-`, `_`, starting with a letter or digit, ≤ 100 chars. `events`, `steps` and `subscriptions` are reserved. |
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
- `401` — missing, invalid, expired, revoked or read-only token (or not a `cyt_mcp_…` token).
- `403` — the token's user lacks the `operations` permission.

A browser session cannot post events: the endpoint accepts personal access tokens only.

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
- Every event re-stores the moment the run would turn lost (its deadline: last
  event + `timeout_minutes`, or + a running step's `expected_minutes` if that
  is sooner). An ended run has none.

## 4. Notifications

TM notifies people about runs, so nobody has to keep `/automations` open:

| When | Title | Body |
| --- | --- | --- |
| The **first event of a new run** reaches TM, whatever its type | `mowafeq-release #4 started` | the run's `title`, e.g. `v2.17.0` |
| The run's **first failure**: a step `failed`, or an `end` with `failed` | `mowafeq-release #4 failed` | `manual: <that step's message>` (else the `end` message) |
| The run **goes lost** (no event before its deadline) | `mowafeq-release #4 stopped reporting` | `last heard 1h 30m ago, during manual` |

- **Nothing** when a run passes, and nothing when a lost run comes back.
- **At most once per run for each**: a run notifies "started" once and
  "failed / stopped reporting" once — whichever happens first. A lost run that
  comes back and later fails doesn't notify again.
- Lost is noticed by a checker inside the TM backend that sleeps until the
  earliest deadline of the running runs, so it fires about a second after the
  deadline, with nobody looking, and resumes after a restart. With no run
  running it does nothing.
- Each notification lands in the bell (inbox) and as a Web Push, and opens the
  automation's page with the run's step panel open
  (`/automations/mowafeq-release?run=4&step=manual`).
- **Who:** everyone who can see Automations (the `operations` permission;
  staff always). Each person can turn any automation off on **Settings →
  Notifications** (every automation TM has seen is listed, on by default).
  The token's user is notified like anyone else.

What this means for scripts: send `start` (with a `title`) as early as
possible, give long steps an `expected_minutes`, and put the reason in a
failed step's `message` — it is the first thing people read. Sending events
with an old `at` (e.g. replaying a queue) can make a run look lost — and
notify — between two of them if they are further apart than its timeout.

## 5. Minimal client

```python
import json, os, urllib.request
from datetime import datetime, timezone

def tm_event(type_, automation, **fields):
    body = {"type": type_, "automation": automation, "run_id": os.environ["GITHUB_RUN_ID"],
            "at": datetime.now(timezone.utc).isoformat(), **fields}
    req = urllib.request.Request(
        f"{os.environ['TM_URL']}/api/automations/events/",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['TM_TOKEN']}",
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
