from rest_framework import serializers

from apps.ai.services import requires_external_consent
from apps.applications.models import JobApplication
from apps.resumes.models import GeneratedResume, Resume


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, dict):
            extra = set(data) - set(self.fields)
            if extra:
                raise serializers.ValidationError({key: "Unknown field." for key in sorted(extra)})
        return super().to_internal_value(data)


class GeneratedPersonalInformationSerializer(StrictSerializer):
    full_name = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    email = serializers.CharField(max_length=254, allow_blank=True, required=False, default="")
    phone = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    location = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")


class GeneratedExperienceSerializer(StrictSerializer):
    company = serializers.CharField(max_length=200, allow_blank=True)
    position = serializers.CharField(max_length=200, allow_blank=True)
    start_date = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    end_date = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    responsibilities = serializers.ListField(
        child=serializers.CharField(max_length=2000), max_length=40
    )
    achievements = serializers.ListField(
        child=serializers.CharField(max_length=2000), max_length=40
    )


class GeneratedProjectSerializer(StrictSerializer):
    name = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=4000, allow_blank=True, required=False, default="")
    technologies = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=50
    )
    contributions = serializers.ListField(
        child=serializers.CharField(max_length=2000), max_length=40
    )


class GeneratedEducationSerializer(StrictSerializer):
    institution = serializers.CharField(max_length=200, allow_blank=True)
    degree = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    field_of_study = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    start_date = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    end_date = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    details = serializers.ListField(
        child=serializers.CharField(max_length=2000), max_length=30
    )


class GeneratedResumeContentSerializer(StrictSerializer):
    personal_information = GeneratedPersonalInformationSerializer()
    professional_title = serializers.CharField(max_length=255)
    professional_summary = serializers.CharField(max_length=5000, allow_blank=True)
    technical_skills = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=100
    )
    work_experience = GeneratedExperienceSerializer(many=True, max_length=50)
    projects = GeneratedProjectSerializer(many=True, max_length=50)
    education = GeneratedEducationSerializer(many=True, max_length=50)
    certifications = serializers.ListField(
        child=serializers.CharField(max_length=200), max_length=100
    )
    languages = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=100
    )


class ResumeGenerationRequestSerializer(serializers.Serializer):
    source_resume_id = serializers.IntegerField(min_value=1)
    target_position = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    target_job_id = serializers.IntegerField(min_value=1, required=False)
    job_description = serializers.CharField(max_length=30000, required=False, allow_blank=True, default="")
    additional_instructions = serializers.CharField(max_length=5000, required=False, allow_blank=True, default="")
    external_ai_consent = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        forbidden = {"provider", "isAdmin", "is_admin"}.intersection(self.initial_data)
        if forbidden:
            raise serializers.ValidationError({
                key: "Provider routing is controlled by the backend." for key in forbidden
            })
        user = self.context["request"].user
        if requires_external_consent(user) and not attrs["external_ai_consent"]:
            raise serializers.ValidationError({
                "external_ai_consent": "Explicit consent is required before sending resume data to an external AI provider."
            })
        source_resume = Resume.objects.filter(
            user=user, pk=attrs["source_resume_id"]
        ).first()
        if source_resume is None:
            raise serializers.ValidationError({"source_resume_id": "The source resume was not found."})
        if source_resume.parse_status != Resume.ParseStatus.COMPLETED:
            raise serializers.ValidationError({"source_resume_id": "The source resume must be successfully parsed first."})
        target_job = None
        if attrs.get("target_job_id") is not None:
            target_job = JobApplication.objects.filter(
                user=user, pk=attrs["target_job_id"]
            ).first()
            if target_job is None:
                raise serializers.ValidationError({"target_job_id": "The saved job was not found."})
        position = attrs["target_position"].strip()
        if not position and target_job:
            position = target_job.title.strip()
        if not position:
            raise serializers.ValidationError({"target_position": "Provide a target position or an owned saved job."})
        description = attrs["job_description"].strip()
        if not description and target_job:
            description = target_job.description
        attrs["target_position"] = position
        attrs["job_description"] = description
        attrs["_source_resume"] = source_resume
        attrs["_target_job"] = target_job
        return attrs


class GeneratedResumeSerializer(serializers.ModelSerializer):
    source_resume_id = serializers.IntegerField(read_only=True)
    target_job_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = GeneratedResume
        fields = (
            "id", "source_resume_id", "target_job_id", "target_position",
            "job_description", "additional_instructions", "content",
            "changes_summary", "warnings", "created_at", "updated_at",
        )
        read_only_fields = fields


class GeneratedResumeUpdateSerializer(serializers.Serializer):
    target_position = serializers.CharField(max_length=255, required=False)
    job_description = serializers.CharField(max_length=30000, required=False, allow_blank=True)
    additional_instructions = serializers.CharField(max_length=5000, required=False, allow_blank=True)
    content = GeneratedResumeContentSerializer(required=False)

    def validate_target_position(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value


