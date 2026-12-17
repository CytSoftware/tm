"""The one write path: apply an event pushed by an automation script.

Every event upserts. The automation and the run are created on first sight,
whatever the event type — a ``step`` can arrive before ``start``, and several
processes of one run may each send ``start``. Fields an event does not carry
are left as they are.
"""

from __future__ import annotations

import re
from datetime import datetime

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import serializers

from .models import (
    MAX_LOG_CHARS,
    Automation,
    AutomationRun,
    AutomationStep,
    RunStatus,
    StepStatus,
)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
#: Path segments under ``/api/automations/`` that are not automation names.
RESERVED_NAMES = frozenset({"events", "steps"})
MESSAGE_CHARS = 1000
FINAL_STEP_STATUSES = frozenset({StepStatus.PASSED, StepStatus.FAILED, StepStatus.SKIPPED})


class _AwareDateTimeField(serializers.DateTimeField):
    def to_internal_value(self, value):
        parsed = super().to_internal_value(value)
        if isinstance(value, str) and not re.search(r"(Z|[+-]\d{2}:?\d{2})$", value.strip()):
            raise serializers.ValidationError("Timestamp must include a UTC offset, e.g. 2026-12-17T10:00:00Z.")
        return parsed


class _BaseEvent(serializers.Serializer):
    type = serializers.ChoiceField(choices=["start", "step", "end"])
    automation = serializers.CharField(max_length=100)
    run_id = serializers.CharField(max_length=200)
    at = _AwareDateTimeField(required=False)

    def validate_automation(self, value: str) -> str:
        if not NAME_RE.match(value):
            raise serializers.ValidationError(
                "Must be a lowercase slug: letters a-z, digits, '-' or '_', e.g. mowafeq-release."
            )
        if value in RESERVED_NAMES:
            raise serializers.ValidationError(f"{value!r} is reserved.")
        return value


class StartEvent(_BaseEvent):
    title = serializers.CharField(max_length=200, required=False, allow_blank=True)
    url = serializers.URLField(max_length=1000, required=False, allow_blank=True)
    timeout_minutes = serializers.IntegerField(required=False, min_value=1, max_value=7 * 24 * 60)


class StepEvent(_BaseEvent):
    step = serializers.CharField(max_length=100)
    status = serializers.ChoiceField(choices=StepStatus.choices, required=False)
    message = serializers.CharField(required=False, allow_blank=True)
    link = serializers.CharField(max_length=500, required=False, allow_blank=True)
    log = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    expected_minutes = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=7 * 24 * 60)


class EndEvent(_BaseEvent):
    status = serializers.ChoiceField(choices=[RunStatus.PASSED, RunStatus.FAILED])
    message = serializers.CharField(required=False, allow_blank=True)


EVENT_SERIALIZERS = {"start": StartEvent, "step": StepEvent, "end": EndEvent}


class EventError(ValueError):
    """Bad input. ``str()`` is one readable line; ``errors`` the field map."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__(_flatten(errors))


def _flatten(errors, prefix: str = "") -> str:
    if isinstance(errors, dict):
        return "; ".join(_flatten(v, f"{prefix}{k}: " if k != "non_field_errors" else prefix) for k, v in errors.items())
    if isinstance(errors, list):
        return "; ".join(_flatten(v, prefix) for v in errors)
    return f"{prefix}{errors}"


def validate_event(data) -> dict:
    if not isinstance(data, dict):
        raise EventError({"non_field_errors": ["Body must be one JSON object."]})
    serializer_class = EVENT_SERIALIZERS.get(data.get("type"))
    if serializer_class is None:
        raise EventError({"type": ['Must be "start", "step" or "end".']})
    serializer = serializer_class(data=data)
    if not serializer.is_valid():
        raise EventError(serializer.errors)
    return serializer.validated_data


def _short(text: str) -> str:
    return text if len(text) <= MESSAGE_CHARS else text[: MESSAGE_CHARS - 1] + "…"


def apply_event(data) -> tuple[AutomationRun, AutomationStep | None]:
    """Validate and apply one event. Raises :class:`EventError` on bad input."""
    event = validate_event(data)
    now = timezone.now()
    # An event can't have happened in the future; a runner with a fast clock
    # would otherwise keep its runs from ever reading as lost.
    at: datetime = min(event.get("at") or now, now)

    with transaction.atomic():
        automation, _ = Automation.objects.get_or_create(name=event["automation"], defaults={"last_event_at": at})
        # Serializes run numbering and step ordering for this automation.
        automation = Automation.objects.select_for_update().get(pk=automation.pk)
        automation.last_event_at = max(automation.last_event_at or at, at)
        automation.save(update_fields=["last_event_at"])

        run = automation.runs.filter(run_id=event["run_id"]).first()
        if run is None:
            number = (automation.runs.aggregate(n=Max("number"))["n"] or 0) + 1
            run = AutomationRun(automation=automation, run_id=event["run_id"], number=number, started_at=at, last_event_at=at)
        run.started_at = min(run.started_at, at)
        run.last_event_at = max(run.last_event_at, at)

        step = None
        if event["type"] == "start":
            for field in ("title", "url", "timeout_minutes"):
                if field in event:
                    setattr(run, field, event[field])
        elif event["type"] == "end":
            run.status = event["status"]
            run.ended_at = at
            if "message" in event:
                run.message = _short(event["message"])
        run.save()

        if event["type"] == "step":
            step = _apply_step(run, event, at)
            if step.status == StepStatus.FAILED:
                run.status = RunStatus.FAILED
                run.ended_at = run.ended_at or at
                run.save(update_fields=["status", "ended_at"])

    return run, step


def _apply_step(run: AutomationRun, event: dict, at: datetime) -> AutomationStep:
    step = run.steps.filter(name=event["step"]).first()
    if step is None:
        order = run.steps.aggregate(n=Max("order"))["n"]
        step = AutomationStep(run=run, name=event["step"], order=0 if order is None else order + 1)
    previous = step.status if step.pk else None
    status = event.get("status", previous or StepStatus.RUNNING)
    step.status = status
    if status == StepStatus.RUNNING:
        step.started_at = step.started_at or at
        step.ended_at = None
    elif status != previous or step.ended_at is None:
        step.ended_at = at
    if "message" in event:
        step.message = _short(event["message"])
    if "link" in event:
        step.link = event["link"]
    if "log" in event:
        step.log = event["log"][-MAX_LOG_CHARS:]
    if "expected_minutes" in event:
        step.expected_minutes = event["expected_minutes"]
    step.save()
    return step
