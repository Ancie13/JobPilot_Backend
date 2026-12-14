from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.resumes.models import Resume
from apps.resumes.models import GeneratedResume
from apps.resumes.serializers import (
    ApplySuggestionsSerializer,
    ResumeDetailSerializer,
    ResumeSerializer,
    ResumeSuggestionsUpdateSerializer,
    ResumeUploadSerializer,
)
from apps.resumes.integrations.profiles import apply_resume_suggestions
from apps.resumes.services import parse_resume
from apps.resumes.generation import generate_resume, ResumeGenerationOutputError
from apps.resumes.generation_serializers import (
    GeneratedResumeSerializer,
    GeneratedResumeUpdateSerializer,
    ResumeGenerationRequestSerializer,
)
from apps.ai.providers.base import AIProviderError


class ResumeListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        resumes = Resume.objects.filter(user=request.user)
        return Response(ResumeSerializer(resumes, many=True).data)

    def post(self, request):
        serializer = ResumeUploadSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        resume = serializer.save()
        return Response(ResumeSerializer(resume).data, status=status.HTTP_201_CREATED)


class ResumeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(Resume, pk=pk, user=request.user)

    def get(self, request, pk):
        resume = self.get_object(request, pk)
        return Response(ResumeDetailSerializer(resume).data)

    def patch(self, request, pk):
        resume = self.get_object(request, pk)
        serializer = ResumeSuggestionsUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        corrections = serializer.validated_data.get("extracted_data", {})
        resume.extracted_data = {**resume.extracted_data, **corrections}
        resume.save(update_fields=("extracted_data", "updated_at"))
        return Response(ResumeDetailSerializer(resume).data)

    def delete(self, request, pk):
        resume = self.get_object(request, pk)
        storage = resume.document.storage
        name = resume.document.name
        with transaction.atomic():
            resume.delete()
        storage.delete(name)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ResumeParsedDataView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(Resume, pk=pk, user=request.user)

    def get(self, request, pk):
        resume = self.get_object(request, pk)
        return Response({
            "parse_status": resume.parse_status,
            "parse_error": resume.parse_error,
            "extracted_text": resume.extracted_text,
            "extracted_data": resume.extracted_data,
        })

    def patch(self, request, pk):
        return ResumeDetailView().patch(request, pk)


class ResumePrimaryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        resume = get_object_or_404(Resume, pk=pk, user=request.user)
        with transaction.atomic():
            Resume.objects.filter(user=request.user, is_primary=True).exclude(pk=resume.pk).update(
                is_primary=False
            )
            resume.is_primary = True
            resume.save(update_fields=("is_primary", "updated_at"))
        return Response(ResumeSerializer(resume).data)


class ResumeParseView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        resume = get_object_or_404(Resume, pk=pk, user=request.user)
        if resume.parse_status == Resume.ParseStatus.PROCESSING:
            return Response(
                {"detail": "This CV is already being parsed."},
                status=status.HTTP_409_CONFLICT,
            )
        resume = parse_resume(resume)
        return Response(ResumeDetailSerializer(resume).data)


class ResumeDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        resume = get_object_or_404(Resume, pk=pk, user=request.user)
        file_handle = resume.document.open("rb")
        content_type = "application/pdf" if resume.file_type == "pdf" else (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        response = FileResponse(file_handle, content_type=content_type)
        response["Content-Disposition"] = content_disposition_header(
            True, resume.original_filename
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class ResumeApplySuggestionsView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        resume = get_object_or_404(Resume, pk=pk, user=request.user)
        serializer = ApplySuggestionsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = apply_resume_suggestions(
            user=request.user,
            suggestions=resume.extracted_data,
            fields=serializer.validated_data["fields"],
        )
        return Response(result)


class ResumeGenerationCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ResumeGenerationRequestSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            generated = generate_resume(
                user=request.user,
                source_resume=values["_source_resume"],
                target_job=values["_target_job"],
                target_position=values["target_position"],
                job_description=values["job_description"],
                additional_instructions=values["additional_instructions"],
            )
        except AIProviderError as exc:
            response = Response(
                {"error": {"code": exc.code, "detail": exc.message}},
                status=exc.status_code,
            )
            if exc.retry_after:
                response["Retry-After"] = exc.retry_after
            return response
        except ResumeGenerationOutputError:
            return Response(
                {"detail": "The AI provider did not return a valid structured resume. No version was saved."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(GeneratedResumeSerializer(generated).data, status=status.HTTP_201_CREATED)


class GeneratedResumeListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        resumes = GeneratedResume.objects.filter(user=request.user).select_related(
            "source_resume", "target_job"
        )
        return Response(GeneratedResumeSerializer(resumes, many=True).data)


class GeneratedResumeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(
            GeneratedResume.objects.select_related("source_resume", "target_job"),
            pk=pk,
            user=request.user,
        )

    def get(self, request, pk):
        return Response(GeneratedResumeSerializer(self.get_object(request, pk)).data)

    def patch(self, request, pk):
        generated = self.get_object(request, pk)
        serializer = GeneratedResumeUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        for field, value in serializer.validated_data.items():
            setattr(generated, field, value)
        if serializer.validated_data:
            generated.save(update_fields=(*serializer.validated_data.keys(), "updated_at"))
        return Response(GeneratedResumeSerializer(generated).data)

    def delete(self, request, pk):
        generated = self.get_object(request, pk)
        generated.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
