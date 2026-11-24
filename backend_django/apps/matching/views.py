import hashlib
import json

from asgiref.sync import async_to_sync
from django.conf import settings
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import IntegerField
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.applications.models import JobApplication
from apps.matching.data import collect_candidate_data
from apps.matching.models import JobMatch
from apps.matching.ranking import rank_jobs
from apps.matching.weights import ALGORITHM_VERSION
from apps.matching.serializers import (
    BulkMatchRequestSerializer,
    MatchFiltersSerializer,
    MatchRequestSerializer,
    JobRankingRequestSerializer,
    RecommendationsQuerySerializer,
    RefreshRequestSerializer,
)
from apps.matching.services import (
    CandidateSelectionError,
    analyze_job,
    application_snapshot,
    refresh_match,
    serialize_job_snapshot,
)
from services.job_search import JobSearchService


class MatchPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def match_data(match, reused=False):
    return {
        "id": match.pk,
        "application_id": match.application_id,
        "job": serialize_job_snapshot(match.job_snapshot),
        **match.result,
        "algorithm_version": match.algorithm_version,
        "ai_status": match.ai_status,
        "recalculated_from_id": match.recalculated_from_id,
        "created_at": match.created_at,
        "reused": reused,
    }


class IndividualJobMatchView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        request_serializer = MatchRequestSerializer(data=request.data, context={"request": request})
        request_serializer.is_valid(raise_exception=True)
        values = request_serializer.validated_data
        try:
            match, reused = analyze_job(
                request.user,
                values["job"],
                resume_id=values.get("resume_id"),
                include_ai=values["include_ai"],
            )
        except CandidateSelectionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(match_data(match, reused), status=status.HTTP_200_OK if reused else status.HTTP_201_CREATED)


class BulkJobMatchView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = BulkMatchRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            candidate = collect_candidate_data(request.user, values.get("resume_id"))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        matches = []
        seen = set()
        for job in values["jobs"]:
            identity = (job.get("source", "").casefold(), job.get("source_id", "").casefold()) if job.get("source_id") else ("url", job.get("url", "").casefold())
            if identity in seen:
                continue
            seen.add(identity)
            match, reused = analyze_job(request.user, job, candidate_data=candidate)
            matches.append(match_data(match, reused))
        matches.sort(key=lambda item: item["overall_score"] if item["overall_score"] is not None else -1, reverse=True)
        return Response({"count": len(matches), "results": matches}, status=status.HTTP_200_OK)


class SavedApplicationMatchView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        application = get_object_or_404(JobApplication, pk=pk, user=request.user)
        options = {key: value for key, value in request.data.items() if key != "job"}
        serializer = MatchRequestSerializer(data={"job": application_snapshot(application), **options}, context={"request": request})
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            match, reused = analyze_job(
                request.user, values["job"], resume_id=values.get("resume_id"),
                include_ai=values["include_ai"], application=application,
            )
        except CandidateSelectionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(match_data(match, reused), status=status.HTTP_200_OK if reused else status.HTTP_201_CREATED)


class MatchListView(APIView):
    permission_classes = [IsAuthenticated]
    pagination_class = MatchPagination

    def get(self, request):
        filters = MatchFiltersSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        values = filters.validated_data
        queryset = JobMatch.objects.filter(user=request.user).select_related("application", "recalculated_from")
        queryset = queryset.annotate(overall=Cast(KeyTextTransform("overall_score", "result"), IntegerField()))
        if values.get("min_score") is not None:
            queryset = queryset.filter(overall__gte=values["min_score"])
        if values.get("max_score") is not None:
            queryset = queryset.filter(overall__lte=values["max_score"])
        if values.get("date_from"):
            queryset = queryset.filter(created_at__gte=values["date_from"])
        if values.get("date_to"):
            queryset = queryset.filter(created_at__lte=values["date_to"])
        if values.get("status"):
            queryset = queryset.filter(application__status=values["status"])
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([match_data(item) for item in page])


class MatchDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        match = get_object_or_404(JobMatch, pk=pk, user=request.user)
        return Response(match_data(match))


class MatchRefreshView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        match = get_object_or_404(JobMatch, pk=pk, user=request.user)
        serializer = RefreshRequestSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            refreshed, reused = refresh_match(
                request.user, match, resume_id=values.get("resume_id"),
                include_ai=values["include_ai"], consent=values["external_ai_consent"],
            )
        except CandidateSelectionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(match_data(refreshed, reused), status=status.HTTP_200_OK if reused else status.HTTP_201_CREATED)


class JobRankingView(APIView):
    """Rank discovered snapshots without persisting matches or calling AI."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = JobRankingRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            candidate = collect_candidate_data(request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        results = rank_jobs(candidate, serializer.validated_data["jobs"])
        return Response({
            "count": len(results),
            "minimum_relevance_score": settings.MATCHING_MIN_RELEVANCE_SCORE,
            "results": results,
        })


class RecommendationsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = RecommendationsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        values = query.validated_data
        try:
            candidate = collect_candidate_data(request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        has_profile_data = any((candidate["positions"], candidate["skills"], candidate["technologies"], candidate["experience"], candidate["education"], candidate["location"], candidate["work_preferences"], candidate.get("employment_types"), candidate["salary_min"], candidate["salary_max"]))
        if not has_profile_data:
            return Response({"count": 0, "next": None, "previous": None, "results": [], "minimum_relevance_score": settings.MATCHING_MIN_RELEVANCE_SCORE, "detail": "Add desired positions, skills, technologies, or preferences to calculate relevant job recommendations."})
        minimum_score = settings.MATCHING_MIN_RELEVANCE_SCORE
        fingerprint = hashlib.sha256(json.dumps(candidate, sort_keys=True, default=str).encode()).hexdigest()[:20]
        weight_fingerprint = hashlib.sha256(json.dumps(settings.MATCHING_WEIGHTS, sort_keys=True).encode()).hexdigest()[:10]
        cache_key = f"jobpilot:recommendations:{request.user.pk}:{fingerprint}:{values['max_pages']}:{minimum_score}:{weight_fingerprint}:{ALGORITHM_VERSION}"
        ranked = None if values["refresh"] else cache.get(cache_key)
        warnings = []
        if ranked is None:
            keywords = candidate["positions"][:5] + candidate["skills"][:5] + candidate["technologies"][:5]

            async def fetch():
                service = JobSearchService()
                try:
                    jobs = await service.search(keywords=keywords, max_pages=values["max_pages"])
                    failures = list(getattr(service, "provider_failures", []))
                    successful = getattr(service, "successful_providers", 4 - len(failures))
                    return jobs, failures, successful
                finally:
                    await service.aclose()

            jobs, warnings, successful = async_to_sync(fetch)()
            if successful == 0:
                return Response({"detail": "All job providers are temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            ranked = rank_jobs(candidate, [job.model_dump(mode="json") for job in jobs])
            ranked = [item for item in ranked if item["overall_score"] is not None and item["overall_score"] >= minimum_score]
            if settings.MATCHING_RECOMMENDATIONS_CACHE_TTL > 0:
                cache.set(cache_key, ranked, settings.MATCHING_RECOMMENDATIONS_CACHE_TTL)

        paginator = Paginator(ranked, 20)
        page = paginator.get_page(values["page"])

        def page_url(number):
            params = request.query_params.copy()
            params["page"] = number
            return f"{request.build_absolute_uri(request.path)}?{params.urlencode()}"

        response = {
            "count": paginator.count,
            "next": page_url(page.next_page_number()) if page.has_next() else None,
            "previous": page_url(page.previous_page_number()) if page.has_previous() else None,
            "results": list(page.object_list),
            "minimum_relevance_score": minimum_score,
        }
        if warnings:
            response["warnings"] = warnings
        if not paginator.count:
            response["detail"] = f"No discovered jobs met the current relevance threshold ({minimum_score}%). Broaden your profile preferences or refresh later."
        return Response(response)
