from asgiref.sync import async_to_sync
from django.conf import settings
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.jobs.serializers import JobSerializer, SearchQuerySerializer
from services.job_search import JobSearchService


class HealthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({"status": "ok"})


@method_decorator(cache_page(settings.JOB_SEARCH_CACHE_TTL), name="dispatch")
class JobSearchView(APIView):
    """Public job search; results contain public job-board listings only."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        query = SearchQuerySerializer(
            data={
                "keywords": request.query_params.getlist("keywords"),
                "max_pages": request.query_params.get("max_pages", settings.JOB_SEARCH_DEFAULT_MAX_PAGES),
            }
        )
        query.is_valid(raise_exception=True)

        async def execute_search():
            service = JobSearchService()
            try:
                jobs = await service.search(**query.validated_data)
                failures = list(getattr(service, "provider_failures", []))
                successful = getattr(service, "successful_providers", 4 - len(failures))
                return jobs, failures, successful
            finally:
                await service.aclose()

        jobs, failures, successful = async_to_sync(execute_search)()
        if successful == 0:
            return Response({"detail": "All job providers are temporarily unavailable."}, status=503)
        response = Response(JobSerializer(jobs, many=True).data)
        if failures:
            response["X-Job-Search-Warnings"] = ",".join(failures)
        return response

