from rest_framework import serializers

from apps.profiles.models import CandidateProfile


class ExperienceItemSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    company = serializers.CharField(max_length=200, required=False, allow_blank=True)
    location = serializers.CharField(max_length=255, required=False, allow_blank=True)
    start_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    end_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    current = serializers.BooleanField(required=False, default=False)
    description = serializers.CharField(required=False, allow_blank=True)


class EducationItemSerializer(serializers.Serializer):
    institution = serializers.CharField(max_length=200)
    degree = serializers.CharField(max_length=200, required=False, allow_blank=True)
    field_of_study = serializers.CharField(max_length=200, required=False, allow_blank=True)
    start_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    end_date = serializers.CharField(max_length=40, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)


class LanguageItemSerializer(serializers.Serializer):
    language = serializers.CharField(max_length=100)
    proficiency = serializers.CharField(max_length=100, required=False, allow_blank=True)


class CandidateProfileSerializer(serializers.ModelSerializer):
    desired_positions = serializers.ListField(
        child=serializers.CharField(max_length=200), required=False
    )
    skills = serializers.ListField(child=serializers.CharField(max_length=100), required=False)
    preferred_technologies = serializers.ListField(
        child=serializers.CharField(max_length=100), required=False
    )
    work_preferences = serializers.ListField(
        child=serializers.ChoiceField(choices=("remote", "hybrid", "onsite")),
        required=False,
    )
    employment_preferences = serializers.ListField(
        child=serializers.ChoiceField(choices=("full-time", "part-time", "contract", "internship", "temporary", "freelance")),
        required=False,
    )
    experience = serializers.ListField(
        child=serializers.DictField(), required=False
    )
    education = serializers.ListField(
        child=serializers.DictField(), required=False
    )
    languages = serializers.ListField(
        child=serializers.DictField(), required=False
    )

    class Meta:
        model = CandidateProfile
        fields = (
            "phone", "location", "summary", "desired_positions", "skills",
            "preferred_technologies", "experience", "education", "languages",
            "work_preferences", "salary_min", "salary_max", "salary_currency",
            "employment_preferences",
            "updated_at",
        )
        read_only_fields = ("updated_at",)

    def validate_experience(self, value):
        return self._validate_items(value, ExperienceItemSerializer(), "experience")

    def validate_education(self, value):
        return self._validate_items(value, EducationItemSerializer(), "education")

    def validate_languages(self, value):
        return self._validate_items(value, LanguageItemSerializer(), "languages")

    @staticmethod
    def _validate_items(value, item_serializer, field_name):
        validated = []
        errors = []
        for item in value:
            serializer = item_serializer.__class__(data=item)
            if serializer.is_valid():
                validated.append(serializer.validated_data)
                errors.append({})
            else:
                validated.append(item)
                errors.append(serializer.errors)
        if any(errors):
            raise serializers.ValidationError(errors)
        return validated

    def validate(self, attrs):
        minimum = attrs.get("salary_min", getattr(self.instance, "salary_min", None))
        maximum = attrs.get("salary_max", getattr(self.instance, "salary_max", None))
        if minimum is not None and maximum is not None and minimum > maximum:
            raise serializers.ValidationError({"salary_max": "Must be greater than or equal to salary_min."})
        currency = attrs.get("salary_currency")
        if currency:
            attrs["salary_currency"] = currency.upper()
        return attrs
