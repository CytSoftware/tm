# Cyt Task Tracker

A self-hosted, Linear-style task tracker for Cyt Software's internal work — with a **first-class MCP server** so Claude Desktop, Claude Code, Cursor, and any other MCP-compatible agent can read and mutate the board in real time alongside human users. Task changes from an LLM show up live on every connected browser.

> Phase 1 — the tracker is small, focused, and runs happily on SQLite + an in-memory channel layer. It is designed to graduate to Postgres + Redis without reshaping the code.

---

## Table of contents

- [What it does](#what-it-does)
- [Architecture at a glance](#architecture-at-a-glance)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
  - [Backend](#backend)
  - [Frontend](#frontend)
  - [Docker Compose](#docker-compose)
- [Configuration](#configuration)
- [HTTP API](#http-api)
- [MCP integration](#mcp-integration)
  - [Option 1 — Remote MCP over HTTP](#option-1--remote-mcp-over-http-recommended)
  - [Option 2 — Local stdio for Claude Desktop](#option-2--local-stdio-for-claude-desktop)
  - [Available MCP tools](#available-mcp-tools)
- [Recurring tasks](#recurring-tasks)
- [Real-time updates](#real-time-updates)
- [Project layout](#project-layout)
- [Deployment](#deployment)
- [Development notes](#development-notes)

---

## What it does

- **Kanban board** with drag-and-drop columns, labels, priorities, story points, assignees, and human-readable task keys (`CYT-001`).
- **Saved views** — Notion-style filter + sort presets that can be personal or shared; powers both the UI tabs and MCP `query_view`.
- **Recurring task templates** driven by RFC-5545 RRULEs (`daily`, `weekdays`, `weekly:mon,wed,fri`, `monthly:15`, or a raw `FREQ=…` string). A generator materializes missed occurrences safely, with a per-run catch-up cap.
- **Rich task descriptions** via a TipTap editor stored as JSON.
- **Real-time sync** — every write (from DRF, from MCP, from the recurring generator) fans out to connected browsers through Django Channels; TanStack Query invalidates and refetches automatically.
- **Automations** — scripts on the GitHub Actions runner push run/step events to `/api/automations/events/`; `/automations` shows each automation's runs as a Jenkins-style stage grid with per-step logs, and everyone with `operations` is notified (bell + push) when a run starts, fails or stops reporting, unless they opt out on Settings → Notifications (contract: [`docs/automations-events.md`](docs/automations-events.md)).
- **Monitoring pages** — create tokenized webhook sources for Sentry, Uptime Kuma, or generic JSON; each source gets its own named/iconed sidebar page and persisted payload-aware columns.
- **MCP server** exposing the tracker to AI agents over Streamable HTTP (Bearer token / OAuth 2.0) or stdio (Claude Desktop).
- **OAuth 2.0** with dynamic client registration (RFC 7591) and discovery metadata (RFC 8414) so MCP clients can self-provision credentials.

---

## Architecture at a glance

```
┌─────────────────┐       HTTP/WebSocket        ┌──────────────────────────┐
│  Next.js (3000) │ ◀──────────────────────────▶│  Daphne (8000)           │
│  React 19       │                             │  core/asgi.py dispatches │
│  TanStack Query │                             │   ├─ /api/*  → DRF       │
│  shadcn / BaseUI│                             │   ├─ /mcp/*  → MCP app   │
└─────────────────┘                             │   ├─ /oauth/ → OAuth     │
                                                │   ├─ /admin/ → Admin     │
                                                │   └─ /ws/*   → Channels  │
                                                └──────────────────────────┘
                                                           │
                                                           ▼
                                            ┌─────────────────────────────┐
                                            │  SQLite  +  InMemory layer  │
                                            │  LocMem cache (Phase 1)     │
                                            └─────────────────────────────┘
                                                           ▲
                                                           │
            ┌──────────────┐     stdio      ┌─────────────────────────────┐
            │ Claude / LLM │ ──────────────▶│ manage.py mcp_serve         │
            │  MCP client  │                │  (separate process, bridges │
            └──────────────┘                │   broadcasts via HTTP POST) │
                                            └─────────────────────────────┘
```

**One ASGI app, three protocols.** Daphne runs `core/asgi.py`, which routes by scope: HTTP `/mcp` requests hit a Bearer-token gate and the MCP Streamable HTTP app, WebSocket connections flow through Channels into `TaskConsumer`, everything else goes to the normal Django HTTP stack. The MCP HTTP endpoint accepts an OAuth 2.0 Bearer (validated via `django-oauth-toolkit`), a per-user personal access token, or the legacy shared `CYT_MCP_TOKEN`; the first two name a real user, so writes are attributed to them. See `apps/mcp_server/auth.py`.

**Shared filter/sort logic.** `apps/tasks/query.py` is the single source of truth for task filtering and sorting. Both the DRF `TaskViewSet` (when resolving `?view=<id>`) and every MCP tool call through it, so a saved view produces identical results whether queried from the browser or an agent.

**Real-time fan-out.** Every write calls `broadcast_task_event()` which pushes into a `project_<id>` Channels group. Browsers subscribed to that project receive the event and invalidate their TanStack query cache, triggering a refetch.

**Cross-process bridge.** In Phase 1, stdio-mode MCP runs in a separate process from Daphne, so their in-memory Channels layers are disjoint. When `CYT_BROADCAST_URL` is set, `broadcast_task_event` POSTs to Daphne's `/api/internal/broadcast/` endpoint (authenticated with `X-Cyt-Broadcast-Secret`, restricted to loopback) which re-dispatches into Daphne's channel layer — so LLM writes still land on every browser live.

---

## Tech stack

| Layer    | Choice                                                                   |
| -------- | ------------------------------------------------------------------------ |
| Backend  | Python 3.12+, Django 6, DRF, Channels 4 (Daphne), `django-oauth-toolkit` |
| MCP      | `mcp[cli]` (FastMCP) over stdio and Streamable HTTP                      |
| Frontend | Next.js 16 (App Router, standalone), React 19, TypeScript                |
| UI       | Tailwind v4, shadcn (base-nova), Base UI, lucide-react                   |
| Data     | TanStack Query v5, TipTap v3, `@dnd-kit`                                 |
| Tooling  | `uv` for Python, `npm` for Node, ESLint                                  |
| Storage  | SQLite + `InMemoryChannelLayer` + `LocMemCache` (Phase 1)                |

---

## Getting started

Prerequisites:

- **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/)
- **Node 22+** and `npm`
- Optional: Docker + Docker Compose

### Backend

```bash
cd backend
uv sync                                    # install deps from uv.lock
uv run python manage.py migrate             # create db.sqlite3
uv run python manage.py createsuperuser     # admin user
uv run python manage.py runserver           # Channels replaces runserver with Daphne
```

The backend is now serving:

- Admin: http://localhost:8000/admin/
- API: http://localhost:8000/api/
- Swagger: http://localhost:8000/api/schema/swagger/
- MCP: http://localhost:8000/mcp/
- WebSocket: ws://localhost:8000/ws/projects/\<id\>/

To run with Daphne directly (matches production):

```bash
uv run daphne -b 0.0.0.0 -p 8000 core.asgi:application
```

### Frontend

```bash
cd frontend
npm install
npm run dev         # http://localhost:3000
```

The first time you boot, go to http://localhost:3000/login and sign in with the superuser you created. The frontend seeds a CSRF cookie via `/api/auth/csrf/` and uses session authentication.

### Docker Compose

For a one-shot local spin-up (SQLite + both services):

```bash
docker compose up --build
```

`docker-compose.yml` is a local-dev / reference file. In production each service is deployed as a separate Dokploy application.

---

## Configuration

### Backend environment variables

| Variable                               | Purpose                                                                                                       | Default                       |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------- | ----------------------------- |
| `SECRET_KEY`                           | Django secret key                                                                                             | insecure dev key              |
| `DEBUG`                                | Django debug flag (flips cookie SameSite/Secure)                                                              | `True`                        |
| `ALLOWED_HOSTS`                        | Comma list                                                                                                    | `*`                           |
| `CORS_ALLOWED_ORIGINS`                 | Comma list                                                                                                    | `http://localhost:3000`       |
| `CSRF_TRUSTED_ORIGINS`                 | Comma list                                                                                                    | `http://localhost:3000`       |
| `COOKIE_DOMAIN`                        | Cross-subdomain session cookie (e.g. `.cytsoftware.com`)                                                      | unset                         |
| `FRONTEND_URL`                         | Used to build `LOGIN_URL` for OAuth redirects                                                                 | `http://localhost:3000`       |
| `BACKEND_PUBLIC_URL`                   | This deployment's public origin, used in OAuth metadata + the `/mcp` 401. Set in prod                         | derived from request          |
| `CYT_MCP_TOKEN`                        | **Legacy** shared Bearer for `/mcp`; names no user. Prefer OAuth or a personal token                          | unset                         |
| `MCP_ALLOW_ANONYMOUS`                  | Allow `/mcp` requests with no `Authorization` header (local dev only)                                         | `DEBUG`                       |
| `CYT_BROADCAST_SECRET`                 | Shared secret for the cross-process broadcast bridge                                                          | `dev-broadcast-secret…`       |
| `CYT_BROADCAST_URL`                    | URL the stdio MCP process POSTs broadcasts to                                                                 | `http://127.0.0.1:8000/api/internal/broadcast/` |
| `DB_DIR`                               | Override SQLite directory (Docker volume mount)                                                               | `backend/`                    |
| `MEDIA_DIR`                            | Override `MEDIA_ROOT`, the upload directory (Docker volume mount)                                             | `backend/media`               |
| `UPLOAD_MAX_MB`                        | Size cap for one `/api/uploads/` file, in MB. Uploads stream to a temp file, not memory                       | `2048`                        |
| `DJANGO_SUPERUSER_USERNAME` / `EMAIL`  | Idempotent superuser creation in `entrypoint.sh`                                                              | unset                         |

### Frontend environment variables

| Variable               | Purpose                       | Default                 |
| ---------------------- | ----------------------------- | ----------------------- |
| `NEXT_PUBLIC_API_URL`  | Backend HTTP base             | `http://localhost:8000` |
| `NEXT_PUBLIC_WS_URL`   | Backend WebSocket base        | `ws://localhost:8000`   |

Both frontend vars are baked in at `next build` time (Dockerfile passes them as `ARG`s).

---

### GitHub repository linking

Install the company GitHub App on the repositories you want to connect. Configure
`GITHUB_APP_ID` and `GITHUB_PRIVATE_KEY` on the backend, then deploy it. The private
key accepts a PEM with real newlines or escaped `\n` sequences. Local development
loads quoted/multiline values from the git-ignored `backend/.env`.

Open a project's settings and select a repository under **GitHub repositories**.
The picker lists repositories from the App's active installations; **Refresh**
fetches changes to installation access. Linking always checks current GitHub
access. Multiple projects can share a repository, and a project can link several.
Existing manual mappings can use **Connect App** without losing their PR links.
Unlinking removes this project's stored PR associations, not GitHub repositories
or tasks. Workspace members can manage links, matching project permissions.

Repository discovery uses metadata-only installation tokens and a 60-second cache.
It does not need `GITHUB_CLIENT_ID` or `GITHUB_CLIENT_SECRET`; those are reserved
for the separate user account-linking flow. Existing webhooks continue using
`GITHUB_WEBHOOK_SECRET`. This step does not import existing PRs or change Reviews.

## HTTP API

The REST API is mounted at `/api/`. Endpoints are session-authenticated; unsafe methods require the `X-CSRFToken` header (the frontend reads it from the `csrftoken` cookie seeded by `/api/auth/csrf/`).

Auth:

```
GET  /api/auth/csrf/        # seed csrftoken cookie
POST /api/auth/login/       # {username, password}
POST /api/auth/logout/
GET  /api/auth/me/          # current user
PATCH /api/auth/me/         # update avatar_url
```

Resources (all standard DRF CRUD):

```
/api/projects/
/api/projects/<id>/columns/
/api/projects/<id>/labels/
/api/columns/
/api/labels/
/api/tasks/                  # ?project=<id>&view=<id>
/api/tasks/<key>/            # lookup by human key, e.g. CYT-001
/api/tasks/<key>/move/       # {column_id, before_id?, after_id?, position?}
/api/views/
/api/recurring-tasks/
/api/recurring-tasks/<id>/pause/
/api/recurring-tasks/<id>/resume/
/api/recurring-tasks/<id>/preview/   # {count}
/api/users/
/api/integrations/event-sources/              # manage monitoring pages, columns, and webhook URLs
/api/integrations/events/                     # list and update event workflow status
/api/integrations/events/summary/             # status counts for the event inbox
```

Endpoints that also accept a personal access token
(`Authorization: Bearer cyt_mcp_…`, `write` scope) instead of the session, for
server-to-server callers such as Mowafeq's in-app feedback:

```
POST /api/uploads/          # one file, any type: multipart `file`, or the raw body with
                            # Content-Disposition: attachment; filename="…"
                            # → 201 {url, name, size, content_type}
POST /api/external/tasks/   # {project, title, description?, column?, labels?, assignees?, priority?}
                            # unknown labels are created; bad references → 400 {detail}
                            # → 201 {key, id, url}
```

Automation scripts push run events with a personal access token
(`Authorization: Bearer cyt_mcp_…`, `write` scope, user with the `operations`
permission; sessions are refused) — see [`docs/automations-events.md`](docs/automations-events.md):

```
POST /api/automations/events/   # one {"type": "start"|"step"|"end", "automation", "run_id", …} event
                                # → 200 {automation, run_id, number, status[, step]}; 400 {detail, errors}; 401 bad token; 403 no operations
GET  /api/automations/                      # session: automations + last run
GET  /api/automations/<name>/runs/          # runs newest first, with steps (no logs)
GET  /api/automations/steps/<id>/           # one step with its log
GET  /api/automations/subscriptions/        # session: each automation + whether I'm notified
PUT  /api/automations/subscriptions/<name>/ # {"subscribed": bool} — Settings → Notifications
```

Uploaded files are served from `/media/` with HTTP Range support. Only images,
video and audio render inline (SVG with `Content-Security-Policy: sandbox`);
every other type is sent as a download.

Inbound source URLs accept public JSON POSTs at
`/api/integrations/event-sources/<token>/ingest/`. The unguessable token is
the credential, so treat the full URL as a secret.

Schema / docs:

```
/api/schema/               # OpenAPI 3 (drf-spectacular)
/api/schema/swagger/       # Swagger UI
```

OAuth 2.0:

```
/.well-known/oauth-authorization-server[/mcp]   # RFC 8414 discovery
/.well-known/oauth-protected-resource[/mcp]     # RFC 9728, named by the /mcp 401
/oauth/register/                                 # RFC 7591 dynamic client registration
/oauth/authorize/                                # consent hand-off to the frontend
/oauth/token/                                    # django-oauth-toolkit
/oauth/revoke_token/
/oauth/introspect/
```

All four `.well-known` routes accept an optional trailing slash and the optional
`/mcp` path suffix, since clients differ on both.

Session-authenticated management endpoints (used by the frontend):

```
GET|POST /api/oauth/authorize-request/     # describe / decide a pending consent
GET      /api/oauth/connections/           # clients holding live tokens for me
DELETE   /api/oauth/connections/<app_id>/  # revoke access + refresh + grants
GET|POST /api/mcp/tokens/                  # personal access tokens (reveal-once)
DELETE   /api/mcp/tokens/<id>/             # revoke one
```

---

## MCP integration

The MCP server exposes the task tracker to AI agents. Every write path inside an MCP tool runs inside `transaction.atomic` and fires a real-time broadcast, so LLM-driven changes show up live on browsers just like human edits.

### Option 1 — OAuth (recommended)

Nothing to copy around: the client discovers everything, registers itself, and you approve it in the browser once.

**In claude.ai / Claude Desktop** — Settings → Connectors → *Add custom connector*, and paste the MCP URL:

```
https://tm-api.cytsoftware.com/mcp
```

Then click Connect. What happens:

1. The client gets a `401` carrying `WWW-Authenticate: … resource_metadata="…"`, and follows it to `/.well-known/oauth-protected-resource/mcp`.
2. From there it finds the authorization server and reads `/.well-known/oauth-authorization-server`.
3. It self-registers via [RFC 7591](https://datatracker.ietf.org/doc/html/rfc7591) at `POST /oauth/register/` — no `client_id` to create by hand.
4. Your browser opens `/oauth/authorize/`. If you aren't signed in you land on the frontend login page and are returned here afterwards.
5. You get a consent screen naming the client and the scopes it wants. Approve it.
6. The client exchanges its code (authorization code + PKCE) and starts calling.

**Reconnects and token refreshes are silent** — no second consent screen — because an existing live token with covering scopes short-circuits the authorize step (`REQUEST_APPROVAL_PROMPT="auto"`).

Writes are attributed to the approving user (`reporter`, `created_by`), and every user-scoped tool (`list_focus`, `register_webhook`, …) works.

Manage connections at **Settings → Connections**: see which clients hold live tokens and disconnect any of them (which clears its access tokens, refresh tokens and pending grants together).

Editor clients (Cursor, VS Code, Zed) work the same way; their custom-scheme and loopback callbacks are permitted (see `ALLOWED_REDIRECT_URI_SCHEMES`).

### Option 2 — Personal access token (for headless clients)

For a client that can't open a browser — Claude Code reading `.mcp.json`, a cron job, CI. Create one at **Settings → Connections → New token**. It is shown once, is revocable, can expire, and can be scoped read-only.

```json
{
  "mcpServers": {
    "cyt-task-tracker": {
      "type": "http",
      "url": "https://tm-api.cytsoftware.com/mcp",
      "headers": {
        "Authorization": "Bearer cyt_mcp_..."
      }
    }
  }
}
```

Unlike the legacy shared token below, this identifies you — so writes are attributed correctly and the user-scoped tools work.

### Option 3 — Static `CYT_MCP_TOKEN` (legacy)

A single shared Bearer set in the environment. Still accepted, but **deprecated**: it names no user, so writes fall back to a heuristic (first superuser) and the user-scoped tools refuse to run; and it can only be rotated by redeploying. Prefer Option 1 or 2.

> `/mcp` refuses requests with no `Authorization` header unless `MCP_ALLOW_ANONYMOUS` is true (it defaults to `DEBUG`). An unset `CYT_MCP_TOKEN` no longer means "open".

### Pre-registering an OAuth client

Only needed for a client that doesn't support dynamic registration:

```bash
uv run python manage.py create_mcp_oauth_app --redirect-uri https://example.com/callback
```

(Runs idempotently from `entrypoint.sh`.) It prints a `client_id` and, on first creation only, the `client_secret`.

### Option 4 — Local stdio for Claude Desktop

```bash
uv run python manage.py mcp_serve
```

stdio has no `Authorization` header and no OAuth scopes, so it is unrestricted (running it already implies shell access to the host) and writes fall back to the same heuristic as the legacy static token: `CYT_MCP_DEFAULT_USERNAME` → first superuser → first staff → first user.

Claude Desktop config (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS):

```json
{
  "mcpServers": {
    "cyt-task-tracker": {
      "command": "/abs/path/to/backend/.venv/bin/python",
      "args": ["/abs/path/to/backend/manage.py", "mcp_serve"],
      "env": {
        "DJANGO_SETTINGS_MODULE": "core.settings",
        "CYT_BROADCAST_URL": "http://127.0.0.1:8000/api/internal/broadcast/",
        "CYT_BROADCAST_SECRET": "dev-broadcast-secret-change-me"
      }
    }
  }
}
```

The `CYT_BROADCAST_URL` var is what routes LLM-fired broadcasts through the loopback HTTP bridge into Daphne's in-memory channel layer — without it, Claude Desktop edits would land in the DB but your browser wouldn't see them update live.

### Available MCP tools

| Tool                     | Description                                                                       |
| ------------------------ | --------------------------------------------------------------------------------- |
| `list_projects`          | List all projects.                                                                |
| `list_users`             | List active users (for assignee lookups).                                         |
| `list_tasks`             | Filter by project / assignee / priority / labels / column / deadline / limit.     |
| `get_task`               | Fetch a task (+ description) by human key.                                        |
| `create_task`            | Create a task. Defaults to the first non-done column; `due_at` sets the deadline. |
| `update_task`            | Partial update — omitted fields are untouched; unknown arguments are refused.     |
| `move_task`              | Move to a column, with `"top"` / `"bottom"` / explicit `position`.                |
| `delete_task`            | Delete by human key.                                                              |
| `list_views`             | List saved views, optionally scoped to a project.                                 |
| `query_view`             | Return the tasks a saved view resolves to (same filter logic as the DRF viewset). |
| `create_recurring_task`  | Create a template. Accepts presets or raw RRULEs.                                 |
| `list_recurring_tasks`   | List templates, optionally filtered by project / active flag.                     |
| `update_recurring_task`  | Update template fields; `schedule`/`dtstart` changes recompute `next_run_at`.     |
| `pause_recurring_task`   | Deactivate a template.                                                            |
| `resume_recurring_task`  | Reactivate and recompute next run.                                                |
| `delete_recurring_task`  | Delete a template. Generated tasks remain.                                        |
| `preview_recurring_task` | Preview the next N scheduled occurrences without creating tasks.                  |

---

## Recurring tasks

Templates are RRULE-driven blueprints that generate concrete `Task` instances on schedule. Completing a generated instance does **not** advance the template's clock — the schedule is managed independently.

Schedule input accepts human-friendly presets or a raw RRULE:

```
daily                          → FREQ=DAILY
weekdays                       → FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR
weekly                         → FREQ=WEEKLY
weekly:mon,wed,fri             → FREQ=WEEKLY;BYDAY=MO,WE,FR
monthly                        → FREQ=MONTHLY
monthly:15                     → FREQ=MONTHLY;BYMONTHDAY=15
yearly                         → FREQ=YEARLY
FREQ=MONTHLY;BYSETPOS=-1;BYDAY=FR    (any raw RRULE passes through)
```

Two triggers run the generator:

1. **Primary** — a systemd timer / cron running:

   ```bash
   uv run python manage.py generate_recurring_tasks
   ```

2. **Safety net** — `LazyRecurringMiddleware` scans on HTTP requests if more than `RECURRING_LAZY_SCAN_INTERVAL_SECONDS` (default 600s) has elapsed since the last scan. Gated by a locmem cache entry so the hot path stays cheap.

A single pass caps at `MAX_CATCHUP_PER_TEMPLATE = 50` materializations per template, so a pathological `FREQ=HOURLY` template with a `dtstart` years in the past can't flood the board on its first tick — remaining occurrences fire on subsequent passes.

---

## Real-time updates

Browsers subscribe to `ws://.../ws/projects/<project_id>/`. Every write path (DRF viewset, MCP tool, recurring generator) calls `broadcast_task_event(project_id, event_type, payload)`, which fans out to the `project_<id>` group with `type="task.event"`. `TaskConsumer.task_event` forwards the payload to the browser; `frontend/src/lib/ws.ts` invalidates the TanStack cache for the project, which triggers a refetch of the active view.

Event types: `task.created`, `task.updated`, `task.moved`, `task.deleted`.

The in-memory channel layer is process-local, so the stdio MCP process uses an HTTP bridge (`/api/internal/broadcast/`) to deliver events into Daphne's layer where the browsers actually listen. The endpoint requires `X-Cyt-Broadcast-Secret` and refuses non-loopback callers.

---

## Project layout

```
tm/
├── backend/
│   ├── core/
│   │   ├── asgi.py          # three-protocol ASGI dispatcher
│   │   ├── settings.py
│   │   └── urls.py          # OAuth metadata + dynamic registration shims
│   ├── apps/
│   │   ├── tasks/
│   │   │   ├── models.py       # Project, Column, Label, Task, View, RecurringTaskTemplate
│   │   │   ├── views.py        # DRF viewsets, auth, internal broadcast
│   │   │   ├── serializers.py
│   │   │   ├── query.py        # single source of truth for task filter/sort
│   │   │   ├── recurring.py    # RRULE parsing, generator, previews
│   │   │   ├── broadcast.py    # fire-and-forget channel layer pushes + HTTP bridge
│   │   │   ├── consumers.py    # TaskConsumer (WebSocket)
│   │   │   ├── routing.py      # ws URL patterns
│   │   │   ├── middleware.py   # LazyRecurringMiddleware
│   │   │   ├── filters.py      # django-filter TaskFilter
│   │   │   ├── id_generation.py  # atomic CYT-001 key allocator
│   │   │   └── management/commands/generate_recurring_tasks.py
│   │   └── mcp_server/
│   │       ├── server.py       # FastMCP tool registration
│   │       ├── tools.py        # pure-sync tool implementations
│   │       └── management/commands/{mcp_serve.py, create_mcp_oauth_app.py}
│   ├── manage.py
│   ├── Dockerfile
│   ├── entrypoint.sh           # migrate → bootstrap OAuth app → daphne
│   └── pyproject.toml / uv.lock
├── frontend/
│   ├── src/
│   │   ├── app/                # Next.js App Router
│   │   │   ├── layout.tsx      # ⚠ hard no-page-scroll invariant (see comments)
│   │   │   ├── providers.tsx   # QueryClient + ThemeProvider + ActiveProjectProvider
│   │   │   ├── login/
│   │   │   └── board/
│   │   ├── components/
│   │   │   ├── kanban/         # Column, Card
│   │   │   ├── task/           # TaskDialog, TaskPanel, DescriptionEditor, RecurrencePicker
│   │   │   ├── list/
│   │   │   ├── views/
│   │   │   ├── project/
│   │   │   ├── label/
│   │   │   ├── layout/         # Shell, sidebar
│   │   │   └── ui/             # shadcn primitives (base-nova)
│   │   ├── hooks/              # use-tasks, use-users
│   │   └── lib/
│   │       ├── api.ts          # fetch wrapper + CSRF
│   │       ├── auth.ts
│   │       ├── ws.ts           # per-project WebSocket subscriber
│   │       ├── query-keys.ts
│   │       ├── types.ts
│   │       ├── rrule.ts
│   │       └── active-project.tsx
│   ├── next.config.ts          # output: "standalone"
│   ├── components.json         # shadcn config (style: base-nova)
│   └── Dockerfile
├── docker-compose.yml          # local reference; prod = separate Dokploy apps
└── .mcp.json                   # example MCP client config
```

---

## Deployment

Each service is deployed as an independent Dokploy application. The backend container:

1. Runs `uv run python manage.py migrate --noinput`
2. Creates a superuser from `DJANGO_SUPERUSER_USERNAME` / `DJANGO_SUPERUSER_EMAIL` (idempotent)
3. Calls `uv run python manage.py create_mcp_oauth_app` (idempotent)
4. Starts `uv run daphne -b 0.0.0.0 -p 8000 core.asgi:application`

Production quirks handled by settings:

- OAuth metadata and the `/mcp` 401 challenge name `BACKEND_PUBLIC_URL` when set, else derive the origin from the request and force `https://` for non-loopback hosts — so Traefik's http-to-backend termination doesn't leak through to MCP clients (`core/oauth_meta.py`).
- When `DEBUG=False`, session and CSRF cookies automatically flip to `SameSite=None; Secure` so the frontend (`tm.cytsoftware.com`) and backend (`tm-api.cytsoftware.com`) can share auth across subdomains. Set `COOKIE_DOMAIN=.cytsoftware.com` so both subdomains read the cookie.
- The frontend Dockerfile passes `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WS_URL` as build args so Next.js can bake them into the bundle.

---

## Development notes

- **Don't duplicate filter logic.** Both DRF and MCP go through `apps/tasks/query.py`. Extend those helpers instead of reinventing filters in a viewset or tool.
- **Every new write path needs a broadcast.** Call `broadcast_task_event(project_id, type, payload)` after any mutation, or the browser will go stale.
- **MCP write attribution.** New MCP write tools should read the authenticated user via `_get_mcp_user()` in `server.py` and pass it through — otherwise OAuth-authenticated writes land without an author.
- **Task keys are generated in `save()`.** Never set `Task.key` manually; the first save atomically allocates the next per-project counter.
- **Frontend no-page-scroll invariant.** `html`/`body` are `h-full overflow-hidden`. Every flex child containing a scrollable descendant must carry `min-h-0` (or `min-w-0` for horizontal). Violating this makes the page grow unexpectedly — see the comment block at the top of `frontend/src/app/layout.tsx`.
- **Phase 1 assumptions.** SQLite + `InMemoryChannelLayer` + `LocMemCache`. The code is written to graduate to Postgres + Redis without reshaping — don't bake in SQLite-only SQL or single-process assumptions.

### Useful commands

```bash
# Backend
uv run python manage.py migrate
uv run python manage.py makemigrations tasks
uv run python manage.py createsuperuser
uv run python manage.py generate_recurring_tasks   # fire due recurring templates
uv run python manage.py mcp_serve                   # stdio MCP for Claude Desktop
uv run python manage.py create_mcp_oauth_app        # bootstrap OAuth app

# Frontend
npm run dev
npm run build
npm run lint
```

The Reviews page lists open PRs (including drafts) from all linked repositories
through the GitHub App. The App needs **Pull requests: read** permission. Results
are cached for 60 seconds; Refresh bypasses the cache. Repository failures appear
on the page so a partial list is not mistaken for an empty queue.

Mine/Others use pending GitHub review requests and the user's mapped GitHub
username. Team requests appear in Others; team membership is not resolved.
Unassigned means no pending user or team requests, including PRs already reviewed.
Task keys referenced in the PR title, description, or branch appear as clickable
tags. PRs without task references appear too. Existing webhook task automation
continues separately; opening Reviews does not change tasks.
