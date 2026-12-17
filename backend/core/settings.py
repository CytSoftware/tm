"""
Django settings for the Cyt task tracker (Phase 1).

This is a local-development-first configuration. For real deployment, set
SECRET_KEY / ALLOWED_HOSTS / CORS origins via environment variables.
"""

import os as _os_bootstrap
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# PEM keys need dotenv's quoted/multiline parsing. Deployment env takes precedence.
load_dotenv(BASE_DIR / ".env", override=False, interpolate=False)

# Make `apps.tasks`, `apps.mcp_server` importable without an `apps.` prefix
# when the `apps` package is already on sys.path via Django's app loader.
# (We keep the full dotted names in INSTALLED_APPS below.)

# ``DEBUG=True`` used to be hardcoded here, which shipped to production and
# caused every request to append its SQL to ``django.db.connection.queries``
# in memory — a slow-growing leak that makes the board feel sluggish once the
# process has served a few hundred requests. Default to False; the local
# ``backend/.env`` sets ``DJANGO_DEBUG=true`` for development.
#
# Accept both ``DJANGO_*`` and the bare (``SECRET_KEY`` / ``DEBUG``) names so
# existing deployments that already set the bare versions keep working.
SECRET_KEY = (
    _os_bootstrap.environ.get("DJANGO_SECRET_KEY")
    or _os_bootstrap.environ.get("SECRET_KEY")
    or "django-insecure--ip3l6p-jti9r8s$sy!lhqi2bzw3ixrwx6(#a=%uf)rz*53+3z"
)
_debug_env = (
    _os_bootstrap.environ.get("DJANGO_DEBUG")
    or _os_bootstrap.environ.get("DEBUG")
    or "false"
)
DEBUG = _debug_env.lower() in ("1", "true", "yes")
_allowed_hosts_env = _os_bootstrap.environ.get("ALLOWED_HOSTS", "")
ALLOWED_HOSTS = (
    [h.strip() for h in _allowed_hosts_env.split(",") if h.strip()]
    if _allowed_hosts_env
    else ["*"]
)

# Trust X-Forwarded-Proto from Traefik so Django knows requests are HTTPS.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

INSTALLED_APPS = [
    # Daphne must come before django.contrib.staticfiles so that `runserver`
    # is replaced by Daphne's ASGI runner. See channels docs.
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "corsheaders",
    "channels",
    "oauth2_provider",
    # Local apps
    "apps.tasks",
    "apps.drive",
    "apps.knowledge",
    "apps.mcp_server",
    "apps.integrations",
    "apps.wiki",
    "apps.webhooks",
    "apps.meetings",
    "apps.crm",
    "apps.reports",
    "apps.automations",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Keeps non-staff users inside tasks/wiki/drive/LLM wiki/meetings.
    "apps.tasks.access.ModuleAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Safety net: catches overdue recurring templates if the system timer is not configured.
    "apps.tasks.middleware.LazyRecurringMiddleware",
    # Safety net: retries due webhook deliveries (in a daemon thread) if the
    # deliver_webhooks timer is not configured.
    "apps.webhooks.middleware.LazyWebhookRetryMiddleware",
]

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"
ASGI_APPLICATION = "core.asgi.application"

# Single-process in-memory channel layer. Fine for Phase 1 / local dev.
# Swap to channels_redis for multi-worker deployments.
CHANNEL_LAYERS = {
    "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"},
}

import os as _os_early
_db_dir = _os_early.environ.get("DB_DIR", "")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(_db_dir) / "db.sqlite3" if _db_dir else BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded media (profile pictures and service-directory logos). Daphne serves
# these directly via the /media/ route in core/urls.py — fine for these
# low-volume image uploads. MEDIA_DIR lets the deploy point a Dokploy
# volume at the upload directory so files survive redeploys (same pattern
# as DB_DIR for the SQLite file).
_media_dir = _os_early.environ.get("MEDIA_DIR", "")
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(_media_dir) if _media_dir else BASE_DIR / "media"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# ---------------------------------------------------------------------------
# Backblaze B2 (S3-compatible) — Drive + LLM-wiki object storage
# ---------------------------------------------------------------------------
# One bucket (cyt-drive), two disjoint prefixes. Everything reads from env; an
# empty endpoint/bucket disables the feature (endpoints return 503). The app key
# is the only real secret — set it in Dokploy/.env, never commit it. Drive lives
# at the bucket ROOT (B2_DRIVE_PREFIX="") so the 23 GB of existing company files
# show up; the llm-wiki/ prefix is hard-excluded from every Drive op.
B2_ENDPOINT_URL = _os_early.environ.get("B2_ENDPOINT_URL", "")
B2_REGION_NAME = _os_early.environ.get("B2_REGION_NAME", "eu-central-003")
B2_KEY_ID = _os_early.environ.get("B2_KEY_ID", "")
B2_APP_KEY = _os_early.environ.get("B2_APP_KEY", "")
B2_BUCKET_NAME = _os_early.environ.get("B2_BUCKET_NAME", "")
B2_DRIVE_PREFIX = _os_early.environ.get("B2_DRIVE_PREFIX", "")  # "" = bucket root
B2_LLM_WIKI_PREFIX = _os_early.environ.get("B2_LLM_WIKI_PREFIX", "llm-wiki/")
B2_PRESIGN_EXPIRY = int(_os_early.environ.get("B2_PRESIGN_EXPIRY", "3600"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# DRF
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 200,
}

# Meeting ingest posts a full transcript + brief in one JSON body. Django's
# 2.5 MB default is closer to a long transcript than is comfortable; match the
# ~10 MB guard the MCP tools already apply to inline payloads.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# Cap for /api/uploads/ (task description attachments, Mowafeq feedback
# recordings). Those uploads stream to a temp file, so the in-memory cap above
# does not apply to them.
UPLOAD_MAX_BYTES = int(_os_early.environ.get("UPLOAD_MAX_MB", "2048")) * 1024 * 1024

SPECTACULAR_SETTINGS = {
    "TITLE": "Cyt Task Tracker API",
    "DESCRIPTION": "Phase 1 of the Cyt internal infrastructure app.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# ---------------------------------------------------------------------------
# CORS / CSRF
# ---------------------------------------------------------------------------
# In production, set CORS_ALLOWED_ORIGINS and CSRF_TRUSTED_ORIGINS as env vars
# (comma-separated). The admin dashboard needs the backend's own origin in
# CSRF_TRUSTED_ORIGINS to accept login forms.
import os as _os

_cors_env = _os.environ.get("CORS_ALLOWED_ORIGINS", "")
CORS_ALLOWED_ORIGINS = (
    [o.strip() for o in _cors_env.split(",") if o.strip()]
    if _cors_env
    else [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]
)
CORS_ALLOW_CREDENTIALS = True

_csrf_env = _os.environ.get("CSRF_TRUSTED_ORIGINS", "")
CSRF_TRUSTED_ORIGINS = (
    [o.strip() for o in _csrf_env.split(",") if o.strip()]
    if _csrf_env
    else [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]
)

# Cross-subdomain cookie settings.
# In production (DEBUG=False), the frontend (tm.cytsoftware.com) and backend
# (tm-api.cytsoftware.com) are different origins. Cookies must use:
#   SameSite=None  — so the browser sends them on cross-origin requests
#   Secure=True    — required by browsers when SameSite=None
#   Domain=.cytsoftware.com — so both subdomains can read the cookies
# In local dev (DEBUG=True), use Lax + no domain restriction.
_cookie_domain = _os.environ.get("COOKIE_DOMAIN", "")
if _cookie_domain:
    SESSION_COOKIE_DOMAIN = _cookie_domain
    CSRF_COOKIE_DOMAIN = _cookie_domain

if DEBUG:
    SESSION_COOKIE_SAMESITE = "Lax"
    CSRF_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False
else:
    SESSION_COOKIE_SAMESITE = "None"
    CSRF_COOKIE_SAMESITE = "None"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# The frontend reads the CSRF cookie via JS, so it cannot be HttpOnly.
CSRF_COOKIE_HTTPONLY = False

# ---------------------------------------------------------------------------
# Recurring-task safety net
# ---------------------------------------------------------------------------
# Minimum interval between lazy middleware scans (seconds). The primary trigger
# is a systemd timer / cron running `python manage.py generate_recurring_tasks`;
# this middleware is only a safety net so templates still fire if that's not set up.
RECURRING_LAZY_SCAN_INTERVAL_SECONDS = 10 * 60

# Simple in-memory cache is enough for the lazy-scan timestamp in Phase 1.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "cyt-tm-local",
    }
}

# ---------------------------------------------------------------------------
# Outbound webhooks
# ---------------------------------------------------------------------------
# Per-delivery HTTP POST timeout (seconds).
WEBHOOK_DELIVERY_TIMEOUT_SECONDS = 10
# Backoff schedule: seconds until the next retry after attempt N fails
# (1m / 5m / 30m / 2h / 12h). Five entries → max 6 total attempts including
# the first, after which a delivery is terminally "failed".
WEBHOOK_RETRY_SCHEDULE_SECONDS = [60, 300, 1800, 7200, 43200]
# An endpoint auto-disables (active=False) after this many terminal failures
# in a row; any success resets the counter.
WEBHOOK_DISABLE_AFTER_CONSECUTIVE_FAILURES = 20
# Minimum interval between lazy middleware retry passes (seconds). The
# primary trigger is a timer running `python manage.py deliver_webhooks`;
# the middleware is only a safety net (and runs its pass in a daemon thread).
WEBHOOK_LAZY_SCAN_INTERVAL_SECONDS = 300

# ---------------------------------------------------------------------------
# Cross-process broadcast bridge
# ---------------------------------------------------------------------------
# Phase 1 runs the MCP server in a separate process from daphne. Because the
# in-memory channel layer is process-local, MCP-driven mutations can't reach
# the browser via the normal Channels path. The MCP process POSTs to
# /api/internal/broadcast/ instead, which uses this shared secret to
# authenticate. Rotate in production; defaults to a local-dev value here.
import os as _os

CYT_BROADCAST_SECRET = _os.environ.get(
    "CYT_BROADCAST_SECRET", "dev-broadcast-secret-change-me"
)

# ---------------------------------------------------------------------------
# GitHub integration
# ---------------------------------------------------------------------------
# Shared secret configured in the GitHub repo/App webhook settings. The
# webhook view verifies an X-Hub-Signature-256 HMAC against this value.
# Leave empty to disable the endpoint (it will reject every request with 403).
GITHUB_WEBHOOK_SECRET = _os.environ.get("GITHUB_WEBHOOK_SECRET", "")
GITHUB_APP_ID = _os.environ.get("GITHUB_APP_ID", "")
GITHUB_PRIVATE_KEY = _os.environ.get("GITHUB_PRIVATE_KEY", "").replace("\\n", "\n")

# Hermes gateway api_server, reached over the internal Docker network.
HERMES_API_URL = _os.environ.get("HERMES_API_URL", "").rstrip("/")
HERMES_API_KEY = _os.environ.get("HERMES_API_KEY", "")

# Shared Bearer for POST /api/automations/events/, sent by the automation
# scripts on the self-hosted GitHub Actions runner (cyt-automations). Empty =
# the endpoint refuses every event (401), it never opens up.
AUTOMATIONS_TOKEN = _os.environ.get("AUTOMATIONS_TOKEN", "")

# ---------------------------------------------------------------------------
# Remote MCP authentication
# ---------------------------------------------------------------------------
# LEGACY. A single shared bearer for every remote MCP client. It cannot be
# attributed to a user (writes fall back to the first superuser) and it cannot
# be revoked without redeploying, so prefer OAuth or a per-user personal access
# token (apps.mcp_server.models.McpAccessToken). Kept working for backwards
# compatibility; see MCP_ALLOW_ANONYMOUS below for the empty-value behaviour.
CYT_MCP_TOKEN = _os.environ.get("CYT_MCP_TOKEN", "")

# Scopes an OAuth access token must carry to reach /mcp at all. Write tools
# additionally require "write" (enforced in apps.mcp_server.tools).
MCP_REQUIRED_SCOPES = ["read"]

# Whether /mcp answers a request that carries no Authorization header at all.
# Historically an empty CYT_MCP_TOKEN meant "wide open" regardless of
# environment; that is only ever acceptable in local dev, so it is now tied to
# DEBUG. Set MCP_ALLOW_ANONYMOUS=true to opt back in explicitly.
# `or` rather than a get() default: docker-compose passes unset variables through
# as the empty string, which get() would happily return, so the DEBUG-derived
# default would never apply.
MCP_ALLOW_ANONYMOUS = (
    _os.environ.get("MCP_ALLOW_ANONYMOUS", "").strip()
    or ("true" if DEBUG else "false")
).lower() in ("1", "true", "yes")

# ---------------------------------------------------------------------------
# OAuth 2.0 (django-oauth-toolkit)
# ---------------------------------------------------------------------------
OAUTH2_PROVIDER = {
    "SCOPES": {
        "read": "Read your projects, tasks, wiki pages and files",
        "write": "Create, update and delete tasks, wiki pages and files",
    },
    "DEFAULT_SCOPES": ["read", "write"],
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,  # 1 hour
    "REFRESH_TOKEN_EXPIRE_SECONDS": 86400 * 30,  # 30 days
    "ROTATE_REFRESH_TOKEN": True,
    # Custom schemes let editor-based MCP clients (Cursor, VS Code, Zed)
    # complete the browser OAuth dance instead of pasting a static token.
    # Plain "http" stays in the list for loopback callbacks (Claude Code binds
    # http://127.0.0.1:<port>/callback); the DCR endpoint in core/urls.py is
    # what enforces http-means-loopback, since django-oauth-toolkit's own
    # validation only looks at the scheme.
    "ALLOWED_REDIRECT_URI_SCHEMES": [
        "https",
        "http",
        "cursor",
        "vscode",
        "vscode-insiders",
        "code",
        "windsurf",
        "zed",
    ],
    "PKCE_REQUIRED": True,
    # "auto" makes re-authorization silent: if the user already holds a live
    # token for this application covering the requested scopes, the authorize
    # view short-circuits straight to the redirect instead of asking again.
    # This is what makes reconnects and token refreshes seamless — see
    # AuthorizationView.get() in django-oauth-toolkit.
    "REQUEST_APPROVAL_PROMPT": "auto",
}

# This deployment's externally reachable origin, used to build OAuth metadata
# documents and the /mcp 401 challenge. Falls back to per-request derivation
# (see core/oauth_meta.py), but set it explicitly in production — it is the
# only source that doesn't depend on what the reverse proxy forwards.
BACKEND_PUBLIC_URL = _os.environ.get("BACKEND_PUBLIC_URL", "")

# When OAuth needs login, redirect to the frontend login page. The authorize
# view (apps.mcp_server.oauth_views.McpAuthorizationView) overrides Django's
# default `next` handling to send an *absolute* backend URL, because the
# frontend resolves relative paths against its own origin.
FRONTEND_URL = _os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
_frontend_url = FRONTEND_URL  # retained: referenced further down for WIKI_ENCODE_URL
LOGIN_URL = f"{FRONTEND_URL}/login"

# ---------------------------------------------------------------------------
# Wiki Markdown ↔ Yjs encoder (frontend route)
# ---------------------------------------------------------------------------
# Wiki page bodies are slate-yjs CRDTs whose encoding lives in JS. MCP content
# writes POST Markdown to this frontend route, which reuses the editor's exact
# yjs/@slate-yjs/core to produce byte-compatible CRDT updates. Gated by a shared
# secret (defaults to the broadcast secret). Override the URL if the frontend is
# reachable at a non-default address from the backend.
WIKI_ENCODE_URL = _os.environ.get(
    "WIKI_ENCODE_URL", f"{_frontend_url}/api/wiki/encode"
)
WIKI_ENCODE_SECRET = _os.environ.get("WIKI_ENCODE_SECRET", CYT_BROADCAST_SECRET)

# ---------------------------------------------------------------------------
# useSend (transactional email — assignment notifications)
# ---------------------------------------------------------------------------
# Empty USESEND_API_KEY disables sending entirely (apps.tasks.emails no-ops).
USESEND_API_KEY = _os.environ.get("USESEND_API_KEY", "")
USESEND_BASE_URL = _os.environ.get("USESEND_BASE_URL", "https://app.usesend.com")
USESEND_FROM_EMAIL = _os.environ.get("USESEND_FROM_EMAIL", "")

# ---------------------------------------------------------------------------
# Web Push (PWA notifications)
# ---------------------------------------------------------------------------
# Base64url keys (raw 32-byte private, 65-byte uncompressed public). Empty
# private key disables push (apps.tasks.push no-ops). Push services (Apple in
# particular) reject a VAPID subject that isn't mailto: or https://.
VAPID_PUBLIC_KEY = _os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = _os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = _os.environ.get("VAPID_SUBJECT", FRONTEND_URL)
