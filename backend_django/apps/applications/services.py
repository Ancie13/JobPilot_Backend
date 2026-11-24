from django.db import transaction
from django.utils import timezone

from apps.applications.models import ApplicationStatusHistory, JobApplication


@transaction.atomic
def change_application_status(*, application, new_status: str, note: str = "") -> JobApplication:
    if application.status == new_status:
        return application

    previous_status = application.status
    application.status = new_status
    fields = ["status", "updated_at"]
    if new_status == JobApplication.Status.APPLIED and not application.application_date:
        application.application_date = timezone.localdate()
        fields.append("application_date")
    application.save(update_fields=fields)
    ApplicationStatusHistory.objects.create(
        application=application,
        previous_status=previous_status,
        new_status=new_status,
        note=note,
    )
    return application
