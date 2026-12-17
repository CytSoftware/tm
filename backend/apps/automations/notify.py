"""Notifications about automation runs: in the bell and as a Web Push.

Two kinds, each at most once per run (``AutomationRun.start_notified_at`` /
``failure_notified_at``, claimed by the caller before calling in here):

* ``run_started`` — the first event TM sees of a new run, whatever its type.
* ``run_failed`` — the run's first failure: a ``failed`` step, a ``failed``
  ``end``, or going lost (from ``checker.py``). Nothing when a run passes, and
  nothing when a lost run comes back.

Recipients: every active user holding ``operations`` (staff always) who hasn't
muted the automation on Settings → Notifications. Each gets a ``Notification``
row (no task; the run is in ``payload``), the live ``ws/notifications/`` push
and a Web Push, all linking to the automation page with the step panel open.

Same contract as :func:`apps.tasks.notifications.notify_task_event`: never
raises into the caller.
"""

from __future__ import annotations

import logging
from datetime import datetime
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.tasks.access import has_module
from apps.tasks.broadcast import broadcast_to_group
from apps.tasks.models import Notification, NotificationVerb
from apps.tasks.notifications import user_group_name
from apps.tasks.push import send_push

from .models import AutomationRun, AutomationStep, StepStatus

logger = logging.getLogger(__name__)


def deep_link(name: str, number: int, step: str | None) -> str:
    """The automation page with this run's step panel open."""
    query = {"run": number, **({"step": step} if step else {})}
    return f"/automations/{name}?{urlencode(query)}"


def recipients(automation) -> list:
    muted = set(automation.muted_by.values_list("pk", flat=True))
    users = get_user_model().objects.filter(is_active=True).exclude(pk__in=muted).order_by("pk")
    return [user for user in users if has_module(user, "operations")]


def format_silence(seconds: float) -> str:
    """``45m``, ``2h 10m``, ``3d 4h``."""
    minutes = max(0, int(seconds // 60))
    days, rest = divmod(minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h" if hours else f"{days}d"
    if hours:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    return f"{minutes}m"


def _steps(run: AutomationRun) -> list[AutomationStep]:
    return list(run.steps.defer("log").order_by("order"))


def _send(run: AutomationRun, verb: str, title: str, body: str, step: str | None, **extra) -> None:
    try:
        automation = run.automation
        url = deep_link(automation.name, run.number, step)
        payload = {
            "automation": automation.name,
            "run": run.number,
            "step": step,
            "title": title,
            "body": body,
            "url": url,
            **extra,
        }
        users = recipients(automation)
        rows = Notification.objects.bulk_create(
            Notification(recipient=user, verb=verb, task_title=title[:300], payload=payload) for user in users
        )
        for row in rows:
            broadcast_to_group(
                user_group_name(row.recipient_id),
                "notify.event",
                {
                    "type": "notification",
                    "id": row.id,
                    "verb": row.verb,
                    "task_key": "",
                    "task_title": row.task_title,
                    "project": None,
                    "actor": None,
                    "payload": payload,
                    "read_at": None,
                    "created_at": (row.created_at or timezone.now()).isoformat(),
                },
            )
            send_push(user_id=row.recipient_id, title=title, body=body, url=url)
    except Exception:  # pragma: no cover - defensive, like notify_task_event
        logger.exception("automation notification failed (run=%s verb=%s)", run.pk, verb)


def _label(run: AutomationRun) -> str:
    return f"{run.automation.name} #{run.number}"


def run_started(run: AutomationRun, step: AutomationStep | None = None) -> None:
    _send(run, NotificationVerb.RUN_STARTED, f"{_label(run)} started", run.title, step.name if step else None)


def run_failed(run: AutomationRun, step: AutomationStep | None = None) -> None:
    """A ``failed`` step (``step``) or a ``failed`` end. The body names the
    failed step and its message, else the end's message."""
    if step is None or step.status != StepStatus.FAILED:
        steps = _steps(run)
        step = next((s for s in steps if s.status == StepStatus.FAILED), None) or (steps[-1] if steps else None)
    if step is not None and step.status == StepStatus.FAILED:
        body = f"{step.name}: {step.message}" if step.message else f"{step.name} failed"
    else:
        body = run.message
    _send(run, NotificationVerb.RUN_FAILED, f"{_label(run)} failed", body, step.name if step else None)


def run_lost(run: AutomationRun, now: datetime) -> None:
    """Went quiet past its deadline. Names the step it was in, if any."""
    steps = _steps(run)
    running = [s for s in steps if s.status == StepStatus.RUNNING]
    # The step whose expected_minutes ran out, else the latest running one.
    step = min(running, key=lambda s: (s.expected_minutes or run.timeout_minutes, -s.order), default=None)
    body = f"last heard {format_silence((now - run.last_event_at).total_seconds())} ago"
    if step is not None:
        body += f", during {step.name}"
    shown = step or (steps[-1] if steps else None)
    _send(run, NotificationVerb.RUN_FAILED, f"{_label(run)} stopped reporting", body, shown.name if shown else None, lost=True)
