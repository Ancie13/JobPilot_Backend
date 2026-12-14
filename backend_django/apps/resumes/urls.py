from django.urls import path

from apps.resumes.views import (
    ResumeApplySuggestionsView,
    ResumeGenerationCreateView,
    GeneratedResumeListView,
    GeneratedResumeDetailView,
    ResumeDetailView,
    ResumeDownloadView,
    ResumeListCreateView,
    ResumeParseView,
    ResumeParsedDataView,
    ResumePrimaryView,
)


urlpatterns = [
    path("generate/", ResumeGenerationCreateView.as_view(), name="resume-generate"),
    path("generated/", GeneratedResumeListView.as_view(), name="generated-resume-list"),
    path("generated/<int:pk>/", GeneratedResumeDetailView.as_view(), name="generated-resume-detail"),
    path("", ResumeListCreateView.as_view(), name="resume-list-create"),
    path("<int:pk>/", ResumeDetailView.as_view(), name="resume-detail"),
    path("<int:pk>/parsed/", ResumeParsedDataView.as_view(), name="resume-parsed"),
    path("<int:pk>/primary/", ResumePrimaryView.as_view(), name="resume-primary"),
    path("<int:pk>/set-primary/", ResumePrimaryView.as_view(), name="resume-set-primary"),
    path("<int:pk>/parse/", ResumeParseView.as_view(), name="resume-parse"),
    path("<int:pk>/download/", ResumeDownloadView.as_view(), name="resume-download"),
    path(
        "<int:pk>/apply-suggestions/",
        ResumeApplySuggestionsView.as_view(),
        name="resume-apply-suggestions",
    ),
]
