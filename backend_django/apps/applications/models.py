import uuid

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

    class AutomationStatus(models.TextChoices):
        NONE = "none", "None"
        DRAFT = "draft", "Draft"
        PREPARING = "preparing", "Preparing"
        AWAITING_CONFIRMATION = "awaiting_confirmation", "Awaiting Confirmation"
        READY_TO_SUBMIT = "ready_to_submit", "Ready to Submit"
        SUBMITTED = "submitted", "Submitted"
        FAILED = "failed", "Failed"
        MANUAL_ACTION_REQUIRED = "manual_action_required", "Manual Action Required"

    class AutomationMethod(models.TextChoices):
        NONE = "none", "None"
        MANUAL = "manual", "Manual"
        BROWSER = "browser", "Browser Automation"
        API = "api", "Platform API"
        EMAIL = "email", "Email Application"

    class Platform(models.TextChoices):
        LINKEDIN = "linkedin", "LinkedIn"
        INDEED = "indeed", "Indeed"
        GREENHOUSE = "greenhouse", "Greenhouse"
        LEVER = "lever", "Lever"
        WORKDAY = "workday", "Workday"
        COMPANY = "company", "Company Career Page"
        OTHER = "other", "Other"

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

    # Application automation fields
    automation_status = models.CharField(
        max_length=32,
        choices=AutomationStatus.choices,
        default=AutomationStatus.NONE,
    )
    automation_method = models.CharField(
        max_length=16,
        choices=AutomationMethod.choices,
        default=AutomationMethod.NONE,
    )
    platform = models.CharField(max_length=32, choices=Platform.choices, blank=True)
    cover_letter = models.TextField(blank=True)
    prepared_answers = models.JSONField(default=dict, blank=True)
    missing_information = models.JSONField(default=list, blank=True)
    submission_confirmation = models.JSONField(default=dict, blank=True)
    idempotency_key = models.UUIDField(default=uuid.uuid4, editable=False, null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.TextField(blank=True)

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
            models.Index(fields=("user", "automation_status"), name="app_auto_status_idx"),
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


class ApplicationAnswer(models.Model):
    """A prepared answer to an application question, grounded in user profile data."""

    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="answers",
    )
    question = models.TextField()
    answer = models.TextField(blank=True)
    field_name = models.CharField(max_length=255, blank=True)
    field_type = models.CharField(max_length=50, blank=True)
    is_required = models.BooleanField(default=False)
    is_answered = models.BooleanField(default=False)
    source = models.CharField(max_length=100, blank=True)
    confidence = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at", "pk")
        indexes = [
            models.Index(fields=("application", "is_required"), name="answer_required_idx"),
        ]


class ApplicationAttempt(models.Model):
    """Tracks each submission attempt for reliability and duplicate prevention."""

    class AttemptStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        MANUAL_HANDOFF = "manual_handoff", "Manual Handoff"

    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="submission_attempts",
    )
    status = models.CharField(max_length=32, choices=AttemptStatus.choices, default=AttemptStatus.PENDING)
    method = models.CharField(max_length=16, choices=JobApplication.AutomationMethod.choices)
    platform = models.CharField(max_length=32, choices=JobApplication.Platform.choices, blank=True)
    external_url = models.URLField(max_length=2048, blank=True)
    confirmation_reference = models.CharField(max_length=255, blank=True)
    confirmation_details = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-started_at", "-pk")
        indexes = [
            models.Index(fields=("application", "status"), name="attempt_application_status_idx"),
        ]
