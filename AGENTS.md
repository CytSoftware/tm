# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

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
uv run python manage.py mcp_serve             # MCP over stdio (for Codex Desktop). Remote MCP is auto-served at /mcp/ by daphne.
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

1. **HTTP** requests under `/mcp` → MCP Streamable HTTP app, after the auth gate in `apps/mcp_server/auth.py` (OAuth access token → personal access token → legacy static `CYT_MCP_TOKEN`). The authenticated user and its scopes are stashed **on the ASGI scope dict** and read back per request by `server._get_mcp_user()`; the `mcp_authenticated_user` ContextVar is only for stdio (over streamable HTTP it is session-scoped, not request-scoped). See CLAUDE.md for the full picture.
2. **WebSocket** connections → Channels `URLRouter` from `apps/tasks/routing.py` → `TaskConsumer` subscribes to `project_<id>` groups.
3. **Everything else** → standard Django HTTP (DRF + admin + OAuth URLs).

Because Daphne does not emit ASGI `lifespan` events, `asgi.py` synthesizes a startup message for the MCP app on the first `/mcp` request so its internal task group initializes. Do not remove `_ensure_mcp_lifespan`.

### Data model (`apps/tasks/models.py`)

Core models: `Project`, `Column`, `Label`, `Task`, `View`, `RecurringTaskTemplate`, plus the Cyt OS bets trio `Bet` / `Metric` / `Checkin` (+ a `UserProfile` one-to-one for avatars).

- `Task.key` is a human-readable identifier like `CYT-001`, atomically generated per-project by `apps/tasks/id_generation.py` on first save. It is `unique=True` across the whole tracker and used as the DRF lookup field (`/api/tasks/<key>/`).
- `Task.position` is a float used for midpoint insertion within a column (LexoRank-lite). The `move` action on `TaskViewSet` and `_compute_position` in `views.py` implement drag-and-drop.
- A `post_save` signal on `Project` seeds the default Kanban columns (Backlog / Todo / In Progress / In Review / Done). `Column.is_done=True` on Done is how analytics/recurring defaults find the "completed" column.
- `TaskComment` is a task's comment thread. Every write (REST `/api/tasks/<key>/comments/[<id>/]`, MCP `list/add/edit/delete_comment`) goes through `apps/tasks/comments.py`: author-only edit/delete, a `commented` notification to the assignees on a new comment, and a `task.commented` broadcast. `comment_count` is a subquery annotation in `base_task_queryset`.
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

- **stdio**: `python manage.py mcp_serve` — for Codex Desktop.
- **Streamable HTTP**: auto-mounted at `/mcp/` by `core/asgi.py` — for remote agents.

Authentication for the HTTP transport is done in `_handle_mcp` in `core/asgi.py`, **not** inside FastMCP — the SDK's built-in DNS rebinding protection is disabled intentionally because we gate on the Bearer token ourselves.

OAuth is handled by `django-oauth-toolkit` mounted at `/oauth/`, plus two shim views in `core/urls.py`:

- `GET /.well-known/oauth-authorization-server` — RFC 8414 metadata (forces HTTPS when behind a reverse proxy for non-localhost hosts).
- `POST /oauth/register/` — RFC 7591 dynamic client registration, so MCP clients can self-provision a `client_id`/`client_secret`.

`LOGIN_URL` points at the frontend (`/login`) so OAuth's "not logged in" redirect hands off cleanly; in production, `COOKIE_DOMAIN=.cytsoftware.com` lets the session cookie be shared between frontend and backend subdomains.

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

Staff (`is_staff`/`is_superuser`) see everything. Non-staff users are employees: they see only the wiki, Drive, LLM wiki and meetings — **never tasks** (no board, palette, quick-add, or linked tasks on meetings) — and inside those only what is granted. All grants are edited in the Django admin.

- **Projects:** `Project.members` gates meetings and wiki pages. Anything with no project is staff-only. A wiki page without a project inherits its nearest ancestor's (`visible_doc_ids`), and pages a user created stay visible to them.
- **Drive layout** (`apps/drive/layout.py`, the one check every Drive write path uses): top level = one folder per TM project (`Project.drive_folder`, set once so a rename never orphans it; company-wide → `general/`), then a fixed category — `brand`, `sales`, `clients/<company>`, `product`, `fundraising`, `admin`, `archive` (research goes with the domain it serves). The top two levels are **locked**: uploads, new folders and moves only land inside a category or `to-be-organized/` (the "not sure" inbox). Staff see every active project and all its categories before any file exists (`views.listing`, shared by REST and MCP `drive_list`).
- **Hidden:** the pipeline folders `meetings/` (Meetings app), `sources/` (LLM-wiki ingest inbox — never move it) and `backups/`, plus junk (dotfiles, `~$` Office locks, `*.blend1`). Staff can reveal them with `?system=1`; MCP never sees them, and `drive_upload` takes `project` + `category` (or neither → `to-be-organized/`) — no raw keys. Inline content caps at ~10 MB; bigger files go `drive_request_upload` (same destination rules, shared `_drive_destination` helper → presigned PUT) → the agent `curl`s the bytes to B2 → `drive_finalize_upload` (HEAD to confirm).
- **Drive access:** per user, not per project. `DriveFile` rows grant a key — a file, or a folder ending `/` and everything inside it — to its uploader and to `shared_with` (`can_reach_drive`). Staff share from the Drive page (`/api/drive/shares/`); anyone can create folders and move what they can reach (`/api/drive/folders/`, `/api/drive/move/` and MCP `drive_move`, all through `views.move_object` — copy → verify size → delete, shares follow). Uploads never overwrite: a taken name gets ` (2)`.
- **LLM wiki:** `KnowledgePageProject` files a slug under projects. No row = staff-only. Several rows = the user must be a member of **all** of them, because one synthesized page mixes facts.
- **Fail closed:** `NonStaffAccessMiddleware` refuses every `/api/` prefix not in `NON_STAFF_API`, so a new endpoint is staff-only until listed. The frontend mirror is `NON_STAFF_ROUTES` in `frontend/src/lib/auth.ts`; it only hides nav and redirects, it is not the enforcement.
- **MCP mirrors the UI.** `_ScopedFastMCP.call_tool` refuses any tool outside `NON_STAFF_TOOLS` for a non-staff account, and every tool in that set scopes by the caller: tool helpers take `mcp_user` and filter through `scope_for_caller` / `visible_*` (`mcp_user=None` is a user-less operator credential — legacy token, stdio — and stays unrestricted). A new employee-facing tool must pass `mcp_user=_get_mcp_user()` from its wrapper *and* be added to `NON_STAFF_TOOLS`. `knowledge_write(projects=[...])` files the page in `KnowledgePageProject`; non-staff must pass their own projects.
- New read paths must go through these helpers (`restrict_to_projects`, `visible_*`). The project socket refuses non-members (close code 4403); the global `meetings`/`wiki` sockets still broadcast bare keys to everyone.

### External intake (`/api/uploads/`, `/api/external/tasks/`, `/media/`)

Mowafeq's in-app feedback creates tasks here. `POST /api/external/tasks/` (`apps/tasks/external.py`) validates, creates missing labels (project-scoped, case-insensitive match first), then calls the MCP `create_task` helper so the transition log, broadcast, notifications and webhooks match every other write path; bad references answer `400 {"detail"}`. It, `POST /api/uploads/` and `POST /api/automations/events/` are the **only** REST views that accept a personal access token (`apps/mcp_server/rest_auth.PatAuthentication`, `write` scope), set per view on purpose: `NonStaffAccessMiddleware` runs before DRF auth and cannot see a bearer user, so a global PAT class would let a non-staff token past it. Both views scope by the caller themselves — `/api/external/tasks/` is listed in `NON_STAFF_API` (POST only) and resolves the project through the caller's memberships, so the feedback bot can be a plain member of the project. Uploads take any type (multipart or a streamed raw body, cap `UPLOAD_MAX_MB`); `core/media.py` serves `/media/` with Range, `nosniff`, and inline only for image/video/audio (SVG also gets `CSP: sandbox`) — everything else is an attachment, so an uploaded `.html` never renders on the API origin. It streams through an async iterator: under ASGI Django buffers a sync `FileResponse` whole.

### Frontend data flow

`frontend/src/lib/api.ts` — `apiFetch` wrapper that auto-attaches the `csrftoken` cookie on unsafe methods and uses `credentials: "include"` throughout. Seed the CSRF cookie once on boot via `ensureCsrfCookie()` → `/api/auth/csrf/`. GETs abort after 30s (`READ_TIMEOUT_MS`, override per call with `timeoutMs`, `0` = never) and throw an `ApiError` with status `0`, so a request that never settles surfaces as a query error instead of an endless spinner; writes have no timeout. Every view that renders a query's loading state should render its error state too (message + retry).

`frontend/src/app/providers.tsx` — wraps the tree in `ThemeProvider`, a single `QueryClient` with `staleTime: 30s` / `refetchOnWindowFocus: false`, `ActiveProjectProvider`, and `TooltipProvider`. Query keys live in `frontend/src/lib/query-keys.ts`.

`frontend/src/lib/ws.ts` — per-project WebSocket subscriber with exponential-backoff reconnect; on every event it invalidates `taskListKey(projectId)` + `projectKey(projectId)` so TanStack refetches the visible view. One socket is mounted per project view, not globally.

`frontend/src/hooks/use-tasks.ts` — TanStack mutations for create/update/delete/move. `useMoveTask` does optimistic drag-and-drop positioning and rolls back on error.

### Frontend scroll invariant

`frontend/src/app/layout.tsx` enforces a **hard invariant**: the page itself must never scroll. `<html>` and `<body>` are `h-full` and `body` has `overflow-hidden`; the shell is `h-screen flex flex-col`. Every flex child that contains a scrollable descendant must carry `min-h-0` (or `min-w-0` for horizontal), otherwise flex refuses to shrink below content size and the page grows. This is the single biggest source of "why is my page scrolling" bugs — do not remove these classes without verifying `document.documentElement.scrollHeight === window.innerHeight`.

## Environment variables

Backend (see `core/settings.py`):

- `SECRET_KEY`, `ALLOWED_HOSTS`, `DEBUG`
- `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` — comma-separated. Defaults target `http://localhost:3000`.
- `COOKIE_DOMAIN` — set to `.cytsoftware.com` in prod so session cookies work across the frontend/backend subdomain split. In prod (`DEBUG=False`) the settings automatically flip to `SameSite=None; Secure`.
- `CYT_MCP_TOKEN` — **legacy** shared Bearer for the HTTP MCP endpoint; names no user. Prefer OAuth or a personal access token.
- `MCP_ALLOW_ANONYMOUS` — allow `/mcp` with no `Authorization` header. Defaults to `DEBUG`; an empty `CYT_MCP_TOKEN` no longer means "open".
- `BACKEND_PUBLIC_URL` — public origin for OAuth metadata and the `/mcp` 401; set it in prod.
- `CYT_BROADCAST_SECRET` — shared secret for the cross-process broadcast bridge.
- `CYT_BROADCAST_URL` — set in the MCP stdio process so broadcasts reach Daphne via HTTP.
- `FRONTEND_URL` — used to build `LOGIN_URL` for OAuth redirects, and the default for `WIKI_ENCODE_URL`.
- `WIKI_ENCODE_URL` — frontend Markdown↔Yjs encoder route for wiki body writes (default `${FRONTEND_URL}/api/wiki/encode`). Must be reachable from the backend.
- `WIKI_ENCODE_SECRET` — shared secret the backend sends and the frontend route checks (default: falls back to `CYT_BROADCAST_SECRET`).
- `USESEND_API_KEY` — Bearer token for the [useSend](https://usesend.com) transactional email API. Empty = assignment emails disabled (skipped silently); everything else (in-app + WS notifications) still works.
- `USESEND_BASE_URL` — useSend API base (default `https://app.usesend.com`; requests POST to `${USESEND_BASE_URL}/api/v1/emails`).
- `USESEND_FROM_EMAIL` — the `from` address on assignment emails.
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
- When adding a new MCP write tool, get the caller via `_get_mcp_user()` in `server.py` and pass it through so writes are attributed correctly. Do **not** read `mcp_authenticated_user` directly.
- Any new read-only MCP tool must be added to `READ_ONLY_TOOLS` in `server.py`; anything omitted is treated as a write and requires the `write` scope.
- `Task.save()` runs key generation inside a transaction only on first save; don't set `key` manually.
- Never write the wiki body (`DocState`/`content`) by re-encoding the CRDT in Python — it diverges from the editor. Route body writes through `apps.wiki.content_ops.apply_content` (→ the frontend encoder). If you add a node type to the editor, mirror it in `frontend/src/components/wiki/wiki-schema.ts` or MCP-written content will lose it.
- Phase 1 uses SQLite + `channels.layers.InMemoryChannelLayer` + `locmem` cache. Swapping to Postgres/Redis is planned — don't bake assumptions that would break the swap (e.g. SQLite-only SQL).
