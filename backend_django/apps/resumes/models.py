import uuid
from pathlib import PurePosixPath

from django.conf import settings
from django.db import models
from django.db.models import Q


def resume_upload_path(instance, filename):
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    return f"resumes/{instance.user_id}/{uuid.uuid4().hex}{suffix}"


class Resume(models.Model):
    class ParseStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="resumes",
    )
    document = models.FileField(upload_to=resume_upload_path)
    original_filename = models.CharField(max_length=255)
    file_type = models.CharField(max_length=5, choices=(("pdf", "PDF"), ("docx", "DOCX")))
    file_size = models.PositiveBigIntegerField()
    parse_status = models.CharField(
        max_length=12, choices=ParseStatus.choices, default=ParseStatus.PENDING
    )
    extracted_text = models.TextField(blank=True)
    extracted_data = models.JSONField(default=dict, blank=True)
    parse_error = models.TextField(blank=True)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("user",),
                condition=models.Q(is_primary=True),
                name="one_primary_resume_per_user",
            ),
        ]

    def __str__(self) -> str:
        return self.original_filename


class GeneratedResume(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="generated_resumes",
    )
    source_resume = models.ForeignKey(
        Resume,
        on_delete=models.CASCADE,
        related_name="generated_versions",
    )
    # JobApplication is the existing persisted user-owned job snapshot. The
    # FK is nullable so the generated document remains when the application is deleted.
    target_job = models.ForeignKey(
        "applications.JobApplication",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="generated_resumes",
    )
    target_position = models.CharField(max_length=255)
    job_description = models.TextField(blank=True)
    additional_instructions = models.TextField(blank=True)
    content = models.JSONField(default=dict)
    changes_summary = models.TextField(blank=True)
    warnings = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("user", "-created_at"), name="genresume_user_created_idx"),
            models.Index(fields=("source_resume", "-created_at"), name="genresume_source_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(target_position__gt=""),
                name="generated_resume_position_not_empty",
            )
        ]

    def __str__(self) -> str:
        return f"{self.target_position} resume for user {self.user_id}"
