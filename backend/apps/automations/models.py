"""Runs of the scripted automations on the self-hosted GitHub Actions runner.

The scripts push events to ``POST /api/automations/events/`` (``services.py``);
TM never pulls. Nothing here knows any one automation: an automation, a run and
a step are all created the first time an event names them.

"Lost" is deliberately not a stored status — it is derived at read time from
``last_event_at`` (``serializers.py``), so no background job has to sweep runs.
"""

from __future__ import annotations

from django.db import models

#: The backend keeps only the tail of a step's log.
MAX_LOG_CHARS = 50_000


class Automation(models.Model):
    name = models.SlugField(max_length=100, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_event_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class RunStatus(models.TextChoices):
    RUNNING = "running", "Running"
    PASSED = "passed", "Passed"
    FAILED = "failed", "Failed"


class StepStatus(models.TextChoices):
    RUNNING = "running", "Running"
    PASSED = "passed", "Passed"
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Skipped"


class AutomationRun(models.Model):
    automation = models.ForeignKey(Automation, on_delete=models.CASCADE, related_name="runs")
    #: The script's own id for the run (e.g. the GitHub Actions run id).
    run_id = models.CharField(max_length=200)
    #: 1, 2, 3… per automation, assigned when TM first sees the run.
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=200, blank=True, default="")
    url = models.URLField(max_length=1000, blank=True, default="")
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.RUNNING)
    #: The ``end`` event's message.
    message = models.CharField(max_length=1000, blank=True, default="")
    timeout_minutes = models.PositiveIntegerField(default=60)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    last_event_at = models.DateTimeField()

    class Meta:
        ordering = ["automation", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["automation", "run_id"], name="uniq_automation_run_id"),
            models.UniqueConstraint(fields=["automation", "number"], name="uniq_automation_run_number"),
        ]

    def __str__(self) -> str:
        return f"{self.automation_id} #{self.number}"


class AutomationStep(models.Model):
    run = models.ForeignKey(AutomationRun, on_delete=models.CASCADE, related_name="steps")
    name = models.CharField(max_length=100)
    #: Order of first appearance in the run (0-based).
    order = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=StepStatus.choices, default=StepStatus.RUNNING)
    message = models.CharField(max_length=1000, blank=True, default="")
    #: Free text pointer, e.g. a bb thread id or a URL.
    link = models.CharField(max_length=500, blank=True, default="")
    log = models.TextField(blank=True, default="")
    expected_minutes = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["run", "order"]
        constraints = [
            models.UniqueConstraint(fields=["run", "name"], name="uniq_automation_step_name"),
        ]

    def __str__(self) -> str:
        return f"{self.run} {self.name}"
