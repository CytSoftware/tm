"""Automatic deadline reminders.

Every open task with a deadline reminds its assignees (or, with none, its
reporter) 10, 5, 3 and 1 days before the deadline and on the day, at 09:00
company time — the day-of reminder moves earlier if the deadline itself is
before 09:00. Each reminder is a ``reminder`` notification through
:func:`apps.tasks.notifications.notify_task_event`: inbox row, live socket
push and Web Push.

``Task.deadline_reminded_until`` is the only state: stages at or before it
are handled. ``Task.save`` resets it to *now* whenever ``due_at`` changes, so
a task set due in 4 days skips its 10- and 5-day stages, and a moved
deadline starts over from the stages still ahead. A scan sends only the
latest stage that has come up, so downtime yields one catch-up, not a burst.
Tasks in Done/Cancelled stay silent.

The scanner runs as an asyncio task on Daphne's loop (started lazily from
``core.asgi``). It must not be a plain thread: the in-memory channel layer is
bound to Daphne's loop, and ``sync_to_async`` is what lets the notification's
``async_to_sync(group_send)`` land back on it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.db import close_old_connections
from django.utils import timezone

from .models import ColumnKind, NotificationVerb, Task
from .notifications import notify_task_event

logger = logging.getLogger(__name__)

STAGES = (10, 5, 3, 1, 0)  # days before the deadline
REMIND_AT = time(9, 0)
# Same zone as apps.crm.services.DEFAULT_TZ: where the people setting deadlines are.
COMPANY_TZ = ZoneInfo("Asia/Qatar")
SCAN_INTERVAL_SECONDS = 60
_CLOSED = (ColumnKind.DONE, ColumnKind.CANCELLED)


def stage_times(due_at: datetime) -> list[tuple[int, datetime]]:
    """``(days_before, when)`` for each stage, earliest first."""
    due_day = due_at.astimezone(COMPANY_TZ).date()
    return [
        (days, min(datetime.combine(due_day - timedelta(days=days), REMIND_AT, COMPANY_TZ), due_at))
        for days in STAGES
    ]


def fire_deadline_reminders(now: datetime | None = None) -> int:
    """Send the latest stage that came up since each task was last handled."""
    now = now or timezone.now()
    candidates = (
        Task.objects.filter(
            deadline_reminded_until__isnull=False,
            # A stage is never more than STAGES[0] + 1 days before the deadline
            # and never after it; the day of slack lets a missed day-of catch up.
            due_at__gt=now - timedelta(days=1),
            due_at__lte=now + timedelta(days=STAGES[0] + 1),
        )
        .exclude(column__kind__in=_CLOSED)
        .select_related("project", "column", "reporter")
        .prefetch_related("assignees")
    )
    sent = 0
    for task in candidates:
        due = [
            days
            for days, when in stage_times(task.due_at)
            if task.deadline_reminded_until < when <= now
        ]
        if not due:
            continue
        # Claim first: a concurrent scan's update matches nothing and skips.
        # .update() leaves updated_at alone — a reminder isn't an edit.
        claimed = Task.objects.filter(
            pk=task.pk, deadline_reminded_until=task.deadline_reminded_until
        ).update(deadline_reminded_until=now)
        if not claimed:
            continue
        notify_task_event(
            task,
            None,
            NotificationVerb.REMINDER,
            recipients=list(task.assignees.all()) or [task.reporter],
            payload={"days_left": min(due), "due_at": task.due_at.isoformat()},
        )
        sent += 1
    return sent


def _scan() -> None:
    close_old_connections()
    sent = fire_deadline_reminders()
    if sent:
        logger.info("Sent %d deadline reminder(s)", sent)


async def run_reminder_loop(interval: int = SCAN_INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await sync_to_async(_scan)()
        except Exception:
            logger.exception("Deadline reminder scan failed")
