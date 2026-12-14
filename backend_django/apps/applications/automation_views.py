"""Views for the application automation API."""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.applications.automation_serializers import (
    ApplicationAttemptSerializer,
    ApplicationAnswerSerializer,
    ConfirmSubmissionSerializer,
    JobApplicationAutomationSerializer,
    ReviewApplicationSerializer,
    StartApplicationSerializer,
)
from apps.applications.models import JobApplication
from apps.applications.automation_services import ApplicationAutomationService


class ApplicationAutomationStartView(APIView):
    """Start the application automation workflow for a job."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        job = get_object_or_404(JobApplication, pk=pk, user=request.user)
        serializer = StartApplicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data

        service = ApplicationAutomationService()
        result = service.start_application(
            user=request.user,
            job=job,
            resume_id=values.get("resume_id"),
            external_ai_consent=values.get("external_ai_consent", False),
            platform=values.get("platform", JobApplication.Platform.OTHER),
            method=values.get("method", JobApplication.AutomationMethod.MANUAL),
        )
        return Response(result, status=status.HTTP_200_OK)


class ApplicationAutomationReviewView(APIView):
    """Review or update a prepared application."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        service = ApplicationAutomationService()
        result = service.review_application(user=request.user, application_id=pk)
        if result.get("status") == "not_found":
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        serializer = ReviewApplicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        service = ApplicationAutomationService()
        result = service.review_application(
            user=request.user,
            application_id=pk,
            updates=serializer.validated_data,
        )
        if result.get("status") == "not_found":
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)


class ApplicationAutomationConfirmView(APIView):
    """Confirm and submit a prepared application."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        serializer = ConfirmSubmissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        service = ApplicationAutomationService()
        result = service.confirm_submission(
            user=request.user,
            application_id=pk,
            authorized=serializer.validated_data.get("authorized", False),
        )
        if result.get("status") == "not_found":
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        if result.get("status") == "invalid_state":
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        if result.get("status") == "awaiting_authorization":
            return Response(result, status=status.HTTP_403_FORBIDDEN)
        return Response(result, status=status.HTTP_200_OK)


class ApplicationAutomationRetryView(APIView):
    """Retry a failed application."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        service = ApplicationAutomationService()
        result = service.retry_application(user=request.user, application_id=pk)
        if result.get("status") == "not_found":
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        if result.get("status") == "invalid_state":
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class ApplicationAutomationStatusView(APIView):
    """Get the automation status of an application."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        service = ApplicationAutomationService()
        result = service.get_status(user=request.user, application_id=pk)
        if result.get("status") == "not_found":
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)


class ApplicationAttemptListView(APIView):
    """List submission attempts for an application."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        job_app = get_object_or_404(JobApplication, pk=pk, user=request.user)
        attempts = job_app.submission_attempts.all()
        serializer = ApplicationAttemptSerializer(attempts, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class ApplicationAnswerListView(APIView):
    """List prepared answers for an application."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        job_app = get_object_or_404(JobApplication, pk=pk, user=request.user)
        answers = job_app.answers.all()
        serializer = ApplicationAnswerSerializer(answers, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)