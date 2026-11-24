from django.urls import path

from apps.matching.views import (
    BulkJobMatchView,
    IndividualJobMatchView,
    JobRankingView,
    MatchDetailView,
    MatchListView,
    MatchRefreshView,
    RecommendationsView,
    SavedApplicationMatchView,
)


urlpatterns = [
    path("", MatchListView.as_view(), name="match-list"),
    path("jobs/", IndividualJobMatchView.as_view(), name="match-job"),
    path("jobs/rank/", JobRankingView.as_view(), name="match-jobs-rank"),
    path("jobs/bulk/", BulkJobMatchView.as_view(), name="match-jobs-bulk"),
    path("applications/<int:pk>/", SavedApplicationMatchView.as_view(), name="match-application"),
    path("recommendations/", RecommendationsView.as_view(), name="match-recommendations"),
    path("<int:pk>/", MatchDetailView.as_view(), name="match-detail"),
    path("<int:pk>/refresh/", MatchRefreshView.as_view(), name="match-refresh"),
]
