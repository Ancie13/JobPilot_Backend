from django.conf import settings
from rest_framework import serializers

from apps.jobs.experience import classify_experience_level


class SearchQuerySerializer(serializers.Serializer):
    keywords = serializers.ListField(
        child=serializers.CharField(allow_blank=True), required=False, default=list
    )
    max_pages = serializers.IntegerField(
        required=False,
        default=settings.JOB_SEARCH_DEFAULT_MAX_PAGES,
        min_value=1,
        max_value=settings.JOB_SEARCH_MAX_PAGES,
    )


class JobSerializer(serializers.Serializer):
    source = serializers.CharField()
    source_id = serializers.CharField()
    title = serializers.CharField()
    company = serializers.CharField(allow_null=True)
    location = serializers.CharField(allow_null=True)
    url = serializers.URLField()
    description = serializers.CharField()
    published_at = serializers.DateTimeField(allow_null=True)
    remote = serializers.BooleanField(allow_null=True)
    employment_type = serializers.JSONField(allow_null=True)
    tags = serializers.ListField(child=serializers.CharField())
    salary_text = serializers.CharField(allow_null=True)
    experience_level = serializers.SerializerMethodField()

    def get_experience_level(self, obj):
        return classify_experience_level(obj)

