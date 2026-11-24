import re
from pathlib import PurePosixPath

from django.conf import settings
from django.db import transaction
from rest_framework import serializers

from apps.resumes.models import Resume
from apps.resumes.parsers.documents import InvalidResumeFile, validate_document_content
from apps.resumes.services import parse_resume


class ResumeUploadSerializer(serializers.Serializer):
    document = serializers.FileField(write_only=True)

    def validate_document(self, uploaded):
        if uploaded.size <= 0:
            raise serializers.ValidationError("The uploaded file is empty.")
        if uploaded.size > settings.RESUME_MAX_UPLOAD_BYTES:
            raise serializers.ValidationError("The file exceeds the upload size limit.")

        safe_filename = _safe_filename(uploaded.name)
        try:
            content = uploaded.read(settings.RESUME_MAX_UPLOAD_BYTES + 1)
            if len(content) > settings.RESUME_MAX_UPLOAD_BYTES:
                raise InvalidResumeFile("The file exceeds the upload size limit.")
            extension = validate_document_content(safe_filename, content)
        except InvalidResumeFile as exc:
            raise serializers.ValidationError(str(exc)) from exc
        finally:
            uploaded.seek(0)

        self._upload_metadata = {
            "original_filename": safe_filename,
            "file_type": extension,
            "file_size": uploaded.size,
        }
        return uploaded

    def create(self, validated_data):
        uploaded = validated_data["document"]
        metadata = self._upload_metadata
        resume = Resume(
            user=self.context["request"].user,
            document=uploaded,
            original_filename=metadata["original_filename"],
            file_type=metadata["file_type"],
            file_size=metadata["file_size"],
            parse_status=Resume.ParseStatus.PENDING,
        )
        try:
            with transaction.atomic():
                resume.save()
        except Exception:
            if resume.document.name:
                try:
                    resume.document.storage.delete(resume.document.name)
                except Exception:
                    pass
            raise
        return parse_resume(resume)


class ResumeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Resume
        fields = (
            "id", "original_filename", "file_type", "file_size", "parse_status",
            "is_primary", "created_at", "updated_at",
        )
        read_only_fields = fields


class ResumeDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Resume
        fields = (
            "id", "original_filename", "file_type", "file_size", "parse_status",
            "parse_error", "extracted_text", "extracted_data", "is_primary",
            "created_at", "updated_at",
        )
        read_only_fields = fields


class ExtractedExperienceSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    company = serializers.CharField(max_length=200, required=False, allow_blank=True)
    location = serializers.CharField(max_length=255, required=False, allow_blank=True)
    start_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    end_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    current = serializers.BooleanField(required=False, default=False)
    description = serializers.CharField(required=False, allow_blank=True)


class ExtractedEducationSerializer(serializers.Serializer):
    institution = serializers.CharField(max_length=200)
    degree = serializers.CharField(max_length=200, required=False, allow_blank=True)
    field_of_study = serializers.CharField(max_length=200, required=False, allow_blank=True)
    start_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    end_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)


class ResumeSuggestionsSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    location = serializers.CharField(max_length=255, required=False, allow_blank=True)
    summary = serializers.CharField(required=False, allow_blank=True)
    skills = serializers.ListField(
        child=serializers.CharField(max_length=100), required=False
    )
    technologies = serializers.ListField(
        child=serializers.CharField(max_length=100), required=False
    )
    experience = ExtractedExperienceSerializer(many=True, required=False)
    education = ExtractedEducationSerializer(many=True, required=False)
    languages = serializers.ListField(
        child=serializers.CharField(max_length=100), required=False
    )
    certifications = serializers.ListField(
        child=serializers.CharField(max_length=200), required=False
    )


class ResumeSuggestionsUpdateSerializer(serializers.Serializer):
    extracted_data = ResumeSuggestionsSerializer()


class ApplySuggestionsSerializer(serializers.Serializer):
    fields = serializers.ListField(
        child=serializers.ChoiceField(
            choices=(
                "full_name", "phone", "location", "summary", "skills",
                "technologies", "experience", "education", "languages",
            )
        ),
        allow_empty=False,
    )


def _safe_filename(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join(character for character in name if character.isprintable())
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "resume"
    return name[:255]
