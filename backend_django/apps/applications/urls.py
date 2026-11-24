from django.urls import path

from apps.applications.views import (
    ApplicationDetailView,
    ApplicationHistoryView,
    ApplicationListCreateView,
    ApplicationNotesView,
    ApplicationStatusView,
)


urlpatterns = [
    path("", ApplicationListCreateView.as_view(), name="application-list-create"),
    path("<int:pk>/", ApplicationDetailView.as_view(), name="application-detail"),
    path("<int:pk>/status/", ApplicationStatusView.as_view(), name="application-status"),
    path("<int:pk>/history/", ApplicationHistoryView.as_view(), name="application-history"),
    path("<int:pk>/notes/", ApplicationNotesView.as_view(), name="application-notes"),
]
