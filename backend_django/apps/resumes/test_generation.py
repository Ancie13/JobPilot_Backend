import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.ai.providers.base import AIProviderError
from apps.applications.models import JobApplication
from apps.resumes.models import GeneratedResume, Resume


User = get_user_model()


def provider_payload():
    return {
        "changes_summary": "Focused the summary and reordered skills.",
        "content": {
            "personal_information": {
                "full_name": "Invented Person", "email": "invented@example.test",
                "phone": "555-0000", "location": "Invented City",
            },
            "professional_title": "Invented role",
            "professional_summary": "Backend engineer who built Python services and improved reliability by 99%.",
            "technical_skills": ["Python", "Kubernetes"],
            "work_experience": [{
                "company": "Invented Company", "position": "Invented Position",
                "start_date": "1990", "end_date": "1991",
                "responsibilities": ["Built Python APIs for Acme."],
                "achievements": ["Improved uptime by 99%."],
            }],
            "projects": [{
                "name": "Made Up Project", "description": "A fabricated project.",
                "technologies": ["Kubernetes"], "contributions": ["Created it."],
            }],
            "education": [{
                "institution": "Made Up University", "degree": "PhD",
                "field_of_study": "Robotics", "start_date": "1980", "end_date": "1985",
                "details": [],
            }],
            "certifications": ["Invented Certification", "Existing Certificate"],
            "languages": ["English", "Klingon"],
        },
    }


class FakeProvider:
    name = "mock"
    model = "test-model"

    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [json.dumps(provider_payload())])
        self.error = error
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"response": self.responses.pop(0) if self.responses else "{}"}


@override_settings(AI_OLLAMA_USER_IDS=())
class GeneratedResumeApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("resume-generation@example.com", "SafePassword!902")
        self.other_user = User.objects.create_user("other-generation@example.com", "SafePassword!902")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.source = Resume.objects.create(
            user=self.user,
            document="resumes/source.pdf",
            original_filename="source.pdf",
            file_type="pdf",
            file_size=100,
            parse_status=Resume.ParseStatus.COMPLETED,
            extracted_text=(
                "Alex Example\nPython\nBackend Engineer at Acme | 2020 - 2024\n"
                "Built Python APIs and maintained internal services."
            ),
            extracted_data={
                "full_name": "Alex Example", "email": "alex@example.com", "phone": "555-1234",
                "location": "Kyiv", "skills": ["Python"], "technologies": ["Python"],
                "experience": [{
                    "title": "Backend Engineer", "company": "Acme", "start_date": "2020",
                    "end_date": "2024", "description": "Built Python APIs and maintained internal services.",
                }],
                "education": [{
                    "institution": "Example University", "degree": "BSc", "field_of_study": "CS",
                    "start_date": "2016", "end_date": "2020", "description": "",
                }],
                "certifications": ["Existing Certificate"], "languages": ["English"],
            },
        )

    def generate(self, provider=None, **overrides):
        payload = {
            "source_resume_id": self.source.pk,
            "target_position": "Python Developer",
            "external_ai_consent": True,
            **overrides,
        }
        provider = provider or FakeProvider()
        with patch("apps.resumes.generation.AIService.provider_for", return_value=provider):
            response = self.client.post("/api/resumes/generate/", payload, format="json")
        return response, provider

    def test_successful_position_generation_preserves_facts_and_original(self):
        before_text = self.source.extracted_text
        before_data = self.source.extracted_data.copy()
        response, provider = self.generate()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(provider.calls), 1)
        result = response.data
        self.assertEqual(result["target_position"], "Python Developer")
        content = result["content"]
        self.assertEqual(content["professional_title"], "Python Developer")
        self.assertEqual(content["personal_information"]["full_name"], "Alex Example")
        self.assertEqual(content["personal_information"]["email"], "alex@example.com")
        self.assertEqual(content["technical_skills"], ["Python"])
        self.assertEqual(content["work_experience"][0]["company"], "Acme")
        self.assertEqual(content["work_experience"][0]["position"], "Backend Engineer")
        self.assertEqual(content["work_experience"][0]["start_date"], "2020")
        self.assertEqual(content["education"][0]["institution"], "Example University")
        self.assertEqual(content["certifications"], ["Existing Certificate"])
        self.assertEqual(content["languages"], ["English"])
        self.assertEqual(content["projects"], [])
        self.assertTrue(any("Unsupported skills" in item for item in result["warnings"]))
        self.assertTrue(any("numeric claim" in item for item in result["warnings"]))
        self.source.refresh_from_db()
        self.assertEqual(self.source.extracted_text, before_text)
        self.assertEqual(self.source.extracted_data, before_data)
        self.assertTrue(GeneratedResume.objects.filter(pk=result["id"], user=self.user).exists())

    def test_vacancy_generation_warns_about_missing_skills_without_adding_them(self):
        response, _ = self.generate(
            target_position="DevOps Engineer",
            job_description="Required: Kubernetes and Terraform.",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["content"]["technical_skills"], ["Python"])
        warning_text = " ".join(response.data["warnings"]).casefold()
        self.assertIn("kubernetes", warning_text)
        self.assertIn("terraform", warning_text)

    def test_owned_saved_job_supplies_target_position_and_description(self):
        job = JobApplication.objects.create(
            user=self.user, title="Backend Developer", description="Build Django APIs.",
        )
        response, provider = self.generate(target_position="", target_job_id=job.pk)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["target_job_id"], job.pk)
        self.assertEqual(response.data["target_position"], "Backend Developer")
        self.assertEqual(response.data["job_description"], "Build Django APIs.")
        self.assertIn("Build Django APIs.", provider.calls[0][-1]["content"])

    def test_missing_and_foreign_source_resumes_are_rejected(self):
        missing = self.client.post("/api/resumes/generate/", {
            "source_resume_id": 99999, "target_position": "Developer", "external_ai_consent": True,
        }, format="json")
        foreign_source = Resume.objects.create(
            user=self.other_user, document="resumes/other.pdf", original_filename="other.pdf",
            file_type="pdf", file_size=10, parse_status=Resume.ParseStatus.COMPLETED,
            extracted_text="Some resume facts.", extracted_data={"skills": ["Python"]},
        )
        foreign = self.client.post("/api/resumes/generate/", {
            "source_resume_id": foreign_source.pk, "target_position": "Developer",
            "external_ai_consent": True,
        }, format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(foreign.status_code, 400)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_foreign_saved_job_is_rejected(self):
        job = JobApplication.objects.create(user=self.other_user, title="Private role")
        response = self.client.post("/api/resumes/generate/", {
            "source_resume_id": self.source.pk, "target_job_id": job.pk,
            "external_ai_consent": True,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_external_provider_requires_explicit_consent(self):
        response = self.client.post("/api/resumes/generate/", {
            "source_resume_id": self.source.pk, "target_position": "Developer",
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("external_ai_consent", response.data)

    def test_account_routed_to_local_ollama_does_not_require_external_consent(self):
        provider = FakeProvider()
        with override_settings(AI_OLLAMA_USER_IDS=(self.user.pk,)):
            with patch("apps.resumes.generation.AIService.provider_for", return_value=provider):
                response = self.client.post("/api/resumes/generate/", {
                    "source_resume_id": self.source.pk,
                    "target_position": "Python Developer",
                }, format="json")
        self.assertEqual(response.status_code, 201, response.data)

    def test_invalid_json_is_retried_once_then_not_saved(self):
        provider = FakeProvider(responses=["not json", "still not json"])
        response, provider = self.generate(provider=provider)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_missing_required_content_is_retried_and_never_saved(self):
        invalid = provider_payload()
        del invalid["content"]["education"]
        provider = FakeProvider(responses=[json.dumps(invalid), json.dumps(invalid)])
        response, provider = self.generate(provider=provider)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_unexpected_content_shape_is_retried_and_never_saved(self):
        invalid = json.dumps({"content": None, "changes_summary": "No content object."})
        provider = FakeProvider(responses=[invalid, invalid])
        response, provider = self.generate(provider=provider)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_provider_failure_returns_error_without_partial_record(self):
        provider = FakeProvider(error=AIProviderError("provider_unavailable", "Provider unavailable.", 503))
        response, _ = self.generate(provider=provider)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(GeneratedResume.objects.count(), 0)

    def test_generate_rejects_client_provider_selection(self):
        response = self.client.post("/api/resumes/generate/", {
            "source_resume_id": self.source.pk, "target_position": "Developer",
            "external_ai_consent": True, "provider": "ollama",
        }, format="json")
        self.assertEqual(response.status_code, 400)

    def test_list_detail_update_delete_and_ownership(self):
        response, _ = self.generate()
        generated_id = response.data["id"]
        list_response = self.client.get("/api/resumes/generated/")
        self.assertEqual([item["id"] for item in list_response.data], [generated_id])
        detail = self.client.get(f"/api/resumes/generated/{generated_id}/")
        self.assertEqual(detail.status_code, 200)
        updated = self.client.patch(f"/api/resumes/generated/{generated_id}/", {
            "target_position": "Senior Python Developer",
            "content": {**detail.data["content"], "professional_title": "Senior Python Developer"},
        }, format="json")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["target_position"], "Senior Python Developer")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.other_user)}")
        self.assertEqual(self.client.get("/api/resumes/generated/").data, [])
        self.assertEqual(self.client.get(f"/api/resumes/generated/{generated_id}/").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/resumes/generated/{generated_id}/").status_code, 404)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        deleted = self.client.delete(f"/api/resumes/generated/{generated_id}/")
        self.assertEqual(deleted.status_code, 204)
        self.source.refresh_from_db()
        self.assertTrue(self.source.document.name.endswith("source.pdf"))


class FakeRoutedProvider(FakeProvider):
    pass
