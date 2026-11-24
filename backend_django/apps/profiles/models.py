from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class CandidateProfile(models.Model):
    """Private candidate details kept separate from authentication credentials."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="candidate_profile",
    )
    phone = models.CharField(max_length=40, blank=True)
    location = models.CharField(max_length=255, blank=True)
    summary = models.TextField(blank=True)
    desired_positions = models.JSONField(default=list, blank=True)
    skills = models.JSONField(default=list, blank=True)
    preferred_technologies = models.JSONField(default=list, blank=True)
    experience = models.JSONField(default=list, blank=True)
    education = models.JSONField(default=list, blank=True)
    languages = models.JSONField(default=list, blank=True)
    work_preferences = models.JSONField(default=list, blank=True)
    employment_preferences = models.JSONField(default=list, blank=True)
    salary_min = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    salary_max = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    salary_currency = models.CharField(max_length=3, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Profile for {self.user_id}"
