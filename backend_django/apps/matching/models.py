from django.conf import settings
from django.db import models

from apps.applications.models import JobApplication


class JobMatch(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="job_matches")
    application = models.ForeignKey(
        JobApplication, null=True, blank=True, on_delete=models.SET_NULL, related_name="match_history"
    )
    recalculated_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="recalculations"
    )
    job_snapshot = models.JSONField()
    result = models.JSONField()
    algorithm_version = models.CharField(max_length=32)
    input_fingerprint = models.CharField(max_length=64)
    ai_status = models.CharField(max_length=24, default="not_requested")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        indexes = [models.Index(fields=("user", "created_at"), name="match_user_created_idx")]
