from django.urls import include, path

from apps.jobs.views import HealthView


urlpatterns = [
    path("health", HealthView.as_view(), name="health"),
    path("jobs/", include("apps.jobs.urls")),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/profile/", include("apps.profiles.urls")),
    path("api/resumes/", include("apps.resumes.urls")),
    path("api/applications/", include("apps.applications.urls")),
    path("api/applications/", include("apps.applications.automation_urls")),
    path("api/ai/", include("apps.ai.urls")),
    path("api/matching/", include("apps.matching.urls")),
]

