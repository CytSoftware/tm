from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.tasks.models import UserProfile

from .models import MAX_LOG_CHARS, Automation, AutomationRun, AutomationStep
from .serializers import RunSerializer, run_status

TOKEN = "test-automations-token"
URL = "/api/automations/events/"


def iso(dt) -> str:
    return dt.isoformat().replace("+00:00", "Z")


@override_settings(AUTOMATIONS_TOKEN=TOKEN)
class EventEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.t0 = timezone.now().replace(microsecond=0) - timedelta(hours=1)

    def send(self, token=TOKEN, **event):
        event.setdefault("automation", "mowafeq-release")
        event.setdefault("run_id", "49935341354")
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(URL, event, format="json", **headers)

    def at(self, minutes: float) -> str:
        return iso(self.t0 + timedelta(minutes=minutes))

    # -- auth ---------------------------------------------------------------

    def test_auth(self):
        self.assertEqual(self.send(token=None, type="start").status_code, 401)
        self.assertEqual(self.send(token="wrong", type="start").status_code, 401)
        bad_scheme = self.client.post(URL, {"type": "start"}, format="json", HTTP_AUTHORIZATION=f"Token {TOKEN}")
        self.assertEqual(bad_scheme.status_code, 401)
        self.assertFalse(Automation.objects.exists())
        with override_settings(AUTOMATIONS_TOKEN=""):
            self.assertEqual(self.send(token="", type="start").status_code, 401)
            self.assertEqual(self.send(type="start").status_code, 401)
        self.assertEqual(self.send(type="start").status_code, 200)

    def test_session_user_cannot_post_without_token(self):
        user = get_user_model().objects.create_user("boss", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.post(URL, {"type": "start", "automation": "a", "run_id": "1"}, format="json").status_code, 401)

    # -- upsert -------------------------------------------------------------

    def test_start_creates_automation_and_run(self):
        response = self.send(type="start", title="v2.17.0", url="https://github.com/x/runs/1", timeout_minutes=90, at=self.at(0))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"automation": "mowafeq-release", "run_id": "49935341354", "number": 1, "status": "running"})
        run = AutomationRun.objects.get()
        self.assertEqual((run.title, run.url, run.timeout_minutes, run.status), ("v2.17.0", "https://github.com/x/runs/1", 90, "running"))
        self.assertEqual(run.started_at, self.t0)
        self.assertEqual(run.automation.last_event_at, self.t0)

    def test_step_before_start_creates_everything(self):
        self.send(type="step", step="classify", status="running", at=self.at(1))
        run = AutomationRun.objects.get()
        self.assertEqual(run.number, 1)
        self.assertEqual(run.started_at, self.t0 + timedelta(minutes=1))
        # The late start fills in metadata and moves the start earlier, nothing else.
        self.send(type="start", title="v2.17.0", at=self.at(0))
        run.refresh_from_db()
        self.assertEqual(run.title, "v2.17.0")
        self.assertEqual(run.started_at, self.t0)
        self.assertEqual(run.last_event_at, self.t0 + timedelta(minutes=1))
        self.assertEqual(run.steps.get().status, "running")

    def test_start_is_idempotent_and_never_resets(self):
        self.send(type="start", title="v2.17.0", timeout_minutes=90, at=self.at(0))
        self.send(type="step", step="classify", status="passed", at=self.at(2))
        self.send(type="end", status="passed", at=self.at(3))
        # A second process of the same run sends start again, without a title.
        response = self.send(type="start", at=self.at(1))
        self.assertEqual(response.json()["number"], 1)
        run = AutomationRun.objects.get()
        self.assertEqual((run.title, run.timeout_minutes, run.status), ("v2.17.0", 90, "passed"))
        self.assertEqual(run.started_at, self.t0)
        self.assertEqual(run.ended_at, self.t0 + timedelta(minutes=3))
        self.assertEqual(run.last_event_at, self.t0 + timedelta(minutes=3))
        self.assertEqual(run.steps.count(), 1)

    def test_runs_are_numbered_per_automation(self):
        self.send(type="start", run_id="a")
        self.send(type="start", run_id="b")
        self.send(type="start", run_id="a")
        self.send(type="start", run_id="x", automation="other-job")
        numbers = dict(AutomationRun.objects.values_list("run_id", "number"))
        self.assertEqual(numbers, {"a": 1, "b": 2, "x": 1})

    # -- steps --------------------------------------------------------------

    def test_step_lifecycle_and_partial_updates(self):
        self.send(type="step", step="whats-new", status="running", message="drafting", link="thr_1", expected_minutes=15, at=self.at(0))
        self.send(type="step", step="whats-new", log="line 1\nline 2\n", at=self.at(1))  # no status: stays running
        step = AutomationStep.objects.get()
        self.assertEqual((step.status, step.message, step.link, step.expected_minutes), ("running", "drafting", "thr_1", 15))
        self.assertEqual(step.log, "line 1\nline 2\n")
        self.assertEqual(step.started_at, self.t0)
        self.send(type="step", step="whats-new", status="running", at=self.at(2))  # started_at kept
        self.send(type="step", step="whats-new", status="passed", message="done", at=self.at(5))
        step.refresh_from_db()
        self.assertEqual(step.started_at, self.t0)
        self.assertEqual(step.ended_at, self.t0 + timedelta(minutes=5))
        self.assertEqual((step.status, step.message, step.link, step.log), ("passed", "done", "thr_1", "line 1\nline 2\n"))
        # A duplicate final event doesn't move the end.
        self.send(type="step", step="whats-new", status="passed", at=self.at(9))
        step.refresh_from_db()
        self.assertEqual(step.ended_at, self.t0 + timedelta(minutes=5))

    def test_step_order_is_first_appearance(self):
        for name in ["classify", "whats-new", "classify", "email", "manual", "whats-new"]:
            self.send(type="step", step=name, status="running")
        self.assertEqual(
            list(AutomationStep.objects.order_by("order").values_list("name", "order")),
            [("classify", 0), ("whats-new", 1), ("email", 2), ("manual", 3)],
        )
        # Ordering is per run.
        self.send(type="step", step="email", run_id="second")
        self.assertEqual(AutomationRun.objects.get(run_id="second").steps.get().order, 0)

    def test_failed_step_fails_the_run_and_later_events_still_update_steps(self):
        self.send(type="start", at=self.at(0))
        self.send(type="step", step="classify", status="passed", at=self.at(1))
        self.send(type="step", step="email", status="failed", message="SMTP 550", at=self.at(2))
        run = AutomationRun.objects.get()
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.ended_at, self.t0 + timedelta(minutes=2))
        self.send(type="step", step="manual", status="skipped", at=self.at(3))
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.ended_at, self.t0 + timedelta(minutes=2))
        self.assertEqual(run.steps.get(name="manual").status, "skipped")
        self.assertEqual(run.last_event_at, self.t0 + timedelta(minutes=3))

    def test_end_sets_final_status(self):
        self.send(type="start", at=self.at(0))
        self.send(type="end", status="failed", message="aborted", at=self.at(4))
        run = AutomationRun.objects.get()
        self.assertEqual((run.status, run.message, run.ended_at), ("failed", "aborted", self.t0 + timedelta(minutes=4)))

    def test_log_keeps_the_tail(self):
        log = "A" * 10 + "B" * MAX_LOG_CHARS
        self.send(type="step", step="build", log=log)
        stored = AutomationStep.objects.get().log
        self.assertEqual(len(stored), MAX_LOG_CHARS)
        self.assertEqual(stored, "B" * MAX_LOG_CHARS)

    def test_at_defaults_to_now_and_future_is_clamped(self):
        before = timezone.now()
        self.send(type="start")
        self.send(type="step", step="x", at=iso(timezone.now() + timedelta(days=1)))
        run = AutomationRun.objects.get()
        self.assertGreaterEqual(run.started_at, before)
        self.assertLessEqual(run.last_event_at, timezone.now())

    # -- validation ---------------------------------------------------------

    def test_validation(self):
        cases = [
            ({"type": "nope"}, "type"),
            ({"type": "start", "automation": "Mowafeq Release"}, "automation"),
            ({"type": "start", "automation": "events"}, "automation"),
            ({"type": "start", "run_id": ""}, "run_id"),
            ({"type": "start", "timeout_minutes": 0}, "timeout_minutes"),
            ({"type": "start", "url": "not a url"}, "url"),
            ({"type": "start", "at": "2026-12-17T10:00:00"}, "at"),
            ({"type": "start", "at": "yesterday"}, "at"),
            ({"type": "step"}, "step"),
            ({"type": "step", "step": "x", "status": "lost"}, "status"),
            ({"type": "step", "step": "x", "expected_minutes": -1}, "expected_minutes"),
            ({"type": "end"}, "status"),
            ({"type": "end", "status": "skipped"}, "status"),
        ]
        for event, field in cases:
            with self.subTest(event=event):
                response = self.send(**event)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(field, response.json()["errors"])
                self.assertIn(field, response.json()["detail"])
        not_object = self.client.post(URL, [1, 2], format="json", HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        self.assertEqual(not_object.status_code, 400)
        self.assertFalse(Automation.objects.exists())

    def test_long_message_is_shortened(self):
        self.send(type="step", step="x", message="m" * 5000)
        self.assertEqual(len(AutomationStep.objects.get().message), 1000)


class LostStatusTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        automation = Automation.objects.create(name="job", last_event_at=self.now)
        self.run = AutomationRun.objects.create(
            automation=automation, run_id="1", number=1, timeout_minutes=60,
            started_at=self.now - timedelta(hours=3), last_event_at=self.now - timedelta(minutes=30),
        )

    def status(self, minutes_later=0):
        run = AutomationRun.objects.prefetch_related("steps").get(pk=self.run.pk)
        return run_status(run, self.now + timedelta(minutes=minutes_later))

    def test_running_run_goes_lost_after_timeout(self):
        self.assertEqual(self.status(), "running")
        self.assertEqual(self.status(31), "lost")

    def test_running_step_expected_minutes(self):
        AutomationStep.objects.create(run=self.run, name="whats-new", order=0, expected_minutes=15, started_at=self.run.started_at)
        AutomationStep.objects.create(run=self.run, name="classify", order=1, status="passed", expected_minutes=1)
        self.assertEqual(self.status(), "lost")  # 30 min silent > 15 expected
        run = AutomationRun.objects.prefetch_related("steps").get(pk=self.run.pk)
        data = RunSerializer(run, context={"now": self.now}).data
        self.assertEqual(data["status"], "lost")
        self.assertEqual({s["name"]: s["status"] for s in data["steps"]}, {"whats-new": "lost", "classify": "passed"})
        # A lost step's duration stops at the last thing heard.
        self.assertEqual(data["steps"][0]["duration_seconds"], int((run.last_event_at - run.started_at).total_seconds()))

    def test_ended_runs_are_never_lost(self):
        self.run.status = "passed"
        self.run.save()
        self.assertEqual(self.status(10_000), "passed")

    def test_late_event_revives_a_lost_run(self):
        self.assertEqual(self.status(31), "lost")
        self.run.last_event_at = self.now + timedelta(minutes=31)
        self.run.save()
        self.assertEqual(self.status(31), "running")


@override_settings(AUTOMATIONS_TOKEN=TOKEN)
class ReadApiTests(TestCase):
    def setUp(self):
        runner = APIClient()
        for run_id, title in [("r1", "v1"), ("r2", "v2")]:
            for event in [
                {"type": "start", "title": title},
                {"type": "step", "step": "classify", "status": "passed", "log": "secret log"},
                {"type": "step", "step": "email", "status": "running"},
            ]:
                runner.post(URL, {"automation": "mowafeq-release", "run_id": run_id, **event}, format="json", HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        User = get_user_model()
        self.staff = User.objects.create_user("boss", is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def test_list_detail_runs_and_step(self):
        listing = self.client.get("/api/automations/").json()["results"]
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["name"], "mowafeq-release")
        self.assertEqual(listing[0]["run_count"], 2)
        self.assertEqual(listing[0]["last_run"]["number"], 2)
        self.assertEqual(listing[0]["last_run"]["title"], "v2")
        self.assertEqual(listing[0]["last_run"]["status"], "running")

        self.assertEqual(self.client.get("/api/automations/mowafeq-release/").json()["last_run"]["number"], 2)
        self.assertEqual(self.client.get("/api/automations/missing/").status_code, 404)

        runs = self.client.get("/api/automations/mowafeq-release/runs/?limit=1").json()
        self.assertEqual(runs["count"], 2)
        self.assertTrue(runs["any_running"])
        self.assertEqual([r["number"] for r in runs["results"]], [2])
        steps = runs["results"][0]["steps"]
        self.assertEqual([s["name"] for s in steps], ["classify", "email"])
        self.assertNotIn("log", steps[0])

        step = self.client.get(f"/api/automations/steps/{steps[0]['id']}/").json()
        self.assertEqual(step["log"], "secret log")
        self.assertEqual((step["automation"], step["run_number"]), ("mowafeq-release", 2))

    def test_reads_need_a_session_and_operations(self):
        self.assertEqual(APIClient().get("/api/automations/").status_code, 403)
        employee = get_user_model().objects.create_user("emp")
        client = APIClient()
        client.force_login(employee)
        self.assertEqual(client.get("/api/automations/").status_code, 403)
        UserProfile.objects.update_or_create(user=employee, defaults={"modules": ["operations"]})
        employee.refresh_from_db()
        client.force_login(employee)
        self.assertEqual(client.get("/api/automations/").status_code, 200)
