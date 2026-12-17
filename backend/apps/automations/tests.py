from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.mcp_server.models import McpAccessToken, generate_mcp_token
from apps.tasks.models import Notification, UserProfile

from . import checker
from .checker import check_deadlines
from .models import MAX_LOG_CHARS, Automation, AutomationRun, AutomationStep
from .serializers import RunSerializer, run_status

URL = "/api/automations/events/"


def make_pat(user, scopes=("read", "write")) -> tuple[str, McpAccessToken]:
    plaintext, prefix, token_hash = generate_mcp_token()
    token = McpAccessToken.objects.create(
        user=user, name="cyt-automations", token_prefix=prefix, token_hash=token_hash, scopes=list(scopes)
    )
    return plaintext, token


def operations_user(username="runner"):
    """A plain (non-staff) user holding only the operations module."""
    user = get_user_model().objects.create_user(username)
    UserProfile.objects.update_or_create(user=user, defaults={"modules": ["operations"]})
    return user


def iso(dt) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class EventEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.t0 = timezone.now().replace(microsecond=0) - timedelta(hours=1)
        self.user = operations_user()
        self.token, self.pat = make_pat(self.user)

    def send(self, token=..., **event):
        if token is ...:
            token = self.token
        event.setdefault("automation", "mowafeq-release")
        event.setdefault("run_id", "49935341354")
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(URL, event, format="json", **headers)

    def at(self, minutes: float) -> str:
        return iso(self.t0 + timedelta(minutes=minutes))

    # -- auth ---------------------------------------------------------------

    def test_valid_write_token(self):
        self.assertEqual(self.send(type="start").status_code, 200)
        self.assertEqual(AutomationRun.objects.count(), 1)

    def test_missing_or_bad_token_is_401(self):
        self.assertEqual(self.send(token=None, type="start").status_code, 401)
        self.assertEqual(self.send(token="cyt_mcp_not-a-real-token", type="start").status_code, 401)
        self.assertEqual(self.send(token="some-other-secret", type="start").status_code, 401)
        bad_scheme = self.client.post(URL, {"type": "start"}, format="json", HTTP_AUTHORIZATION=f"Token {self.token}")
        self.assertEqual(bad_scheme.status_code, 401)
        self.assertFalse(Automation.objects.exists())

    def test_read_only_token_is_401(self):
        read_only, _ = make_pat(self.user, scopes=("read",))
        self.assertEqual(self.send(token=read_only, type="start").status_code, 401)
        self.assertFalse(Automation.objects.exists())

    def test_revoked_token_is_401(self):
        self.pat.revoke()
        self.assertEqual(self.send(type="start").status_code, 401)
        self.assertFalse(Automation.objects.exists())

    def test_user_without_operations_is_403(self):
        outsider = get_user_model().objects.create_user("outsider")
        UserProfile.objects.update_or_create(user=outsider, defaults={"modules": ["tasks", "wiki"]})
        token, _ = make_pat(outsider)
        response = self.send(token=token, type="start")
        self.assertEqual(response.status_code, 403)
        self.assertIn("operations", response.json()["detail"])
        self.assertFalse(Automation.objects.exists())

    def test_staff_token_is_accepted(self):
        token, _ = make_pat(get_user_model().objects.create_user("boss", is_staff=True))
        self.assertEqual(self.send(token=token, type="start").status_code, 200)

    def test_session_cannot_post_events(self):
        event = {"type": "start", "automation": "a", "run_id": "1"}
        # Staff reach the view, which ignores the session: 401. A non-staff
        # session is refused earlier by ModuleAccessMiddleware (GET only): 403.
        for user, status in ((get_user_model().objects.create_user("boss", is_staff=True), 401), (self.user, 403)):
            client = APIClient()
            client.force_login(user)
            self.assertEqual(client.post(URL, event, format="json").status_code, status)
        self.assertFalse(Automation.objects.exists())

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
        not_object = self.client.post(URL, [1, 2], format="json", HTTP_AUTHORIZATION=f"Bearer {self.token}")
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


class ReadApiTests(TestCase):
    def setUp(self):
        runner = APIClient()
        token, _ = make_pat(operations_user())
        for run_id, title in [("r1", "v1"), ("r2", "v2")]:
            for event in [
                {"type": "start", "title": title},
                {"type": "step", "step": "classify", "status": "passed", "log": "secret log"},
                {"type": "step", "step": "email", "status": "running"},
            ]:
                runner.post(URL, {"automation": "mowafeq-release", "run_id": run_id, **event}, format="json", HTTP_AUTHORIZATION=f"Bearer {token}")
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


class NotificationTests(TestCase):
    """Run started / failed / lost notifications (``notify.py``, ``checker.py``)."""

    def setUp(self):
        self.client = APIClient()
        self.t0 = timezone.now().replace(microsecond=0) - timedelta(hours=5)
        self.runner = operations_user()
        self.token, _ = make_pat(self.runner)
        User = get_user_model()
        self.staff = User.objects.create_user("boss", is_staff=True)
        self.ops = operations_user("ops")
        self.outsider = User.objects.create_user("outsider")
        UserProfile.objects.update_or_create(user=self.outsider, defaults={"modules": ["tasks", "wiki"]})
        self.gone = operations_user("gone")
        self.gone.is_active = False
        self.gone.save()

    def send(self, **event):
        event.setdefault("automation", "mowafeq-release")
        event.setdefault("run_id", "49935341354")
        if "minute" in event:
            event["at"] = iso(self.t0 + timedelta(minutes=event.pop("minute")))
        response = self.client.post(URL, event, format="json", HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual(response.status_code, 200, response.content)
        return response

    def notes(self, verb, user=None):
        return list(Notification.objects.filter(verb=verb, recipient=user or self.staff).order_by("pk"))

    def the_run(self, run_id="49935341354"):
        return AutomationRun.objects.get(run_id=run_id)

    def at(self, minutes):
        return self.t0 + timedelta(minutes=minutes)

    # -- started --------------------------------------------------------------

    def test_start_notifies_once_per_run(self):
        self.send(type="start", title="v2.17.0", minute=0)
        self.send(type="start", minute=1)
        self.send(type="step", step="classify", status="passed", minute=2)
        self.send(type="end", status="passed", minute=3)
        [note] = self.notes("run_started")
        self.assertEqual(note.payload["title"], "mowafeq-release #1 started")
        self.assertEqual(note.payload["body"], "v2.17.0")
        self.assertEqual(note.payload["url"], "/automations/mowafeq-release?run=1")
        self.assertEqual((note.payload["automation"], note.payload["run"]), ("mowafeq-release", 1))
        self.assertIsNotNone(self.the_run().start_notified_at)
        # Passing sends nothing else.
        self.assertEqual(self.notes("run_failed"), [])
        self.send(type="start", run_id="second", minute=4)
        self.assertEqual([n.payload["run"] for n in self.notes("run_started")], [1, 2])

    def test_first_event_of_any_type_starts(self):
        self.send(type="step", step="classify", status="running", minute=0)
        [note] = self.notes("run_started")
        self.assertEqual(note.payload["url"], "/automations/mowafeq-release?run=1&step=classify")
        self.send(type="start", title="v2", minute=1)
        self.assertEqual(len(self.notes("run_started")), 1)

    def test_push_and_live_socket(self):
        with (
            patch("apps.automations.notify.send_push") as push,
            patch("apps.automations.notify.broadcast_to_group") as socket,
        ):
            self.send(type="start", title="v2.17.0", minute=0)
        pushed = {call.kwargs["user_id"]: call.kwargs for call in push.call_args_list}
        self.assertEqual(set(pushed), {self.runner.pk, self.staff.pk, self.ops.pk})
        self.assertEqual(
            pushed[self.staff.pk],
            {"user_id": self.staff.pk, "title": "mowafeq-release #1 started", "body": "v2.17.0", "url": "/automations/mowafeq-release?run=1"},
        )
        groups = {call.args[0] for call in socket.call_args_list}
        self.assertEqual(groups, {f"user_{u.pk}" for u in (self.runner, self.staff, self.ops)})
        self.assertEqual(socket.call_args_list[0].args[2]["verb"], "run_started")

    # -- failed ---------------------------------------------------------------

    def test_failed_step_notifies_once(self):
        self.send(type="start", minute=0)
        self.send(type="step", step="manual", status="running", minute=1)
        self.send(type="step", step="manual", status="failed", message="SMTP 550", minute=2)
        self.send(type="step", step="email", status="failed", message="again", minute=3)
        self.send(type="end", status="failed", message="aborted", minute=4)
        [note] = self.notes("run_failed")
        self.assertEqual(note.payload["title"], "mowafeq-release #1 failed")
        self.assertEqual(note.payload["body"], "manual: SMTP 550")
        self.assertEqual(note.payload["url"], "/automations/mowafeq-release?run=1&step=manual")
        self.assertNotIn("lost", note.payload)

    def test_failed_end_notifies(self):
        self.send(type="start", minute=0)
        self.send(type="step", step="classify", status="passed", minute=1)
        self.send(type="end", status="failed", message="aborted", minute=2)
        [note] = self.notes("run_failed")
        self.assertEqual(note.payload["body"], "aborted")
        self.assertEqual(note.payload["url"], "/automations/mowafeq-release?run=1&step=classify")

    def test_first_event_failing_sends_both(self):
        self.send(type="step", step="build", status="failed", minute=0)
        self.assertEqual(len(self.notes("run_started")), 1)
        [failed] = self.notes("run_failed")
        self.assertEqual(failed.payload["body"], "build failed")

    def test_passing_run_sends_no_failure(self):
        self.send(type="start", minute=0)
        self.send(type="step", step="classify", status="passed", minute=1)
        self.send(type="end", status="passed", minute=2)
        self.assertEqual(Notification.objects.filter(verb="run_failed").count(), 0)

    # -- lost -----------------------------------------------------------------

    def test_lost_notifies_once_and_recovery_is_silent(self):
        self.send(type="start", title="v2", timeout_minutes=60, minute=0)
        self.send(type="step", step="manual", status="running", minute=10)
        self.assertEqual(check_deadlines(self.at(69)), self.at(70))
        self.assertEqual(self.notes("run_failed"), [])

        self.assertEqual(check_deadlines(self.at(140)), None)  # nothing left to watch
        [note] = self.notes("run_failed")
        self.assertEqual(note.payload["title"], "mowafeq-release #1 stopped reporting")
        self.assertEqual(note.payload["body"], "last heard 2h 10m ago, during manual")
        self.assertEqual(note.payload["url"], "/automations/mowafeq-release?run=1&step=manual")
        self.assertTrue(note.payload["lost"])
        self.assertEqual(Notification.objects.filter(verb="run_failed").count(), 3)  # runner, staff, ops

        # Checking again, coming back, then really failing: nothing more.
        check_deadlines(self.at(200))
        self.send(type="step", step="manual", status="running", minute=210)
        self.assertEqual(self.the_run().status, "running")
        self.assertIsNone(check_deadlines(self.at(290)))
        self.send(type="step", step="manual", status="failed", message="boom", minute=290)
        self.assertEqual(len(self.notes("run_failed")), 1)

    def test_lost_on_expected_minutes_matches_read_time_rule(self):
        self.send(type="start", timeout_minutes=120, minute=0)
        self.send(type="step", step="classify", status="passed", expected_minutes=1, minute=1)
        self.send(type="step", step="whats-new", status="running", expected_minutes=15, minute=5)
        run = AutomationRun.objects.prefetch_related("steps").get()
        self.assertEqual(run.deadline_at, self.at(20))
        # The stored deadline and the read-time status agree on the boundary.
        self.assertEqual(run_status(run, self.at(20)), "running")
        self.assertEqual(run_status(run, self.at(20) + timedelta(seconds=1)), "lost")
        check_deadlines(self.at(20))
        self.assertEqual(self.notes("run_failed"), [])
        check_deadlines(self.at(20) + timedelta(seconds=1))
        [note] = self.notes("run_failed")
        self.assertEqual(note.payload["body"], "last heard 15m ago, during whats-new")

    def test_lost_checker_skips_ended_and_already_failed_runs(self):
        self.send(type="start", run_id="a", minute=0)
        self.send(type="end", run_id="a", status="passed", minute=1)
        self.send(type="step", run_id="b", step="x", status="failed", minute=0)
        self.assertIsNone(check_deadlines(self.at(10_000)))
        self.assertEqual(len(self.notes("run_failed")), 1)  # b's real failure only

    # -- deadline ---------------------------------------------------------------

    def test_deadline_moves_with_each_event(self):
        self.send(type="start", timeout_minutes=90, minute=0)
        self.assertEqual(self.the_run().deadline_at, self.at(90))
        self.send(type="step", step="manual", status="running", expected_minutes=15, minute=10)
        self.assertEqual(self.the_run().deadline_at, self.at(25))
        self.send(type="step", step="manual", log="still going", minute=20)
        self.assertEqual(self.the_run().deadline_at, self.at(35))
        self.send(type="step", step="manual", status="passed", minute=30)
        self.assertEqual(self.the_run().deadline_at, self.at(120))
        self.send(type="start", timeout_minutes=10, minute=31)
        self.assertEqual(self.the_run().deadline_at, self.at(41))
        self.send(type="end", status="passed", minute=40)
        self.assertIsNone(self.the_run().deadline_at)

    def test_checker_does_nothing_without_running_runs(self):
        with self.assertNumQueries(2):  # the overdue scan and the next deadline
            self.assertIsNone(check_deadlines(self.at(0)))
        self.send(type="start", minute=0)
        self.send(type="end", status="passed", minute=1)
        with self.assertNumQueries(2):
            self.assertIsNone(check_deadlines(self.at(10_000)))

    # -- who ------------------------------------------------------------------

    def test_only_active_operations_holders_are_notified(self):
        self.send(type="start", minute=0)
        recipients = set(Notification.objects.filter(verb="run_started").values_list("recipient__username", flat=True))
        self.assertEqual(recipients, {"runner", "boss", "ops"})

    def test_opt_out_is_respected(self):
        self.send(type="start", run_id="r1", minute=0)
        self.send(type="start", run_id="x1", automation="nightly-backup", minute=0)
        client = APIClient()
        client.force_login(self.ops)
        listing = client.get("/api/automations/subscriptions/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            [(a["name"], a["subscribed"]) for a in listing.json()],
            [("mowafeq-release", True), ("nightly-backup", True)],
        )
        response = client.put("/api/automations/subscriptions/mowafeq-release/", {"subscribed": False}, format="json")
        self.assertEqual(response.json()["subscribed"], False)
        self.assertEqual(client.put("/api/automations/subscriptions/mowafeq-release/", {"subscribed": "no"}, format="json").status_code, 400)
        self.assertEqual(client.put("/api/automations/subscriptions/missing/", {"subscribed": False}, format="json").status_code, 404)

        self.send(type="step", run_id="r2", step="x", status="failed", minute=1)
        self.send(type="start", run_id="x2", automation="nightly-backup", minute=1)
        self.assertEqual([n.payload["run"] for n in self.notes("run_started", self.ops) if n.payload["automation"] == "mowafeq-release"], [1])
        self.assertEqual(self.notes("run_failed", self.ops), [])
        self.assertEqual(len(self.notes("run_failed", self.staff)), 1)  # others still get it
        self.assertEqual(len([n for n in self.notes("run_started", self.ops) if n.payload["automation"] == "nightly-backup"]), 2)

        client.put("/api/automations/subscriptions/mowafeq-release/", {"subscribed": True}, format="json")
        self.assertEqual(client.get("/api/automations/subscriptions/").json()[0]["subscribed"], True)
        self.send(type="start", run_id="r3", minute=2)
        self.assertEqual(len([n for n in self.notes("run_started", self.ops) if n.payload["automation"] == "mowafeq-release"]), 2)

    def test_subscriptions_need_operations(self):
        self.send(type="start", minute=0)
        client = APIClient()
        client.force_login(self.outsider)
        self.assertEqual(client.get("/api/automations/subscriptions/").status_code, 403)
        self.assertEqual(client.put("/api/automations/subscriptions/mowafeq-release/", {"subscribed": False}, format="json").status_code, 403)
        self.assertEqual(APIClient().get("/api/automations/subscriptions/").status_code, 403)

    def test_subscriptions_is_a_reserved_name(self):
        response = self.client.post(
            URL, {"type": "start", "automation": "subscriptions", "run_id": "1"}, format="json", HTTP_AUTHORIZATION=f"Bearer {self.token}"
        )
        self.assertEqual(response.status_code, 400)

    def test_inbox_lists_them_for_operations_holders_only(self):
        self.send(type="start", title="v2", minute=0)
        Notification.objects.create(recipient=self.outsider, verb="run_started", payload={"automation": "x", "run": 1})
        client = APIClient()
        client.force_login(self.ops)
        body = client.get("/api/notifications/").json()
        self.assertEqual(body["unread_count"], 1)
        [item] = body["results"]
        self.assertEqual((item["verb"], item["project"], item["payload"]["title"]), ("run_started", None, "mowafeq-release #1 started"))
        # Without operations (any more), they're hidden.
        client.force_login(self.outsider)
        self.assertEqual(client.get("/api/notifications/").json()["unread_count"], 0)


class CheckerLoopTests(SimpleTestCase):
    """The asyncio loop around ``check_deadlines``: idle without running runs,
    woken early by an earlier deadline, otherwise wakes at the deadline."""

    async def test_sleeps_until_woken_or_due(self):
        passes = []
        answers = [None, None]

        def fake_pass():
            passes.append(timezone.now())
            return answers.pop(0) if answers else None

        with patch.object(checker, "_pass", fake_pass), patch.object(checker, "GRACE_SECONDS", 0):
            checker.start()
            try:
                await asyncio.sleep(0.2)
                self.assertEqual(len(passes), 1)  # idle: one pass, then nothing
                checker.wake(None)  # an ended run: no wake-up
                await asyncio.sleep(0.1)
                self.assertEqual(len(passes), 1)
                checker.wake(timezone.now() + timedelta(hours=1))  # idle → woken
                await asyncio.sleep(0.1)
                self.assertEqual(len(passes), 2)
                # Now sleeping toward a deadline 0.3 s away.
                answers.append(timezone.now() + timedelta(seconds=0.3))
                checker.wake(timezone.now() + timedelta(hours=1))
                await asyncio.sleep(0.1)
                self.assertEqual(len(passes), 3)
                checker.wake(timezone.now() + timedelta(hours=2))  # later: ignored
                await asyncio.sleep(0.1)
                self.assertEqual(len(passes), 3)
                await asyncio.sleep(0.3)  # the deadline itself wakes it
                self.assertEqual(len(passes), 4)
            finally:
                checker._task.cancel()
                checker._task = checker._loop = checker._wake = checker._sleeping_until = None
