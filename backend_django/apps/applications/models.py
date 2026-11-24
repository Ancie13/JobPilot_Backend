from django.conf import settings
from django.db import models

from apps.resumes.models import Resume


class JobApplication(models.Model):
    class Status(models.TextChoices):
        SAVED = "saved", "Saved"
        APPLIED = "applied", "Applied"
        ASSESSMENT = "assessment", "Assessment"
        INTERVIEW = "interview", "Interview"
        OFFER = "offer", "Offer"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="job_applications",
    )
    resume = models.ForeignKey(
        Resume,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="applications",
    )
    source = models.CharField(max_length=50, blank=True)
    source_id = models.CharField(max_length=255, blank=True)
    title = models.CharField(max_length=255)
    company = models.CharField(max_length=255, blank=True)
    location = models.CharField(max_length=255, blank=True)
    url = models.URLField(max_length=2048, blank=True)
    description = models.TextField(blank=True)
    employment_type = models.JSONField(null=True, blank=True)
    tags = models.JSONField(default=list, blank=True)
    remote = models.BooleanField(null=True, blank=True)
    salary_text = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    saved_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SAVED)
    application_date = models.DateField(null=True, blank=True)
    application_source = models.CharField(max_length=100, blank=True)
    external_url = models.URLField(max_length=2048, blank=True)
    contact_name = models.CharField(max_length=200, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    interview_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("user", "source", "source_id"),
                condition=~models.Q(source_id=""),
                name="unique_user_provider_job_application",
            ),
            models.UniqueConstraint(
                fields=("user", "url"),
                condition=~models.Q(url=""),
                name="unique_user_job_url_application",
            ),
        ]
        indexes = [
            models.Index(fields=("user", "status"), name="application_user_status_idx"),
            models.Index(fields=("user", "application_date"), name="application_user_date_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.title} at {self.company}" if self.company else self.title


class ApplicationStatusHistory(models.Model):
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="status_history",
    )
    previous_status = models.CharField(max_length=16, blank=True)
    new_status = models.CharField(max_length=16, choices=JobApplication.Status.choices)
    note = models.TextField(blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("changed_at", "pk")


class ApplicationNote(models.Model):
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="personal_notes",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")
