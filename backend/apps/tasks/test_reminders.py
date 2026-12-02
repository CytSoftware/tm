"""Automatic deadline reminders: stages, skipping past stages, re-arming, closing.

    uv run python manage.py test apps.tasks.test_reminders
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import ColumnKind, Notification, Project, Task
from .reminders import COMPANY_TZ, fire_deadline_reminders

User = get_user_model()


def qatar(day: int, hour: int = 9) -> datetime:
    return datetime(2027, 1, day, hour, tzinfo=COMPANY_TZ)


@mock.patch("apps.tasks.push.send_push")
class DeadlineReminderTests(TestCase):
    def setUp(self):
        self.ali = User.objects.create_user("ali", password="x", is_staff=True)
        self.project = Project.objects.create(name="Cyt", prefix="CYT")

    def _task(self, *, set_at: datetime, due_at: datetime) -> Task:
        with mock.patch("django.utils.timezone.now", return_value=set_at):
            task = Task.objects.create(
                project=self.project,
                title="t",
                reporter=self.ali,
                column=self.project.columns.get(kind=ColumnKind.TODO),
                due_at=due_at,
            )
        task.assignees.add(self.ali)
        return task

    def _days_sent(self):
        return [
            n.payload["days_left"]
            for n in Notification.objects.filter(verb="reminder").order_by("id")
        ]

    def _scan_hourly(self, start: datetime, end: datetime):
        t = start
        while t <= end:
            fire_deadline_reminders(t)
            t += timedelta(hours=1)

    def test_thirty_days_out_gets_all_five_once_each(self, push):
        # Due Jan 31 at 17:00, set on Jan 1.
        self._task(set_at=qatar(1), due_at=qatar(31, 17))
        self._scan_hourly(qatar(1), qatar(31, 23))
        self.assertEqual(self._days_sent(), [10, 5, 3, 1, 0])
        self.assertEqual(push.call_args.kwargs["title"], "CYT-001 is due today")

    def test_short_deadline_skips_stages_already_past(self, push):
        # Set Jan 27 at noon, due Jan 31: the 10- and 5-day stages are gone.
        self._task(set_at=qatar(27, 12), due_at=qatar(31, 17))
        self._scan_hourly(qatar(27, 12), qatar(31, 23))
        self.assertEqual(self._days_sent(), [3, 1, 0])

    def test_outage_sends_one_catch_up_not_a_burst(self, push):
        self._task(set_at=qatar(1), due_at=qatar(31, 17))
        fire_deadline_reminders(qatar(30, 12))  # first scan after the 10/5/3/1 stages
        self.assertEqual(self._days_sent(), [1])

    def test_moving_the_deadline_rearms_and_done_silences(self, push):
        task = self._task(set_at=qatar(1), due_at=qatar(12, 17))
        fire_deadline_reminders(qatar(2, 10))  # the 10-day stage
        with mock.patch("django.utils.timezone.now", return_value=qatar(2, 11)):
            task.due_at = qatar(20, 17)
            task.save()
        self._scan_hourly(qatar(2, 11), qatar(15, 23))
        self.assertEqual(self._days_sent(), [10, 10, 5])
        task.column = self.project.columns.get(kind=ColumnKind.DONE)
        task.save()
        self._scan_hourly(qatar(16), qatar(21))
        self.assertEqual(self._days_sent(), [10, 10, 5])
