"""Automations URL config (mounted at /api/automations/ by core/urls.py).

``events``, ``subscriptions`` and ``steps`` come before the router so they can
never be read as an automation name (``services.RESERVED_NAMES`` refuses those
names too).
"""

from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import AutomationEventView, AutomationStepViewSet, AutomationSubscriptionView, AutomationViewSet

router = SimpleRouter()
router.register(r"steps", AutomationStepViewSet, basename="automation-step")
router.register(r"", AutomationViewSet, basename="automation")

urlpatterns = [
    path("events/", AutomationEventView.as_view(), name="automation-events"),
    path("subscriptions/", AutomationSubscriptionView.as_view(), name="automation-subscriptions"),
    path("subscriptions/<slug:name>/", AutomationSubscriptionView.as_view(), name="automation-subscription"),
    *router.urls,
]
