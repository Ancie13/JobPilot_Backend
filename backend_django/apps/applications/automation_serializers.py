"""Serializers for the application automation API."""

from rest_framework import serializers

from apps.applications.models import (
    ApplicationAttempt,
    ApplicationAnswer,
    JobApplication,
)


class JobApplicationAutomationSerializer(serializers.ModelSerializer):
    """Serializer for JobApplication automation fields."""

    class Meta:
        model = JobApplication
        fields = (
            "id", "title", "company", "location", "url", "external_url",
            "description", "employment_type", "tags", "remote", "salary_text",
            "status", "automation_status", "automation_method", "platform",
            "cover_letter", "prepared_answers", "missing_information",
            "submission_confirmation", "failure_reason", "submitted_at",
            "created_at", "updated_at",
        )
        read_only_fields = fields


class StartApplicationSerializer(serializers.Serializer):
    """Request serializer for starting an application automation workflow."""

    resume_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    external_ai_consent = serializers.BooleanField(required=False, default=False)
    platform = serializers.ChoiceField(
        choices=JobApplication.Platform.choices,
        default=JobApplication.Platform.OTHER,
    )
    method = serializers.ChoiceField(
        choices=JobApplication.AutomationMethod.choices,
        default=JobApplication.AutomationMethod.MANUAL,
    )


class ConfirmSubmissionSerializer(serializers.Serializer):
    """Request serializer for confirming and submitting an application."""

    authorized = serializers.BooleanField(required=False, default=False)


class ReviewApplicationSerializer(serializers.Serializer):
    """Request serializer for updating a prepared application review."""

    cover_letter = serializers.CharField(required=False, allow_blank=True)
    prepared_answers = serializers.ListField(required=False, default=list)
    missing_information = serializers.ListField(required=False, default=list)


class ApplicationAttemptSerializer(serializers.ModelSerializer):
    """Serializer for ApplicationAttempt."""

    class Meta:
        model = ApplicationAttempt
        fields = (
            "id", "status", "method", "platform", "external_url",
            "confirmation_reference", "confirmation_details",
            "error_message", "started_at", "completed_at",
        )
        read_only_fields = fields


class ApplicationAnswerSerializer(serializers.ModelSerializer):
    """Serializer for ApplicationAnswer."""

    class Meta:
        model = ApplicationAnswer
        fields = (
            "id", "question", "answer", "field_name", "field_type",
            "is_required", "is_answered", "source", "confidence",
            "created_at", "updated_at",
        )
        read_only_fields = fields