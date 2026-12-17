"""The lost checker: notifies when a running run goes quiet past its deadline.

Every event stores the run's ``deadline_at`` (``services.run_deadline``: last
event + ``timeout_minutes``, or + a running step's ``expected_minutes``). This
loop sleeps until the earliest ``deadline_at`` among running runs that haven't
had their failure notification, wakes, sends ``run_lost`` for each run now past
it (claiming ``failure_notified_at`` first, so never twice), and sleeps again.
With no running run it waits on an event and does nothing.

An incoming event wakes it early (:func:`wake`) only when its deadline is
earlier than the one the loop is sleeping toward, or when the loop is idle.
A later event that pushes a deadline back needs no wake-up: the loop wakes at
the old time, finds nothing due, and sleeps until the new earliest.

It runs as an asyncio task on Daphne's loop (``core.asgi`` starts it when the
server starts), not a thread: the notification's ``async_to_sync(group_send)``
must land on the loop the in-memory channel layer lives on, as with
``apps.tasks.reminders``. All state is in the database, so after a restart the
first pass picks up every running run, including ones that went lost while
the server was down.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from asgiref.sync import sync_to_async
from django.db import close_old_connections
from django.db.models import Min
from django.utils import timezone

from . import notify
from .models import AutomationRun, RunStatus

logger = logging.getLogger(__name__)

#: Slack after a deadline before checking, so the run reads as lost too
#: (``run_status`` uses a strict "older than").
GRACE_SECONDS = 1
#: After a failed pass (e.g. the database was locked), try again this soon.
RETRY_SECONDS = 60

_loop: asyncio.AbstractEventLoop | None = None
_wake: asyncio.Event | None = None
_task: asyncio.Task | None = None
#: The deadline the loop sleeps toward; ``None`` while idle or mid-pass.
_sleeping_until: datetime | None = None


def _watched():
    return AutomationRun.objects.filter(
        status=RunStatus.RUNNING, failure_notified_at__isnull=True, deadline_at__isnull=False
    )


def check_deadlines(now: datetime | None = None) -> datetime | None:
    """Notify every running run past its deadline. Returns the next deadline
    to wake for, or ``None`` when no running run is left to watch."""
    now = now or timezone.now()
    for run in _watched().filter(deadline_at__lt=now).select_related("automation"):
        # Claim first: an event that just moved the deadline (or ended the
        # run), or a concurrent pass, makes this match nothing.
        claimed = _watched().filter(pk=run.pk, deadline_at__lt=now).update(failure_notified_at=now)
        if claimed:
            notify.run_lost(run, now)
    return _watched().aggregate(next=Min("deadline_at"))["next"]


def _pass() -> datetime | None:
    close_old_connections()
    return check_deadlines()


async def run_checker() -> None:
    global _sleeping_until
    while True:
        _sleeping_until = None
        _wake.clear()
        try:
            next_at = await sync_to_async(_pass)()
        except Exception:
            logger.exception("Automation deadline check failed")
            next_at = timezone.now() + timedelta(seconds=RETRY_SECONDS)
        _sleeping_until = next_at
        timeout = None if next_at is None else max(0.0, (next_at - timezone.now()).total_seconds()) + GRACE_SECONDS
        try:
            await asyncio.wait_for(_wake.wait(), timeout)
        except TimeoutError:
            pass


def start() -> None:
    """Start the loop on the running event loop. Idempotent."""
    global _loop, _wake, _task
    if _task is not None:
        return
    _loop = asyncio.get_running_loop()
    _wake = asyncio.Event()
    _task = _loop.create_task(run_checker())


def wake(deadline_at: datetime | None) -> None:
    """Called after an event commits, from any thread. A no-op outside the
    server (tests, the MCP stdio process) and when the loop already wakes in
    time."""
    if _loop is None or deadline_at is None:
        return
    sleeping_until = _sleeping_until
    if sleeping_until is not None and deadline_at >= sleeping_until:
        return
    _loop.call_soon_threadsafe(_wake.set)
