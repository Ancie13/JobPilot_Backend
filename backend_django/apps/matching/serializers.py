from rest_framework import serializers
from django.conf import settings

from apps.ai.services import requires_external_consent


class SnapshotDateTimeField(serializers.DateTimeField):
    """Validate ISO date input while retaining its original timezone representation."""

    def to_internal_value(self, value):
        parsed = super().to_internal_value(value)
        if isinstance(value, str):
            return value.strip()
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return parsed.isoformat()


class JobInputSerializer(serializers.Serializer):
    source = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    source_id = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    title = serializers.CharField(max_length=255)
    company = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True, default="")
    location = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True, default="")
    url = serializers.URLField(max_length=2048, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, max_length=50000, default="")
    published_at = SnapshotDateTimeField(required=False, allow_null=True, default=None)
    remote = serializers.BooleanField(required=False, allow_null=True, default=None)
    employment_type = serializers.JSONField(required=False, allow_null=True, default=None)
    tags = serializers.ListField(child=serializers.CharField(max_length=100), required=False, default=list)
    salary_text = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True, default="")


class MatchRequestSerializer(serializers.Serializer):
    job = JobInputSerializer()
    resume_id = serializers.IntegerField(required=False, min_value=1)
    include_ai = serializers.BooleanField(default=False)
    external_ai_consent = serializers.BooleanField(default=False)

    def validate(self, attrs):
        user = self.context["request"].user
        if attrs["include_ai"] and requires_external_consent(user) and not attrs["external_ai_consent"]:
            raise serializers.ValidationError({"external_ai_consent": "Explicit consent is required before profile/CV-derived data is sent to an external AI provider."})
        return attrs


class BulkMatchRequestSerializer(serializers.Serializer):
    jobs = JobInputSerializer(many=True, allow_empty=False)
    resume_id = serializers.IntegerField(required=False, min_value=1)

    def validate_jobs(self, jobs):
        if len(jobs) > 20:
            raise serializers.ValidationError("At most 20 jobs can be matched per request.")
        return jobs


class JobRankingRequestSerializer(serializers.Serializer):
    jobs = JobInputSerializer(many=True, allow_empty=False)

    def validate_jobs(self, jobs):
        if len(jobs) > 100:
            raise serializers.ValidationError("At most 100 jobs can be ranked per request.")
        return jobs


class RecommendationsQuerySerializer(serializers.Serializer):
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    max_pages = serializers.IntegerField(required=False, min_value=1, max_value=settings.JOB_SEARCH_MAX_PAGES, default=settings.JOB_SEARCH_DEFAULT_MAX_PAGES)
    refresh = serializers.BooleanField(required=False, default=False)


class RefreshRequestSerializer(serializers.Serializer):
    resume_id = serializers.IntegerField(required=False, min_value=1)
    include_ai = serializers.BooleanField(default=False)
    external_ai_consent = serializers.BooleanField(default=False)

    def validate(self, attrs):
        user = self.context["request"].user
        if attrs["include_ai"] and requires_external_consent(user) and not attrs["external_ai_consent"]:
            raise serializers.ValidationError({"external_ai_consent": "Explicit consent is required before profile/CV-derived data is sent to an external AI provider."})
        return attrs


class MatchFiltersSerializer(serializers.Serializer):
    min_score = serializers.IntegerField(required=False, min_value=0, max_value=100)
    max_score = serializers.IntegerField(required=False, min_value=0, max_value=100)
    date_from = serializers.DateTimeField(required=False)
    date_to = serializers.DateTimeField(required=False)
    status = serializers.ChoiceField(choices=("saved", "applied", "assessment", "interview", "offer", "rejected", "withdrawn"), required=False)

    def validate(self, attrs):
        if attrs.get("min_score") is not None and attrs.get("max_score") is not None and attrs["min_score"] > attrs["max_score"]:
            raise serializers.ValidationError({"max_score": "Must be greater than or equal to min_score."})
        if attrs.get("date_from") and attrs.get("date_to") and attrs["date_from"] > attrs["date_to"]:
            raise serializers.ValidationError({"date_to": "Must be on or after date_from."})
        return attrs
