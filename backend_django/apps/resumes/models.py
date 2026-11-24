import uuid
from pathlib import PurePosixPath

from django.conf import settings
from django.db import models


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
