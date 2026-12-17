"""Read serializers. This is where "lost" is computed.

A run that is still ``running`` but has gone quiet for longer than its
``timeout_minutes`` — or, while a step with ``expected_minutes`` is running,
longer than that — reads as ``lost``. A running step reads as ``lost`` on the
same rule (its own ``expected_minutes``, else the run's timeout). Nothing is
stored, so a late event simply brings the run back.

Pass ``context={"now": …}`` to pin the clock; it defaults to the request time.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.utils import timezone
from rest_framework import serializers

from .models import Automation, AutomationRun, AutomationStep, RunStatus, StepStatus

LOST = "lost"


def _now(context) -> datetime:
    if "now" not in context:
        context["now"] = timezone.now()
    return context["now"]


def step_is_lost(step: AutomationStep, run: AutomationRun, now: datetime) -> bool:
    if step.status != StepStatus.RUNNING:
        return False
    silent = now - run.last_event_at
    if silent > timedelta(minutes=run.timeout_minutes):
        return True
    return step.expected_minutes is not None and silent > timedelta(minutes=step.expected_minutes)


def run_status(run: AutomationRun, now: datetime) -> str:
    """Stored status, or ``lost``. Reads ``run.steps.all()`` (prefetch it)."""
    if run.status != RunStatus.RUNNING:
        return run.status
    if now - run.last_event_at > timedelta(minutes=run.timeout_minutes):
        return LOST
    if any(step_is_lost(step, run, now) for step in run.steps.all()):
        return LOST
    return run.status


def step_status(step: AutomationStep, run: AutomationRun, now: datetime) -> str:
    return LOST if step_is_lost(step, run, now) else step.status


def step_duration(step: AutomationStep, run: AutomationRun, now: datetime) -> int | None:
    """Seconds. A running step counts up to now; a lost one stops at the run's
    last event (the last time anything was heard)."""
    if step.started_at is None:
        return None
    if step.ended_at is not None:
        end = step.ended_at
    elif step_is_lost(step, run, now):
        end = run.last_event_at
    else:
        end = now
    return max(0, int((end - step.started_at).total_seconds()))


class StepSerializer(serializers.ModelSerializer):
    """A step as listed in a run: no log."""

    status = serializers.SerializerMethodField()
    duration_seconds = serializers.SerializerMethodField()

    class Meta:
        model = AutomationStep
        fields = [
            "id",
            "name",
            "order",
            "status",
            "message",
            "link",
            "expected_minutes",
            "started_at",
            "ended_at",
            "duration_seconds",
        ]

    def _run(self, step):
        return self.context.get("run") or step.run

    def get_status(self, step):
        return step_status(step, self._run(step), _now(self.context))

    def get_duration_seconds(self, step):
        return step_duration(step, self._run(step), _now(self.context))


class StepDetailSerializer(StepSerializer):
    automation = serializers.CharField(source="run.automation.name", read_only=True)
    run_number = serializers.IntegerField(source="run.number", read_only=True)
    run_title = serializers.CharField(source="run.title", read_only=True)

    class Meta(StepSerializer.Meta):
        fields = [*StepSerializer.Meta.fields, "automation", "run_number", "run_title", "log"]


class RunSummarySerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()

    class Meta:
        model = AutomationRun
        fields = ["number", "title", "status", "started_at", "ended_at"]

    def get_status(self, run):
        return run_status(run, _now(self.context))


class RunSerializer(RunSummarySerializer):
    steps = serializers.SerializerMethodField()

    class Meta:
        model = AutomationRun
        fields = [
            "id",
            "run_id",
            "number",
            "title",
            "url",
            "status",
            "message",
            "timeout_minutes",
            "started_at",
            "ended_at",
            "last_event_at",
            "steps",
        ]

    def get_steps(self, run):
        context = {**self.context, "run": run, "now": _now(self.context)}
        return StepSerializer(run.steps.all(), many=True, context=context).data


class AutomationSerializer(serializers.ModelSerializer):
    last_run = serializers.SerializerMethodField()
    run_count = serializers.SerializerMethodField()

    class Meta:
        model = Automation
        fields = ["name", "created_at", "last_event_at", "run_count", "last_run"]

    def get_last_run(self, automation):
        run = self.context.get("last_runs", {}).get(automation.pk)
        return run and RunSummarySerializer(run, context=self.context).data

    def get_run_count(self, automation):
        return getattr(automation, "run_count", None)
