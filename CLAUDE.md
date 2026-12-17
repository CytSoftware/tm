# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository layout

Monorepo with two deployables:

- `backend/` — Django 6 + DRF + Channels + MCP server, Python 3.12+, managed with `uv`.
- `frontend/` — Next.js 16 (App Router) + React 19 + TanStack Query + Tailwind v4 + shadcn.

Each is deployed as a separate Dokploy app in production. `docker-compose.yml` is a local-dev/reference file only.

## Common commands

### Backend (run from `backend/`)

```bash
uv sync                                      # install deps from uv.lock
uv run python manage.py migrate               # apply migrations
uv run python manage.py runserver              # dev (note: Daphne replaces runserver — serves HTTP + WS + MCP)
uv run daphne -b 0.0.0.0 -p 8000 core.asgi:application  # prod-equivalent ASGI server
uv run python manage.py createsuperuser
uv run python manage.py makemigrations tasks
uv run python manage.py generate_recurring_tasks    # fire recurring templates whose next_run has passed
uv run python manage.py mcp_serve             # MCP over stdio (for Claude Desktop). Remote MCP is auto-served at /mcp/ by daphne.
uv run python manage.py create_mcp_oauth_app  # idempotent OAuth app bootstrap (runs from entrypoint.sh)
```

Tests: `uv run python manage.py test` (or one app, e.g. `uv run python manage.py test apps.automations`). The label is the dotted app path — `test automations` does not resolve.

### Frontend (run from `frontend/`)

```bash
npm install
npm run dev      # next dev on :3000
npm run build    # next build (standalone output)
npm run lint     # eslint
```

### Docker (local)

```bash
docker compose up --build
```

## Architecture

### One ASGI app, three protocols

`backend/core/asgi.py` is the single source of entry for Daphne. It dispatches by scope:

1. **HTTP** requests under `/mcp` → MCP Streamable HTTP app, after the auth gate in `apps/mcp_server/auth.py` (OAuth access token → personal access token → legacy static `CYT_MCP_TOKEN`). The authenticated user and its scopes are stashed **on the ASGI scope dict**, which is what tools read back per request; the `mcp_authenticated_user` ContextVar remains only for the stdio transport. See the attribution note below.
2. **WebSocket** connections → Channels `URLRouter` from `apps/tasks/routing.py` → `TaskConsumer` subscribes to `project_<id>` groups.
3. **Everything else** → standard Django HTTP (DRF + admin + OAuth URLs).

Because Daphne does not emit ASGI `lifespan` events, `asgi.py` synthesizes a startup message for the MCP app on the first `/mcp` request so its internal task group initializes. Do not remove `_ensure_mcp_lifespan`. Callers **await** a readiness `Event` that is set when the app answers `lifespan.startup.complete` — do not go back to sleeping a fixed interval: the previous version flipped an `_mcp_initialized` flag *before* starting the task and then slept 0.1s, so two requests arriving together at cold start both skipped the wait and the second hit `RuntimeError: Task group is not initialized` → 500.

### Data model (`apps/tasks/models.py`)

Core models: `Project`, `Column`, `Label`, `Task`, `View`, `RecurringTaskTemplate`, plus the Cyt OS bets trio `Bet` / `Metric` / `Checkin` (+ a `UserProfile` one-to-one for avatars).

- `Task.key` is a human-readable identifier like `CYT-001`, atomically generated per-project by `apps/tasks/id_generation.py` on first save. It is `unique=True` across the whole tracker and used as the DRF lookup field (`/api/tasks/<key>/`).
- `Task.position` is a float used for midpoint insertion within a column (LexoRank-lite). The `move` action on `TaskViewSet` and `_compute_position` in `views.py` implement drag-and-drop.
- A `post_save` signal on `Project` seeds the default Kanban columns (Backlog / Todo / In Progress / Waiting / In Review / Done / Cancelled). `Column.is_done=True` on Done is how analytics/recurring defaults find the "completed" column. `ColumnKind.WAITING` means "the ball is in someone else's court" — it is deliberately *not* `IN_PROGRESS`, so analytics never counts it as started, and it ships with a 3/7-day stale threshold since a silent counterparty is the thing you want flagged.
- `TaskComment` is a task's comment thread. Every write (REST `/api/tasks/<key>/comments/[<id>/]`, MCP `list/add/edit/delete_comment`) goes through `apps/tasks/comments.py`: author-only edit/delete, a `commented` notification to the assignees on a new comment, and a `task.commented` broadcast. `comment_count` is a subquery annotation in `base_task_queryset`.
- **Deadline reminders are automatic** (`apps/tasks/reminders.py`, no manual reminders): an open task with a deadline reminds its assignees (else its reporter) 10, 5, 3, 1 days before and on the day, at 09:00 Asia/Qatar (the day-of one moves earlier if the deadline is before 09:00), as a `reminder` notification (inbox + Web Push). The only state is `Task.deadline_reminded_until`; `Task.save()` resets it to now whenever `due_at` changes, so stages already past are skipped and a moved deadline starts over. A scan sends only the latest stage due (one catch-up after downtime), and Done/Cancelled tasks are silent. A `queryset.update(due_at=…)` bypasses the reset — write deadlines through `save()`. The scanner is an asyncio task started on the first request in `core/asgi.py` — not a thread, because the in-memory channel layer is bound to Daphne's loop.
- `View` is a saved Notion-style `filters` + `sort` preset (JSONFields). Views can be personal or `shared`.
- `RecurringTaskTemplate` is a blueprint, not a Task. Completing a generated instance does not affect the template's schedule.
- `Bet` is project-specific and belongs to a fixed **two-month period grid** anchored at 2026-07-01 (`apps/tasks/periods.py` — pure math, no stored periods; the frontend mirror is `frontend/src/lib/periods.ts`, keep them in sync). `Bet.save()` snaps any `period_start` onto the grid. `Task.bet` (SET_NULL) links a task to the bet it serves and must match the task's project (validated in `TaskWriteSerializer` + MCP; cleared on project move). A bet's `Metric`s track progress via append-only `Checkin` rows (optional numeric `value` and/or `note` — a check-in needs at least one). Bet/metric/check-in writes broadcast `bet.*` events into the project's Channels group.

### Shared filter/sort logic (`apps/tasks/query.py`)

`base_task_queryset()`, `apply_task_filters()`, `apply_task_sort()`, and `filter_and_sort_tasks()` are the **single source of truth** for task filtering and sorting. Both the DRF `TaskViewSet` (when resolving `?view=<id>`) and every MCP tool call through this module. Do not duplicate filter logic in either consumer — extend these helpers.

The filter dict shape matches what `View.filters` stores on disk (`{assignee, priority, labels, column, project, search}`). Sort entries look like `[{"field": "priority", "dir": "desc"}]`. Unknown filter keys are silently ignored so older saved views keep working.

### Real-time broadcasts (`apps/tasks/broadcast.py`)

Every DRF write path, MCP write tool, and the recurring-task generator calls `broadcast_task_event(project_id, event_type, payload)`. That pushes a `task.event` message into the `project_<id>` Channels group; `TaskConsumer` forwards it to browsers, which invalidate TanStack Query caches via `frontend/src/lib/ws.ts`.

**Cross-process catch**: Phase 1 uses the in-memory channel layer (no Redis), so the MCP stdio process and Daphne have disjoint channel layers. When `CYT_BROADCAST_URL` is set in the MCP process, `broadcast_task_event` POSTs to Daphne's `/api/internal/broadcast/` endpoint instead, which re-dispatches into Daphne's local channel layer. The endpoint requires `X-Cyt-Broadcast-Secret` to match `CYT_BROADCAST_SECRET` and refuses non-loopback callers. The consumer dispatch key must stay `task.event` because Channels converts dots to underscores when resolving the handler method name `task_event`.

### Recurring tasks (`apps/tasks/recurring.py`)

`generate_due_instances(now)` walks every active template whose `next_run_at <= now`, materializes one `Task` per missed occurrence (capped at `MAX_CATCHUP_PER_TEMPLATE = 50` per pass), advances `next_run_at`, and broadcasts `task.created`. Wrapped in `transaction.atomic()` + `select_for_update()` so concurrent calls serialize safely on SQLite.

Two triggers call this:

1. **Primary**: a systemd timer / cron running `python manage.py generate_recurring_tasks`.
2. **Safety net**: `LazyRecurringMiddleware` (in `MIDDLEWARE`) scans on HTTP requests if `RECURRING_LAZY_SCAN_INTERVAL_SECONDS` (600s) has elapsed since the last scan. Gated by a `locmem` cache entry so the hot path stays cheap.

`parse_schedule()` translates human presets (`daily`, `weekdays`, `weekly:mon,wed,fri`, `monthly:15`, etc.) into RFC-5545 RRULE strings; any string containing `FREQ=` passes through as a raw RRULE.

### MCP server (`apps/mcp_server/`)

`server.py` wires `FastMCP` tools that are thin async wrappers around sync helpers in `tools.py`, bridged via `sync_to_async`. Two transports:

- **stdio**: `python manage.py mcp_serve` — for Claude Desktop.
- **Streamable HTTP**: auto-mounted at `/mcp/` by `core/asgi.py` — for remote agents.

Authentication for the HTTP transport happens in `_handle_mcp` in `core/asgi.py`, **not** inside FastMCP — the SDK's DNS rebinding protection is disabled intentionally because we gate on the Bearer token ourselves. All credential logic lives in `apps/mcp_server/auth.py`, which accepts, in order: an OAuth access token (validated with DOT's own `AccessToken.is_valid(scopes)`, so expiry *and* scope are checked), an `McpAccessToken` personal token, then the legacy static `CYT_MCP_TOKEN`. It **fails closed**: a request with no `Authorization` header is rejected unless `MCP_ALLOW_ANONYMOUS` (defaults to `DEBUG`).

**Attribution is per-request, via the ASGI scope — not a ContextVar.** Over streamable HTTP the session manager spawns one long-lived task per session and anyio copies the context at *session-creation* time, so a module-level ContextVar is pinned to whoever opened the session and every later call on it reads that user. The SDK does thread the per-message Starlette `Request` through to tool handlers (`request_ctx`), and that `Request` wraps the very scope dict the gate annotated — so `server._get_mcp_user()` / `_get_mcp_scopes()` read `scope["cyt_mcp_user"]` / `["cyt_mcp_scopes"]` first and only fall back to the ContextVar for stdio. Don't reintroduce a ContextVar read in tool code.

Write **scope** enforcement is one choke point: `_ScopedFastMCP.call_tool` in `server.py` requires `write` for any tool not in `READ_ONLY_TOOLS`. That set lists the *reads*, so a tool added later and forgotten is guarded by default.

OAuth is `django-oauth-toolkit`. `core/urls.py` mounts only its `base_urlpatterns` — the server-rendered application/token management views are dropped (they duplicate `/settings/connections`), which is why `admin.py` sets `view_on_site = False` on `ApplicationAdmin`: `Application.get_absolute_url()` reverses one of the dropped routes. Around it:

- `core/oauth_meta.py` — single source for the public origin. Prefers `BACKEND_PUBLIC_URL`, else derives it from the request and forces HTTPS for non-loopback hosts. Used by both `.well-known` documents and the `/mcp` 401 challenge, which previously hardcoded `tm-api.cytsoftware.com`.
- `GET /.well-known/oauth-authorization-server[/mcp]` — RFC 8414. Advertises `S256` only, matching `PKCE_REQUIRED`.
- `GET /.well-known/oauth-protected-resource[/mcp]` — RFC 9728; named by the 401's `resource_metadata`.
- `POST /oauth/register/` — RFC 7591 dynamic registration. Validates redirect URIs (https, or http on loopback only, or an allowlisted custom scheme), rate-limits per IP, and **dedups public clients** so a reconnect doesn't mint another `Application` row. Confidential clients can't be deduped: DOT hashes `client_secret` on save, so an existing row's plaintext is unrecoverable — capture it *before* `save()` and return that.
- `apps/mcp_server/oauth_views.py` — `McpAuthorizationView` subclasses DOT's `AuthorizationView` and overrides exactly two things: `handle_no_permission` (redirect to the frontend login with an **absolute** `next`; Django's relative default resolves against the *frontend* origin and 404s) and `render_to_response` (redirect to `/oauth/consent` instead of DOT's template). Everything upstream is untouched, so `skip_authorization` and `REQUEST_APPROVAL_PROMPT="auto"` still short-circuit — which is what makes reconnects silent.
- `OAuthAuthorizeRequestView` backs that page. It talks to `get_oauthlib_core()` directly rather than subclassing `AuthorizationView` alongside DRF's `APIView` — `FormMixin.initial = {}` would shadow `APIView.initial()`. It re-validates from the **raw query string** on both GET and POST, so client parameters we don't model (`resource`, `nonce`, `claims`) pass through untouched and nothing echoed by the page is trusted.

`LOGIN_URL` points at the frontend (`/login`); in production `COOKIE_DOMAIN=.cytsoftware.com` lets the session cookie be shared between the frontend and backend subdomains.

#### Wiki body writes over MCP (`apps/wiki/content_ops.py`)

The wiki structure/metadata MCP tools (`create/update/delete/list/get_wiki_doc`) touch plain `Doc` rows. Writing the page **body** is different: the body is a slate-yjs CRDT and Python cannot faithfully encode it (`pycrdt` can't even bind the root `XmlText` slate-yjs uses). So the `set/append/insert_wiki_content` tools delegate Markdown↔CRDT encoding to a **frontend route** (`frontend/src/app/api/wiki/encode/route.ts`) that reuses the editor's exact `yjs` + `@slate-yjs/core` + `@platejs/markdown` (headless schema in `wiki-schema.ts`, kept in sync with `editor-kit.tsx`). The route returns an incremental update + new full state.

`apply_content` (a coroutine — it must run on Daphne's event loop) reads the current state (the live in-memory room doc if the page is open, else the `DocState` blob), calls the encoder, and on success applies the diff to the shared room doc + pushes a `create_update_message` into the `wiki_doc_<key>` group so open editors converge live, then persists the new state + snapshot and broadcasts a `wiki.updated` tree event. The HTTP MCP transport (in-process) awaits it directly; the stdio MCP process routes through `/api/internal/wiki/apply/` (loopback + `CYT_BROADCAST_SECRET`), which re-enters the loop via `async_to_sync`. Note the stock `YjsConsumer` does **not** auto-forward server-side doc mutations — the explicit `group_send` is required.

### Meetings (`apps/meetings/`, `/meetings`)

Recorded conversations pushed in by the PLAUD pipeline; people only curate them. Plan + rationale: `docs/plans/meetings.md`.

- `Meeting.stem` is the pipeline's natural key — `POST /api/meetings/` **upserts** on it (201 new / 200 refreshed). `Meeting.key` (`MTG-001`) is the human id and DRF lookup.
- **A re-push must never undo curation.** `services.upsert_meeting` always refreshes pipeline-owned fields (transcript, brief, summary, duration…), but writes title/category/project/start only on create (or while still empty, or with `overwrite_metadata`); entity and tag links are *additive* on a re-push and *exact* on a UI `PATCH`; action items merge by id and keep `done`/`task_key`. Any new field needs a deliberate home in `PIPELINE_FIELDS` or `CURATED_FIELDS`.
- People/companies are `Entity` rows (deduped by slug, then `aliases`; `merge_entities` folds duplicates and keeps the old name as an alias so the pipeline keeps resolving to the survivor). Links *between* meetings are **derived** in `related.py` from shared entities/project/tags — only explicit follow-ups are stored (`MeetingLink`).
- `query.py` is the single filter/search path (same contract as `tasks/query.py`). Search is `icontains` on purpose — no SQLite-only SQL. List/graph queries `defer()` the body columns.
- `brief_html` is stored but never serialized or rendered; the brief shown in-app is `brief_md` through `frontend/src/lib/markdown.ts` (the one `markdown-it` instance, `html: false` — don't add a second with `html: true`).
- `started_at` refuses timestamps without a UTC offset (recording stems are naive local time). `route=personal` is refused — TM is shared.
- MCP: 14 meeting tools (`upsert_meeting`, `search_meetings`, `get_meeting`, entity merge, …). The wrappers + agent-facing docstrings are in `mcp_server/server.py`; the implementations are in **`apps/meetings/mcp_tools.py`**, which adds no logic of its own — reads go through `query.py`/`related.py`, writes through `services.py`, validation through the same serializers as REST. It only translates the flat argument list (`people=[…]`, `companies=[…]`) and accepts key-or-stem / name-or-id references. `get_meeting` omits the transcript unless asked (it's huge). Pipeline contract: `docs/meetings-pipeline.md`.
- Realtime: global `meetings` Channels group at `ws/meetings/` (`scope: "meetings"` on the internal broadcast bridge); the frontend invalidates the whole `["meetings"]` query namespace.
- The graph (`components/meetings/MeetingsGraph.tsx` + `graph-layout.ts`) is SVG over a `d3-force` layout that is **ticked synchronously to completion, not animated** — stable, deterministic, and independent of `requestAnimationFrame`. Grouping is a layout concern (anchor forces + measured enclosing circles). There are deliberately no derived meeting↔meeting edges: meetings connect *through* shared person/company nodes. Category colors come from `lib/meeting-meta.ts` — only four hues pass the dataviz validator for an all-pairs form, so the other two categories use neutral inks.
- All view state (`view`, `group`, filters, open meeting `m`) lives in the URL. `manage.py seed_demo_meetings` (DEBUG only) fills a dev DB with a realistic web of meetings.

### CRM (`apps/crm/`, `/crm`)

Each opportunity is a **lead** on a fixed board; what happened on it is a thread of **updates**. Plan + rationale: `docs/plans/crm.md`.

- **People and companies are `meetings.Entity`** — no second contact table. Contact fields: `position`, `company`, `phone`, `linkedin_url`, `website`, `wiki_slug`, emails (`EntityEmail`, unique). Any new `Entity` field needs a line in `meetings.services.merge_entities`, which also repoints leads and update tags.
- `Lead`: company, `project` (which of our businesses), `stage` from the fixed `LeadStage` (mirror: `STAGES` in `lib/crm-meta.ts`), notes, `lost_reason`. Won/Lost stamp `closed_at`. New keys are `LEAD-NNN`; v1 rows kept `DEAL-NNN`.
- `Update`: `lead` (optional), `kind`, `body`, `occurred_at`, `people` (their side), `users` (ours, default the author), `meeting` (linked recording), `task` (what they need next). Needs a lead or at least one person. Meetings reach a lead's thread **only** through an update with `meeting` set ("Post to lead…" on the meeting page, or `post_update(meeting=…)`) — not derived.
- **What they need next is a task the update files** (`Update.task`, one-to-one, on the CRM side so `Task` stays CRM-free) in the lead's project, via `services.post_update(next_step=…)` — which runs the normal task side effects. Requires a lead with a project. A lead's next step is its soonest open one (`query.open_steps`); `services.set_step_done` ticks it off. No inbox or CRM project. Every task serializes `sources` (`TaskReadSerializer.get_sources`: the lead via `crm_update`, meetings via `meeting_links`, both pre-joined in `tasks/query.base_task_queryset`), shown as chips on the board card and task panel.
- **Derived, not stored** (`crm/query.py`): "in the CRM" (`IN_CRM` — on a lead, tagged, or employer has a lead), last update, a lead's next step. Contact lists default to `IN_CRM`; a search reaches every entity.
- MCP: 12 tools — `search_leads`, `get_lead`, `upsert_lead`, `delete_lead`, `post_update`, `edit_update`, `delete_update`, `complete_next_step`, `list_crm_activity`, `search_contacts`, `get_contact`, `upsert_contact` — wrappers in `server.py`, implementations in `apps/crm/mcp_tools.py` (translation only). Realtime: global `crm` group at `ws/crm/`, sent via `broadcast_to_group`.
- **Scope = TM projects.** Every list (`query.py`, REST, MCP) takes `project` (id/prefix/name); contacts are scoped through their leads. An unknown project matches nothing (MCP raises). The page keeps it in `?p=<prefix>`.
- **Money and entitlement** (CRM → Billing / Licences): `Payment` (title, company, project, type, amount, `due_on`, `paid_on`, optional lead/licence) and `Licence` (product title, company, project, `starts_on`/`ends_on`, optional lead). Status is **derived**, never stored: payment paid/overdue/upcoming, licence upcoming/active/expiring/ended + `renewed` (a later licence for the same company and title; ended and not renewed = lapsed). A licence's payments inherit its title/company/project/lead (`services.save_payment`), a licence can be created with its payment plan in one transaction, and a renewal is a *new* licence. Both use `on_delete=PROTECT` on company, so `merge_entities` repoints them. Amounts are QAR. Dev data: `DEBUG=1 manage.py seed_demo_crm`.

### Reports (`apps/reports/`, `/reports`)

Bot-written HTML pages (weekly insights, prospect searches…). A routine publishes with the MCP tool `publish_report`; people only read. A new recurring report is a new routine — no TM change.

- `Report` is title / summary / project / html / created_by / created_at. No series or kind: the title carries it ("Mowafeq insights – W42") and is what you search. `key` (`RPT-042`) is **derived from the id**, not stored. The HTML lives in the DB (`MAX_HTML_BYTES` = 2 MB); list reads `defer("html")`.
- `services.py` is the one read path (`visible_reports` / `get_report`, scoped like meetings: no project = staff-only) and the one write path. REST is read-only + staff delete; there is no REST create.
- **Rendering** (`frontend/src/lib/report-document.ts`): the body goes into a `srcdoc` iframe with `sandbox="allow-scripts"` and **never** `allow-same-origin`, plus a CSP `<meta>` that blocks all network. Never serve report HTML from its own URL on the API origin — opened directly it would run with the session cookie.
- **Style contract**: TM injects one stylesheet (CSS variables `--fg/--muted/--border/--card/--up/--down/--c1..--c4`, classes `.kpis/.kpi/.card/.table-wrap/.num/.tag/.chart`). `publish_report`'s docstring tells bots to use exactly these — change both together. Injection means a stylesheet edit restyles every past report.

### Automations (`apps/automations/`, `/automations`)

Runs reported by Cyt's automations (today the scripts in `CytSoftware/cyt-automations`). TM doesn't know or care what triggers a run (an event, a schedule, a person), so no UI text should name one. The scripts **push** events; TM never pulls, and nothing in TM is specific to one automation. Replaces the Hermes-backed `Routine`/`RoutineRun` (`apps/integrations/routines.py`), which stay until they are removed. Event contract: `docs/automations-events.md`.

- `Automation` (unique slug `name`) → `AutomationRun` (`run_id` from the script, unique per automation; `number` 1, 2, 3… assigned on first sight) → `AutomationStep` (unique per run by `name`; `order` = first appearance; `log` keeps its last `MAX_LOG_CHARS` = 50 000 chars).
- `POST /api/automations/events/` (`views.AutomationEventView`) takes one `start`/`step`/`end` event. Auth is a **personal access token only** (`PatAuthentication`, `cyt_mcp_…` with `write`; events act as the token's user): no session auth on that view, so a signed-in browser can't write runs and there is no CSRF surface. Missing/invalid/revoked/read-only token = 401. Because `ModuleAccessMiddleware` never sees a bearer user, the view scopes itself: `HasOperations` requires the token user's `operations` module (403 otherwise), the same module the read API needs. `services.apply_event` is the one write path: **every event upserts** the automation and run (a `step` may precede `start`; a repeated `start` never resets the run), fields not sent stay as they are, a `failed` step fails the run, `end` sets the final status. Numbering and ordering are serialized by `select_for_update` on the automation row.
- **"Lost" is derived, never stored** (`serializers.run_status` / `step_is_lost`): `running` + `last_event_at` older than `timeout_minutes` (or than a running step's `expected_minutes`). A late event revives the run. Don't add a stored `lost` status. What *is* stored is `AutomationRun.deadline_at` — the moment that rule would flip, re-set by every event (`services.run_deadline`, `None` once the run has ended) — so the lost checker can sleep until it; change both rules together.
- **Notifications** (`notify.py`): `run_started` on the first event of a new run (whatever its type) and `run_failed` on its first failure (a `failed` step, a `failed` `end`, or lost), each once per run — `start_notified_at` / `failure_notified_at` are claimed with a conditional `UPDATE` before sending, which is also why `apply_event` never full-`save()`s an existing run. Nothing on pass, nothing when a lost run comes back. Recipients: active users with `operations` (staff always) minus `Automation.muted_by` (Settings → Notifications, `GET/PUT /api/automations/subscriptions/[<name>/]`). Each gets a `Notification` row with no task (`AUTOMATION_VERBS`; the run is in `payload`, listed by `NotificationViewSet` for `operations` holders, never a webhook), the `ws/notifications/` push and a Web Push, all linking to `/automations/<name>?run=<n>&step=<step>`, which opens that step's panel (the page keeps the open step in the URL).
- **Lost checker** (`checker.py`): an asyncio task on Daphne's loop — not a thread, because notifications must reach the in-memory channel layer there. `core/asgi.py` queues it on Twisted's asyncio loop at import (so it runs at server start with no request), with the first request as a fallback under other servers. It sleeps until the earliest `deadline_at` of running, not-yet-notified runs (+1 s), notifies and claims the ones past it, and waits on an `asyncio.Event` with no timeout when there are none. `services.apply_event` calls `checker.wake(deadline)` after commit, which only wakes it when it is idle or the new deadline is earlier than the one it sleeps toward. State is all in the DB, so a restart resumes (and catches runs that went lost while down). Test `check_deadlines(now)` directly with a frozen clock.
- Read API (session, `operations` module, GET only in `API_MODULES`): `GET /api/automations/`, `/<name>/`, `/<name>/runs/` (limit/offset, newest first, steps without logs, plus `any_running`), `/steps/<id>/` (with the log). `events`, `steps` and `subscriptions` are reserved automation names because they share the URL space.
- Frontend: `app/automations/page.tsx` (one card per automation; its strip of recent runs is one `runs/?limit=10` query per card) and `app/automations/[name]/page.tsx` (stage grid; columns merged by `stageColumns` in `lib/automations.ts`). Pieces live in `components/automations/`: `StageGrid` (its own scroller for both axes, so the run column and the step names stay put — keep it that way for phones), `StepSheet` (a block opens the step in a right `Sheet`, mirrored in `?run=&step=`; log lines matching `isErrorLine` are highlighted) and `status.tsx` (every status shows an icon as well as a colour). Both pages poll every 15 s only while something is running — no socket of their own, though an arriving run notification invalidates the `["automations"]` queries (`Shell.tsx`).
- Tests: `uv run python manage.py test apps.automations`.

### Access control (`apps/tasks/access.py`)

Staff (`is_staff`/`is_superuser`, `has_full_access`) see everything. A non-staff user has two independent lists, both edited by staff on **Settings → Access** (`apps/tasks/access_views.py`, `GET /api/access/`, `PATCH /api/access/users/<id>/`): **modules** (`UserProfile.modules`) and **projects** (`Project.members`). They see a row only when they hold the module **and**, for a project-scoped module, the row's project is one of theirs. One module list per user, not per project. Anything with no project is staff-only. New users get no modules (fail closed); migration `0036` gave every existing non-staff user exactly what they had before (`meetings, reports, wiki, llm_wiki, drive`).

- **Modules** (`MODULES` in `access.py`, mirrored by `ModuleKey` in `frontend/src/lib/types.ts`): project-scoped `tasks, crm, billing, meetings, reports` (`PROJECT_SCOPED`); module-only `bets, analytics, operations` (`MODULE_ONLY` — holders see every project); `wiki, llm_wiki, drive` are a module gate in front of their own rules below (`visible_doc_ids`, `visible_knowledge_slugs`, `can_reach_drive` return nothing without the module). `user_modules(user)` / `has_module` read the profile once per request (cached on the user object).
- **`module` is a required argument** of `visible_project_ids`, `can_see_project`, `restrict_to_projects` and `scope_for_caller`, and an unknown key raises — a new call site has to say which module it serves. `member_project_ids` (membership, no module) is only for directory data such as `/api/projects/`.
- **Cross-module links are hidden on the server:** a task's `sources` show a lead only with `crm` on its project and a meeting only with `meetings`; a meeting's linked tasks need `tasks`, its CRM leads `crm`; an update's meeting needs `meetings`; a bet's task titles need `tasks` (counts stay); a payment's lead keeps its key but drops its title without `crm`. Notifications (rows, socket, email, push) only go to — and only list for — users who can see the task.
- **CRM** (`apps/crm/query.py`): every `filter_*` / `base_*` takes a keyword-only `user` (no default; `None` = operator). Leads and their updates by `crm` + project, lead-less updates staff-only, payments/licences by `billing`. Contacts are visible through a visible lead/update (or, for billing's company picker, a visible payment/licence) — searches included. Writes go through `services.check_reach`, which refuses a lead, meeting, licence, project or entity the caller can't see as "not found"; an entity is reachable (`reachable_entities`) only if the caller can see it, their own projects' CRM or billing already has it, or nobody's does yet — so one only other projects' leads, updates or bills know can't be tagged, billed or re-created by name. Tagging a person also checks their company (the tag makes it visible), and so does meeting curation when it sets a person's company. By design, a visible company's people are visible too, even ones only another project tagged: a shared client's staff are shared contacts.
- **Projects:** a wiki page without a project inherits its nearest ancestor's (`visible_doc_ids`), and pages a user created stay visible to them.
- **Drive layout** (`apps/drive/layout.py`, the one check every Drive write path uses): top level = one folder per TM project (`Project.drive_folder`, set once so a rename never orphans it; company-wide → `general/`), then a fixed category — `brand`, `sales`, `clients/<company>`, `product`, `fundraising`, `admin`, `archive` (research goes with the domain it serves). The top two levels are **locked**: uploads, new folders and moves only land inside a category or `to-be-organized/` (the "not sure" inbox). Staff see every active project and all its categories before any file exists (`views.listing`, shared by REST and MCP `drive_list`).
- **Hidden:** the pipeline folders `meetings/` (Meetings app), `sources/` (LLM-wiki ingest inbox — never move it) and `backups/`, plus junk (dotfiles, `~$` Office locks, `*.blend1`). Staff can reveal them with `?system=1`; MCP never sees them, and `drive_upload` takes `project` + `category` (or neither → `to-be-organized/`) — no raw keys. Inline content caps at ~10 MB; bigger files go `drive_request_upload` (same destination rules, shared `_drive_destination` helper → presigned PUT) → the agent `curl`s the bytes to B2 → `drive_finalize_upload` (HEAD to confirm).
- **Drive access:** per user, not per project. `DriveFile` rows grant a key — a file, or a folder ending `/` and everything inside it — to its uploader and to `shared_with` (`can_reach_drive`). Staff share from the Drive page (`/api/drive/shares/`); anyone can create folders and move what they can reach (`/api/drive/folders/`, `/api/drive/move/` and MCP `drive_move`, all through `views.move_object` — copy → verify size → delete, shares follow). Uploads never overwrite: a taken name gets ` (2)`.
- **LLM wiki:** `KnowledgePageProject` files a slug under projects. No row = staff-only. Several rows = the user must be a member of **all** of them, because one synthesized page mixes facts.
- **Fail closed:** `ModuleAccessMiddleware` checks every `/api/` request against `API_MODULES` — `(prefix, module | (any-of modules) | None, methods)`, **longest prefix first** (so `/api/crm/payments/` needs `billing` though `/api/crm/leads/` needs `crm`). An unlisted prefix is refused, so a new endpoint is staff-only until listed. Staff-only by design: project/column/staleness configuration, webhooks, GitHub settings, MCP token/OAuth management, Drive shares, report delete, event-source/service setup, editing/running routines and reading their transcripts (a routine runs as Hermes, outside any module), and `/api/access/`. The frontend mirror is `ROUTE_MODULES` + `hasModule` in `frontend/src/lib/auth.ts`; it only hides nav and redirects, it is not the enforcement.
- **MCP mirrors the UI.** `TOOL_MODULES` in `server.py` maps every tool a non-staff account may call to its module (`None` = any signed-in user); `_ScopedFastMCP.call_tool` refuses a tool that isn't listed (staff-only by default) or whose module the caller lacks, naming the module. Every listed tool scopes by the caller: helpers take `mcp_user` and filter through `scope_for_caller` / `visible_*` / the CRM `user` argument, and a key in an invisible project reads as "not found" (`mcp_user=None` is a user-less operator credential — legacy token, stdio — and stays unrestricted). A new employee-facing tool must pass `mcp_user=_get_mcp_user()` from its wrapper *and* be added to `TOOL_MODULES`. `knowledge_write(projects=[...])` files the page in `KnowledgePageProject`; non-staff must pass their own projects.
- New read paths must go through these helpers (`restrict_to_projects`, `visible_*`). Sockets close with 4403 without the module: the project socket needs `tasks` + membership (bets-only users get no live bet updates), `meetings` needs `meetings`, `crm` needs `crm` or `billing`, the wiki sockets `wiki`; notifications are always open. The global sockets still broadcast bare keys to every holder of the module.

### External intake (`/api/uploads/`, `/api/external/tasks/`, `/media/`)

Mowafeq's in-app feedback creates tasks here. `POST /api/external/tasks/` (`apps/tasks/external.py`) validates, creates missing labels (project-scoped, case-insensitive match first), then calls the MCP `create_task` helper so the transition log, broadcast, notifications and webhooks match every other write path; bad references answer `400 {"detail"}`. It, `POST /api/uploads/` and `POST /api/automations/events/` are the **only** REST views that accept a personal access token (`apps/mcp_server/rest_auth.PatAuthentication`, `write` scope), set per view on purpose: `ModuleAccessMiddleware` runs before DRF auth and cannot see a bearer user, so a global PAT class would let a non-staff token past it. Both views scope by the caller themselves — `/api/external/tasks/` is listed in `API_MODULES` with no module (POST only) and resolves the project through the caller's memberships, so the feedback bot can be a plain member of the project without the `tasks` module. Uploads take any type (multipart or a streamed raw body, cap `UPLOAD_MAX_MB`); `core/media.py` serves `/media/` with Range, `nosniff`, and inline only for image/video/audio (SVG also gets `CSP: sandbox`) — everything else is an attachment, so an uploaded `.html` never renders on the API origin. It streams through an async iterator: under ASGI Django buffers a sync `FileResponse` whole.

### Frontend data flow

`frontend/src/lib/api.ts` — `apiFetch` wrapper that auto-attaches the `csrftoken` cookie on unsafe methods and uses `credentials: "include"` throughout. Seed the CSRF cookie once on boot via `ensureCsrfCookie()` → `/api/auth/csrf/`. GETs abort after 30s (`READ_TIMEOUT_MS`, override per call with `timeoutMs`, `0` = never) and throw an `ApiError` with status `0`, so a request that never settles surfaces as a query error instead of an endless spinner; writes have no timeout. Every view that renders a query's loading state should render its error state too (message + retry).

`frontend/src/app/providers.tsx` — wraps the tree in `ThemeProvider`, a single `QueryClient` with `staleTime: 30s` / `refetchOnWindowFocus: false`, `ActiveProjectProvider`, and `TooltipProvider`. Query keys live in `frontend/src/lib/query-keys.ts`.

`frontend/src/lib/ws.ts` — per-project WebSocket subscriber with exponential-backoff reconnect; on every event it invalidates `taskListKey(projectId)` + `projectKey(projectId)` so TanStack refetches the visible view. One socket is mounted per project view, not globally.

`frontend/src/hooks/use-tasks.ts` — TanStack mutations for create/update/delete/move. `useMoveTask` does optimistic drag-and-drop positioning and rolls back on error.

### Frontend scroll invariant

`frontend/src/app/layout.tsx` enforces a **hard invariant**: the page itself must never scroll. `<html>` and `<body>` are `h-full` and `body` has `overflow-hidden`; the shell is `h-dvh flex flex-col lg:flex-row`. Every flex child that contains a scrollable descendant must carry `min-h-0` (or `min-w-0` for horizontal), otherwise flex refuses to shrink below content size and the page grows. This is the single biggest source of "why is my page scrolling" bugs — do not remove these classes without verifying, at every width:

```
document.documentElement.scrollHeight === window.innerHeight
document.body.scrollWidth <= window.innerWidth
```

Use `h-dvh`, never `h-screen`: `100vh` on mobile is the height with browser chrome *retracted*, so a `h-screen` shell hides its own bottom edge behind the URL bar — and because the body can't scroll, that content is unreachable rather than scrolled-to.

### Responsive conventions (TAS-061)

The breakpoint is `lg` (1024px); `max-lg:` is the mobile variant throughout. **Prefer CSS over JS branching** — `Shell.tsx` used to switch layouts on `useMediaQuery`, which server-renders `false`, so every device painted the mobile layout first and swapped on hydration. `useIsMobile()` (`hooks/use-media-query.ts`) exists for the few places the DOM must genuinely differ and returns a `hydrated` flag for exactly that reason.

- **Density is preserved on mobile.** Don't inflate `h-7`/`size-6` controls; add the `tap-target` utility, which grows the *hit area* to 44px via a pseudo-element without changing the painted size.
- **`hover-none:`** is a custom variant for `@media (hover: none)`. Every `opacity-0 group-hover:opacity-100` / `hidden group-hover:*` affordance needs a `hover-none:` counterpart or it is unreachable on touch.
- **`pt-safe` / `pb-safe`** apply `env(safe-area-inset-*)`; anything anchored to a screen edge needs them because `viewportFit: "cover"` is set.
- **Drag and drop does not work on touch.** `@atlaskit/pragmatic-drag-and-drop`'s element adapter is the native HTML5 drag API, which never fires from touch input. The board and `/focus` register `draggable()` only under `(pointer: fine)` and offer a long-press → bottom-sheet move instead (`components/kanban/MoveTaskSheet.tsx`, `hooks/use-long-press.ts`). Any new drag surface needs the same touch counterpart.
- **Standalone routes** (no app chrome) are listed in `STANDALONE_ROUTES` in `Shell.tsx`: `/login` and `/oauth/consent`. The consent page also needs its `next` preserved when the session has expired — `Shell` round-trips the full path + query through `/login?next=…`, because the whole authorization request lives in that query string.
- **`components/ui/sheet.tsx`** (Base UI, not Radix) is the primitive for edge-anchored overlays; **`components/layout/MasterDetail.tsx`** is the two-pane list⇄detail layout used by wiki, llm-wiki, drive, and both settings rails.
- Toolbars that scroll horizontally need `shrink-0` on their buttons — `overflow-x-auto` alone just lets flex children compress.

## Environment variables

Backend (see `core/settings.py`):

- `SECRET_KEY`, `ALLOWED_HOSTS`, `DEBUG`
- `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` — comma-separated. Defaults target `http://localhost:3000`.
- `COOKIE_DOMAIN` — set to `.cytsoftware.com` in prod so session cookies work across the frontend/backend subdomain split. In prod (`DEBUG=False`) the settings automatically flip to `SameSite=None; Secure`.
- `CYT_MCP_TOKEN` — **legacy** shared Bearer for the HTTP MCP endpoint. Names no user, so writes fall back to a heuristic and user-scoped tools refuse. Prefer OAuth or a personal access token.
- `MCP_ALLOW_ANONYMOUS` — allow `/mcp` with no `Authorization` header. Defaults to `DEBUG`; an empty `CYT_MCP_TOKEN` no longer means "open".
- `BACKEND_PUBLIC_URL` — this deployment's public origin for OAuth metadata and the `/mcp` 401. Falls back to per-request derivation; set it in prod.
- `CYT_BROADCAST_SECRET` — shared secret for the cross-process broadcast bridge.
- `CYT_BROADCAST_URL` — set in the MCP stdio process so broadcasts reach Daphne via HTTP.
- `FRONTEND_URL` — used to build `LOGIN_URL` for OAuth redirects, and the default for `WIKI_ENCODE_URL`.
- `WIKI_ENCODE_URL` — frontend Markdown↔Yjs encoder route for wiki body writes (default `${FRONTEND_URL}/api/wiki/encode`). Must be reachable from the backend.
- `WIKI_ENCODE_SECRET` — shared secret the backend sends and the frontend route checks (default: falls back to `CYT_BROADCAST_SECRET`).
- `USESEND_API_KEY` — Bearer token for the [useSend](https://usesend.com) transactional email API. Empty = assignment emails disabled (skipped silently); everything else (in-app + WS notifications) still works.
- `USESEND_BASE_URL` — useSend API base (default `https://app.usesend.com`; requests POST to `${USESEND_BASE_URL}/api/v1/emails`).
- `USESEND_FROM_EMAIL` — the `from` address on assignment emails.
- `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` — base64url Web Push keys (65-byte public, raw 32-byte private). Empty private key = push disabled. Push fires only for `assigned` on a task in a Todo column, for `reminder` (`notifications.py` → `push.py`), and for automation runs starting or failing (`apps/automations/notify.py`); on by default — the app asks for permission on the first tap, and the Inbox popover turns it off (`hooks/use-push.ts`).
- `VAPID_SUBJECT` — `mailto:` or `https://` contact for push services (default `FRONTEND_URL`).
- `DB_DIR` — override the SQLite directory (so the Docker volume at `/app/db.sqlite3` persists).
- `MEDIA_DIR` — override `MEDIA_ROOT` (the on-disk upload directory). Defaults to `/app/media` inside the container — point a Dokploy volume at the chosen path to keep avatars across redeploys.
- `DJANGO_SUPERUSER_USERNAME` / `DJANGO_SUPERUSER_EMAIL` — consumed by `entrypoint.sh` for idempotent superuser creation.

Frontend:

- `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`)
- `NEXT_PUBLIC_WS_URL` (default `ws://localhost:8000`)
- `WIKI_ENCODE_SECRET` — server-only (not `NEXT_PUBLIC_`); the `/api/wiki/encode` route rejects requests whose `X-Cyt-Broadcast-Secret` header doesn't match. Empty = no check (local dev). Set it to the same value as the backend in prod.

The two `NEXT_PUBLIC_*` vars are baked in at `next build` time — the Dockerfile passes them as `ARG`s. `WIKI_ENCODE_SECRET` is read at runtime.

## Things to keep in mind

- Shared `apps/tasks/query.py` is mandatory — don't reimplement task filters in a viewset or MCP tool.
- `broadcast_task_event` is fire-and-forget and must not throw; any new write path needs a matching broadcast call to keep browsers in sync.
- `apps.tasks.notifications.notify_task_event` is the same fire-and-forget contract, for per-user `Notification` rows + the `ws/notifications/` push (verbs: `assigned`, `updated`, `moved`, `completed`, `deleted`). Every task write path that calls `broadcast_task_event` should also call this — recipients default to the task's assignees minus the acting user. It reuses `apps.tasks.broadcast`'s cross-process bridge (`broadcast_to_group`, `scope: "group"` on `/api/internal/broadcast/`) so it works from the MCP stdio process too.
- When adding a new MCP write tool, get the caller via `_get_mcp_user()` in `server.py` and pass it through to the underlying helper so writes are attributed correctly. Do **not** read `mcp_authenticated_user` directly — it is session-scoped, not request-scoped (see the MCP server section).
- Any new MCP tool that only reads must be added to `READ_ONLY_TOOLS` in `server.py`, or a read-only credential won't be able to call it. Anything omitted is treated as a write.
- `backend/apps/mcp_server/tests.py` is the one real Django test suite (`uv run python manage.py test apps.mcp_server`). Extend it when touching auth — every defect it covers shipped to production once already.
- `Task.save()` runs key generation inside a transaction only on first save; don't set `key` manually.
- Never write the wiki body (`DocState`/`content`) by re-encoding the CRDT in Python — it diverges from the editor. Route body writes through `apps.wiki.content_ops.apply_content` (→ the frontend encoder). If you add a node type to the editor, mirror it in `frontend/src/components/wiki/wiki-schema.ts` or MCP-written content will lose it.
- Phase 1 uses SQLite + `channels.layers.InMemoryChannelLayer` + `locmem` cache. Swapping to Postgres/Redis is planned — don't bake assumptions that would break the swap (e.g. SQLite-only SQL).
