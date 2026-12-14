"""URLs for the application automation API."""

from django.urls import path

from apps.applications.automation_views import (
    ApplicationAttemptListView,
    ApplicationAnswerListView,
    ApplicationAutomationConfirmView,
    ApplicationAutomationRetryView,
    ApplicationAutomationReviewView,
    ApplicationAutomationStartView,
    ApplicationAutomationStatusView,
)

urlpatterns = [
    path(
        "<int:pk>/automation/start/",
        ApplicationAutomationStartView.as_view(),
        name="automation-start",
    ),
    path(
        "<int:pk>/automation/review/",
        ApplicationAutomationReviewView.as_view(),
        name="automation-review",
    ),
    path(
        "<int:pk>/automation/confirm/",
        ApplicationAutomationConfirmView.as_view(),
        name="automation-confirm",
    ),
    path(
        "<int:pk>/automation/retry/",
        ApplicationAutomationRetryView.as_view(),
        name="automation-retry",
    ),
    path(
        "<int:pk>/automation/status/",
        ApplicationAutomationStatusView.as_view(),
        name="automation-status",
    ),
    path(
        "<int:pk>/automation/attempts/",
        ApplicationAttemptListView.as_view(),
        name="automation-attempts",
    ),
    path(
        "<int:pk>/automation/answers/",
        ApplicationAnswerListView.as_view(),
        name="automation-answers",
    ),
]