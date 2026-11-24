from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from docx import Document
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.profiles.models import CandidateProfile
from apps.resumes.models import Resume


class ResumeApiTests(TestCase):
    def setUp(self):
        self.storage_dir = TemporaryDirectory()
        self.storage_settings = override_settings(
            STORAGES={
                "default": {
                    "BACKEND": "apps.resumes.storage.PrivateFileSystemStorage",
                    "OPTIONS": {"location": self.storage_dir.name},
                },
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
                },
            }
        )
        self.storage_settings.enable()
        self.addCleanup(self.storage_settings.disable)
        self.addCleanup(self.storage_dir.cleanup)

        self.user = User.objects.create_user("resume@example.com", "SafePassword!902")
        self.other_user = User.objects.create_user("other-resume@example.com", "SafePassword!902")
        self.client = APIClient()
        self.url = "/api/resumes/"
        self.authenticate_as(self.user)

    def authenticate_as(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def upload(self, filename, content, client=None):
        return (client or self.client).post(
            self.url,
            {"document": SimpleUploadedFile(filename, content)},
            format="multipart",
        )

    def make_docx(self, text_blocks=()):
        document = Document()
        for text in text_blocks:
            document.add_paragraph(text)
        stream = BytesIO()
        document.save(stream)
        return stream.getvalue()

    def make_pdf(self, text=""):
        stream_content = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii")
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length " + str(len(stream_content)).encode("ascii") + b" >>\nstream\n" + stream_content + b"\nendstream",
        ]
        content = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for index, obj in enumerate(objects, start=1):
            offsets.append(len(content))
            content.extend(f"{index} 0 obj\n".encode("ascii"))
            content.extend(obj + b"\nendobj\n")
        xref_offset = len(content)
        content.extend(b"xref\n0 6\n0000000000 65535 f \n")
        for offset in offsets[1:]:
            content.extend(f"{offset:010} 00000 n \n".encode("ascii"))
        content.extend(
            f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode("ascii")
        )
        return bytes(content)

    def test_uploads_and_parses_pdf(self):
        response = self.upload(
            "jane.pdf",
            self.make_pdf("Full Name: Jane Doe\nEmail: jane@example.com\nLocation: Kyiv"),
        )
        self.assertEqual(response.status_code, 201)
        parsed = self.client.get(f"{self.url}{response.data['id']}/parsed/")
        self.assertEqual(parsed.data["parse_status"], "completed")
        self.assertEqual(parsed.data["extracted_data"]["full_name"], "Jane Doe")
        self.assertEqual(parsed.data["extracted_data"]["email"], "jane@example.com")
        self.assertEqual(parsed.data["extracted_data"]["location"], "Kyiv")
        self.assertIn("Full Name: Jane Doe", parsed.data["extracted_text"])

    def test_uploads_docx_and_extracts_profile_suggestions(self):
        response = self.upload(
            "candidate.docx",
            self.make_docx(
                [
                    "Full Name: Alex Example",
                    "Email: alex@example.com",
                    "Phone: +1 415 555 0100",
                    "Location: Toronto, Canada",
                    "Professional Summary",
                    "Backend engineer with a focus on reliable systems.",
                    "Skills",
                    "Python, Django, PostgreSQL",
                    "Experience",
                    "Senior Engineer at Acme | 2021 - Present",
                    "Education",
                    "BSc, Computer Science at Example University | 2015 - 2019",
                    "Languages",
                    "English; French",
                    "Certifications",
                    "AWS Certified Developer, Kubernetes CKA",
                ]
            ),
        )
        self.assertEqual(response.status_code, 201)
        parsed = self.client.get(f"{self.url}{response.data['id']}/parsed/").data[
            "extracted_data"
        ]
        self.assertEqual(parsed["full_name"], "Alex Example")
        self.assertEqual(parsed["skills"], ["Python", "Django", "PostgreSQL"])
        self.assertEqual(parsed["summary"], "Backend engineer with a focus on reliable systems.")
        self.assertEqual(parsed["experience"][0]["company"], "Acme")
        self.assertEqual(parsed["education"][0]["institution"], "Example University")
        self.assertEqual(parsed["languages"], ["English", "French"])
        self.assertEqual(parsed["certifications"], ["AWS Certified Developer", "Kubernetes CKA"])
        self.assertFalse(CandidateProfile.objects.filter(user=self.user).exists())

    def test_empty_but_valid_docx_is_saved_with_empty_suggestions(self):
        response = self.upload("empty.docx", self.make_docx())
        self.assertEqual(response.status_code, 201)
        parsed = self.client.get(f"{self.url}{response.data['id']}/parsed/").data
        self.assertEqual(parsed["parse_status"], "completed")
        self.assertEqual(parsed["extracted_data"]["skills"], [])
        self.assertEqual(parsed["extracted_data"]["full_name"], "")

    def test_rejects_unsupported_empty_corrupt_and_mismatched_files(self):
        bad_uploads = [
            ("candidate.txt", b"resume"),
            ("empty.pdf", b""),
            ("broken.pdf", b"%PDF-1.4 not actually a valid PDF"),
            ("broken.docx", b"PK\x03\x04not a zip file"),
            ("wrong-extension.pdf", self.make_docx(["Full Name: Alex Example"])),
        ]
        for filename, content in bad_uploads:
            with self.subTest(filename=filename):
                response = self.upload(filename, content)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Resume.objects.count(), 0)

    @override_settings(RESUME_MAX_UPLOAD_BYTES=20)
    def test_rejects_files_above_size_limit(self):
        response = self.upload("large.docx", self.make_docx(["x" * 100]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Resume.objects.count(), 0)

    def test_authenticated_download_does_not_return_a_public_url(self):
        response = self.upload("private.docx", self.make_docx(["Private CV"]))
        resume_id = response.data["id"]
        download = self.client.get(f"{self.url}{resume_id}/download/")
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        self.assertEqual(download["Cache-Control"], "private, no-store")
        download.close()
        with self.assertRaises(NotImplementedError):
            _ = Resume.objects.get(pk=resume_id).document.url

    def test_parsed_information_can_be_corrected_by_owner(self):
        response = self.upload("review.docx", self.make_docx(["Skills", "Python"]))
        resume_id = response.data["id"]
        corrected = self.client.patch(
            f"{self.url}{resume_id}/parsed/",
            {"extracted_data": {"full_name": "Corrected Name", "skills": ["Python", "Django"]}},
            format="json",
        )
        self.assertEqual(corrected.status_code, 200)
        self.assertEqual(corrected.data["extracted_data"]["skills"], ["Python", "Django"])
        invalid = self.client.patch(
            f"{self.url}{resume_id}/parsed/",
            {"extracted_data": {"languages": "English"}},
            format="json",
        )
        self.assertEqual(invalid.status_code, 400)

    def test_detail_patch_updates_parsed_information(self):
        response = self.upload("editable.docx", self.make_docx())
        detail_url = f"{self.url}{response.data['id']}/"
        updated = self.client.patch(
            detail_url,
            {"extracted_data": {"location": "Kyiv", "skills": ["Python"]}},
            format="json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["extracted_data"]["location"], "Kyiv")
        self.assertEqual(updated.data["extracted_data"]["skills"], ["Python"])
        self.assertEqual(self.client.get(self.url).data[0]["parse_status"], "completed")

    def test_parse_failure_keeps_original_file_and_can_be_retried(self):
        original = self.make_docx(["Skills", "Python"])
        with patch("apps.resumes.services.extract_document_text", side_effect=RuntimeError):
            response = self.upload("retry.docx", original)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["parse_status"], "failed")
        resume = Resume.objects.get(pk=response.data["id"])
        self.assertTrue(resume.document.storage.exists(resume.document.name))
        with resume.document.open("rb") as stored:
            self.assertEqual(stored.read(), original)

        retried = self.client.post(f"{self.url}{resume.pk}/parse/")
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.data["parse_status"], "completed")
        self.assertIn("Python", retried.data["extracted_text"])
        self.assertEqual(retried.data["parse_error"], "")

    def test_profile_suggestions_apply_only_after_confirmation_and_preserve_manual_values(self):
        CandidateProfile.objects.create(
            user=self.user,
            location="Manually entered location",
            skills=["python", "SQL"],
            preferred_technologies=["Django"],
        )
        response = self.upload(
            "suggestions.docx",
            self.make_docx(
                [
                    "Full Name: Jamie Candidate",
                    "Location: Extracted location",
                    "Skills",
                    "Python, Django, Kubernetes",
                ]
            ),
        )
        resume_id = response.data["id"]
        profile = CandidateProfile.objects.get(user=self.user)
        self.assertEqual(profile.skills, ["python", "SQL"])

        applied = self.client.post(
            f"{self.url}{resume_id}/apply-suggestions/",
            {"fields": ["full_name", "location", "skills", "technologies"]},
            format="json",
        )
        self.assertEqual(applied.status_code, 200)
        self.assertIn("full_name", applied.data["applied"])
        self.assertIn("location", applied.data["skipped"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Jamie")
        profile.refresh_from_db()
        self.assertEqual(profile.location, "Manually entered location")
        self.assertEqual(profile.skills, ["python", "SQL", "Django", "Kubernetes"])
        self.assertEqual(profile.preferred_technologies, ["Django", "Python", "Kubernetes"])

    def test_resume_data_and_operations_are_isolated_by_user(self):
        response = self.upload("owned.docx", self.make_docx(["Skills", "Python"]))
        resume_id = response.data["id"]
        self.authenticate_as(self.other_user)
        self.assertEqual(self.client.get(self.url).data, [])
        self.assertEqual(self.client.get(f"{self.url}{resume_id}/").status_code, 404)
        self.assertEqual(self.client.get(f"{self.url}{resume_id}/parsed/").status_code, 404)
        self.assertEqual(self.client.get(f"{self.url}{resume_id}/download/").status_code, 404)
        self.assertEqual(self.client.delete(f"{self.url}{resume_id}/").status_code, 404)
        self.assertEqual(self.client.post(f"{self.url}{resume_id}/parse/").status_code, 404)
        self.assertEqual(self.client.post(f"{self.url}{resume_id}/set-primary/").status_code, 404)

    def test_deleting_resume_removes_stored_file(self):
        response = self.upload("to-delete.pdf", self.make_pdf("Full Name: Delete Me"))
        resume = Resume.objects.get(pk=response.data["id"])
        stored_name = resume.document.name
        storage = resume.document.storage
        self.assertTrue(storage.exists(stored_name))
        deleted = self.client.delete(f"{self.url}{resume.pk}/")
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(storage.exists(stored_name))

    def test_only_one_resume_can_be_primary(self):
        first = self.upload("first.docx", self.make_docx()).data["id"]
        second = self.upload("second.docx", self.make_docx()).data["id"]
        primary = self.client.post(f"{self.url}{first}/set-primary/")
        self.assertEqual(primary.status_code, 200)
        self.assertTrue(primary.data["is_primary"])
        changed = self.client.post(f"{self.url}{second}/set-primary/")
        self.assertTrue(changed.data["is_primary"])
        self.assertFalse(Resume.objects.get(pk=first).is_primary)
        self.assertEqual(Resume.objects.filter(user=self.user, is_primary=True).count(), 1)

    def test_resume_endpoints_require_jwt(self):
        client = APIClient()
        self.assertEqual(client.get(self.url).status_code, 401)
        self.assertEqual(
            client.post(self.url, {"document": SimpleUploadedFile("x.pdf", self.make_pdf())}).status_code,
            401,
        )
