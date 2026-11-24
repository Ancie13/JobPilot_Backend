from django.db.models import Q
from rest_framework import serializers

from apps.jobs.experience import classify_experience_level

from apps.applications.models import (
    ApplicationNote,
    ApplicationStatusHistory,
    JobApplication,
)
from apps.resumes.models import Resume


class ApplicationStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ApplicationStatusHistory
        fields = ("id", "previous_status", "new_status", "note", "changed_at")


class ApplicationNoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApplicationNote
        fields = ("id", "body", "created_at")
        read_only_fields = ("id", "created_at")


class ResumeOwnedFieldMixin:
    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        if request and request.user.is_authenticated:
            fields["resume"].queryset = Resume.objects.filter(user=request.user)
        else:
            fields["resume"].queryset = Resume.objects.none()
        return fields


class ApplicationCreateSerializer(ResumeOwnedFieldMixin, serializers.ModelSerializer):
    tags = serializers.ListField(child=serializers.CharField(max_length=100), required=False, default=list)
    remote = serializers.BooleanField(required=False, allow_null=True, default=None)
    resume = serializers.PrimaryKeyRelatedField(
        queryset=Resume.objects.none(), required=False, allow_null=True
    )
    status_note = serializers.CharField(required=False, allow_blank=True, write_only=True)

    class Meta:
        model = JobApplication
        fields = (
            "id", "resume", "source", "source_id", "title", "company", "location",
            "url", "description", "employment_type", "tags", "remote", "salary_text", "published_at",
            "status", "status_note", "application_date", "application_source",
            "external_url", "contact_name", "contact_email", "contact_phone",
            "interview_at",
        )
        read_only_fields = ("id",)

    def validate(self, attrs):
        if attrs.get("status") == JobApplication.Status.APPLIED and not attrs.get("application_date"):
            from django.utils import timezone

            attrs["application_date"] = timezone.localdate()
        return attrs


class ApplicationUpdateSerializer(ResumeOwnedFieldMixin, serializers.ModelSerializer):
    tags = serializers.ListField(child=serializers.CharField(max_length=100), required=False)
    remote = serializers.BooleanField(required=False, allow_null=True)
    resume = serializers.PrimaryKeyRelatedField(
        queryset=Resume.objects.none(), required=False, allow_null=True
    )

    class Meta:
        model = JobApplication
        fields = (
            "resume", "title", "company", "location", "url", "description",
            "employment_type", "tags", "remote", "salary_text", "published_at", "application_date",
            "application_source", "external_url", "contact_name", "contact_email",
            "contact_phone", "interview_at",
        )


class JobApplicationDetailSerializer(serializers.ModelSerializer):
    experience_level = serializers.SerializerMethodField()

    def get_experience_level(self, obj):
        return classify_experience_level({"title": obj.title})
    status_history = ApplicationStatusHistorySerializer(many=True, read_only=True)
    personal_notes = ApplicationNoteSerializer(many=True, read_only=True)

    class Meta:
        model = JobApplication
        fields = (
            "id", "resume", "source", "source_id", "title", "company", "location",
            "url", "description", "employment_type", "tags", "remote", "salary_text", "published_at", "experience_level",
            "saved_at", "status", "application_date", "application_source", "external_url",
            "contact_name", "contact_email", "contact_phone", "interview_at",
            "status_history", "personal_notes", "created_at", "updated_at",
        )
        read_only_fields = fields


class JobApplicationListSerializer(serializers.ModelSerializer):
    experience_level = serializers.SerializerMethodField()

    def get_experience_level(self, obj):
        return classify_experience_level({"title": obj.title})
    class Meta:
        model = JobApplication
        fields = (
            "id", "resume", "source", "source_id", "title", "company", "location", "experience_level",
            "url", "salary_text", "saved_at", "status", "application_date",
            "application_source", "interview_at", "updated_at",
        )
        read_only_fields = fields


class StatusChangeSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=JobApplication.Status.choices)
    note = serializers.CharField(required=False, allow_blank=True)


class ApplicationNoteCreateSerializer(serializers.Serializer):
    body = serializers.CharField(trim_whitespace=True, allow_blank=False)


class ApplicationFiltersSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=JobApplication.Status.choices, required=False)
    company = serializers.CharField(required=False, allow_blank=True)
    position = serializers.CharField(required=False, allow_blank=True)
    source = serializers.CharField(required=False, allow_blank=True)
    provider = serializers.CharField(required=False, allow_blank=True)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)

    def validate(self, attrs):
        start = attrs.get("date_from")
        end = attrs.get("date_to")
        if start and end and start > end:
            raise serializers.ValidationError({"date_to": "Must be on or after date_from."})
        return attrs


def find_duplicate(user, validated_data):
    source = (validated_data.get("source") or "").casefold().strip()
    source_id = (validated_data.get("source_id") or "").casefold().strip()
    url = normalize_job_url(validated_data.get("url", ""))
    candidates = JobApplication.objects.filter(user=user)
    duplicate_query = Q()
    if source and source_id:
        duplicate_query |= Q(source__iexact=source, source_id__iexact=source_id)
    if url:
        for application in candidates.only("id", "url").exclude(url=""):
            if normalize_job_url(application.url) == url:
                return application
    return candidates.filter(duplicate_query).first() if duplicate_query else None


def normalize_job_url(url: str) -> str:
    if not url:
        return ""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url.strip())
    netloc = parts.netloc.casefold()
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.casefold(), netloc, path, "", ""))
