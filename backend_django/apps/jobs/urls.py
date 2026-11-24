from django.urls import path

from apps.jobs.views import JobSearchView


urlpatterns = [
    path("search", JobSearchView.as_view(), name="job-search"),
]

