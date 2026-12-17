"""``POST /api/automations/events/`` (personal access token), the read API the
``/automations`` pages use and the caller's notification subscriptions (normal
session auth, ``operations`` module)."""

from __future__ import annotations

from django.db.models import Count, OuterRef, Prefetch, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import mixins, permissions, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.mcp_server.rest_auth import PatAuthentication
from apps.tasks.access import has_module

from . import services
from .models import Automation, AutomationRun, AutomationStep
from .serializers import (
    AutomationSerializer,
    RunSerializer,
    StepDetailSerializer,
)


class HasOperations(permissions.BasePermission):
    """The token's user needs the ``operations`` module, like the read API.

    ``PatAuthentication`` views must scope themselves: ``ModuleAccessMiddleware``
    never sees a bearer user (see ``apps.mcp_server.rest_auth``).
    """

    message = "This token's user needs the operations permission."

    def has_permission(self, request, view):
        return has_module(request.user, "operations")


class AutomationSubscriptionView(APIView):
    """The caller's automation notifications (Settings → Notifications).

    ``GET /api/automations/subscriptions/`` lists every automation TM has seen
    with ``subscribed`` (on unless muted). ``PUT .../subscriptions/<name>/``
    with ``{"subscribed": bool}`` turns one on or off.
    """

    permission_classes = [permissions.IsAuthenticated, HasOperations]

    def get(self, request):
        muted = set(request.user.muted_automations.values_list("pk", flat=True))
        return Response(
            [
                {"name": a.name, "last_event_at": a.last_event_at, "subscribed": a.pk not in muted}
                for a in Automation.objects.order_by("name")
            ]
        )

    def put(self, request, name):
        automation = get_object_or_404(Automation, name=name)
        subscribed = request.data.get("subscribed") if isinstance(request.data, dict) else None
        if not isinstance(subscribed, bool):
            return Response({"detail": "subscribed: must be true or false."}, status=400)
        if subscribed:
            automation.muted_by.remove(request.user)
        else:
            automation.muted_by.add(request.user)
        return Response({"name": automation.name, "last_event_at": automation.last_event_at, "subscribed": subscribed})


class AutomationEventView(APIView):
    """One event per request, as the personal access token's user.

    PAT only (``cyt_mcp_…`` with ``write``): no session auth, so a signed-in
    browser can't write runs (and there is no CSRF surface). A missing,
    invalid, revoked or read-only token is a 401; a user without
    ``operations`` a 403.
    """

    authentication_classes = [PatAuthentication]
    permission_classes = [permissions.IsAuthenticated, HasOperations]

    def post(self, request):
        try:
            run, step = services.apply_event(request.data)
        except services.EventError as exc:
            return Response({"detail": str(exc), "errors": exc.errors}, status=400)
        body = {
            "automation": run.automation.name,
            "run_id": run.run_id,
            "number": run.number,
            "status": run.status,
        }
        if step is not None:
            body["step"] = {"name": step.name, "order": step.order, "status": step.status}
        return Response(body)


class RunPagination(LimitOffsetPagination):
    default_limit = 25
    max_limit = 200


def _steps_without_log():
    return Prefetch("steps", queryset=AutomationStep.objects.defer("log"))


class AutomationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AutomationSerializer
    lookup_field = "name"
    lookup_value_regex = r"[a-z0-9][a-z0-9_-]*"

    def get_queryset(self):
        last_run = AutomationRun.objects.filter(automation=OuterRef("pk")).order_by("-number").values("pk")[:1]
        return Automation.objects.annotate(
            run_count=Count("runs"), last_run_id=Subquery(last_run)
        ).order_by("-last_event_at", "name")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["last_runs"] = getattr(self, "_last_runs", {})
        return context

    def _load_last_runs(self, automations):
        ids = [a.last_run_id for a in automations if a.last_run_id]
        runs = AutomationRun.objects.filter(pk__in=ids).prefetch_related(_steps_without_log())
        self._last_runs = {run.automation_id: run for run in runs}

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        items = page if page is not None else list(queryset)
        self._load_last_runs(items)
        serializer = self.get_serializer(items, many=True)
        return self.get_paginated_response(serializer.data) if page is not None else Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        automation = self.get_object()
        self._load_last_runs([automation])
        return Response(self.get_serializer(automation).data)

    @action(detail=True, methods=["get"], pagination_class=RunPagination)
    def runs(self, request, name=None):
        """Runs newest first, each with its steps (no logs)."""
        automation = get_object_or_404(Automation, name=name)
        runs = automation.runs.prefetch_related(_steps_without_log()).order_by("-number")
        page = self.paginate_queryset(runs)
        context = self.get_serializer_context()
        data = RunSerializer(page, many=True, context=context).data
        response = self.get_paginated_response(data)
        # Lets the page decide whether to keep polling without walking runs.
        response.data["any_running"] = any(item["status"] == "running" for item in data)
        return response


class AutomationStepViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """One step with its log (``GET /api/automations/steps/<id>/``)."""

    serializer_class = StepDetailSerializer
    queryset = AutomationStep.objects.select_related("run__automation")
