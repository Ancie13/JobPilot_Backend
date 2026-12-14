from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.applications.models import ApplicationStatusHistory, JobApplication
from apps.resumes.models import Resume


class ApplicationApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("applicant@example.com", "SafePassword!902")
        self.other_user = User.objects.create_user("other-applicant@example.com", "SafePassword!902")
        self.client = APIClient()
        self.url = "/api/applications/"
        self.authenticate_as(self.user)

    def authenticate_as(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def payload(self, **overrides):
        data = {
            "source": "arbeitnow",
            "source_id": "job-1",
            "title": "Backend Engineer",
            "company": "Example Ltd",
            "location": "Remote",
            "url": "https://jobs.example.test/1",
            "description": "Long-lived job listing snapshot",
            "employment_type": "full_time",
            "salary_text": "EUR 70k",
            "published_at": "2026-10-20T10:00:00Z",
        }
        data.update(overrides)
        return data

    def create(self, **overrides):
        return self.client.post(self.url, self.payload(**overrides), format="json")

    def test_create_saves_job_snapshot_and_initial_status_history(self):
        response = self.create(user_id=self.other_user.pk)
        self.assertEqual(response.status_code, 201)
        application = JobApplication.objects.get(pk=response.data["id"])
        self.assertEqual(application.user, self.user)
        self.assertEqual(application.description, "Long-lived job listing snapshot")
        self.assertEqual(application.status, JobApplication.Status.SAVED)
        history = application.status_history.get()
        self.assertEqual(history.previous_status, "")
        self.assertEqual(history.new_status, "saved")
        self.assertEqual(response.data["status_history"][0]["new_status"], "saved")

    def test_create_applied_status_sets_date_and_history(self):
        response = self.create(
            source_id="applied-1",
            url="https://jobs.example.test/applied",
            status="applied",
        )
        self.assertEqual(response.status_code, 201)
        application = JobApplication.objects.get(pk=response.data["id"])
        self.assertEqual(application.application_date, timezone.localdate())
        self.assertEqual(application.status_history.get().new_status, "applied")

    def test_duplicate_provider_id_or_url_returns_conflict(self):
        first = self.create()
        self.assertEqual(first.status_code, 201)
        duplicate_id = self.create(url="https://jobs.example.test/other")
        self.assertEqual(duplicate_id.status_code, 409)
        duplicate_url = self.create(source="remotive", source_id="other")
        self.assertEqual(duplicate_url.status_code, 409)
        self.assertEqual(JobApplication.objects.filter(user=self.user).count(), 1)

    def test_duplicate_url_normalization_ignores_case_query_and_trailing_slash(self):
        self.assertEqual(self.create().status_code, 201)
        duplicate = self.create(
            source="remotive",
            source_id="different-id",
            url="HTTPS://JOBS.EXAMPLE.TEST/1/?utm_source=board",
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_status_change_records_history_and_is_idempotent(self):
        application = self.create().data
        endpoint = f"{self.url}{application['id']}/status/"
        response = self.client.post(
            endpoint, {"status": "applied", "note": "Submitted online"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        updated = JobApplication.objects.get(pk=application["id"])
        self.assertEqual(updated.status, "applied")
        self.assertEqual(updated.application_date, timezone.localdate())
        self.assertEqual(updated.status_history.count(), 2)
        self.assertEqual(updated.status_history.last().previous_status, "saved")
        self.assertEqual(updated.status_history.last().note, "Submitted online")

        unchanged = self.client.post(endpoint, {"status": "applied"}, format="json")
        self.assertEqual(unchanged.status_code, 200)
        self.assertEqual(updated.status_history.count(), 2)

    def test_patch_updates_fields_but_status_has_a_dedicated_history_endpoint(self):
        application = self.create().data
        endpoint = f"{self.url}{application['id']}/"
        response = self.client.patch(
            endpoint,
            {"contact_name": "Recruiter", "application_source": "Company website", "status": "offer"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["contact_name"], "Recruiter")
        self.assertEqual(response.data["status"], "saved")
        self.assertEqual(JobApplication.objects.get(pk=application["id"]).status_history.count(), 1)

    def test_resume_association_must_belong_to_request_user_and_can_be_cleared(self):
        own_resume = Resume.objects.create(
            user=self.user,
            document="resumes/1/sample.pdf",
            original_filename="sample.pdf",
            file_type="pdf",
            file_size=100,
        )
        foreign_resume = Resume.objects.create(
            user=self.other_user,
            document="resumes/2/foreign.pdf",
            original_filename="foreign.pdf",
            file_type="pdf",
            file_size=100,
        )
        response = self.create(resume=own_resume.pk)
        self.assertEqual(response.status_code, 201)
        detail = f"{self.url}{response.data['id']}/"
        rejected = self.client.patch(detail, {"resume": foreign_resume.pk}, format="json")
        self.assertEqual(rejected.status_code, 400)
        cleared = self.client.patch(detail, {"resume": None}, format="json")
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.data["resume"])

    def test_notes_are_appended_and_returned_with_application_details(self):
        application = self.create().data
        endpoint = f"{self.url}{application['id']}/notes/"
        response = self.client.post(endpoint, {"body": "Follow up on Friday"}, format="json")
        self.assertEqual(response.status_code, 201)
        detail = self.client.get(f"{self.url}{application['id']}/")
        self.assertEqual(detail.data["personal_notes"][0]["body"], "Follow up on Friday")
        self.assertEqual(
            self.client.post(endpoint, {"body": "  "}, format="json").status_code, 400
        )

    def test_list_filters_and_paginates_user_applications(self):
        first = self.create(source_id="filter-a", url="https://jobs.example.test/a")
        second = self.create(
            source_id="filter-b",
            url="https://jobs.example.test/b",
            title="Data Analyst",
            company="Other Corp",
            application_source="Referral",
            status="applied",
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        page = self.client.get(f"{self.url}?status=saved&page_size=1")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.data["count"], 1)
        self.assertEqual(len(page.data["results"]), 1)
        filtered = self.client.get(f"{self.url}?company=other&position=analyst&source=referral")
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual(filtered.data["results"][0]["title"], "Data Analyst")
        invalid = self.client.get(f"{self.url}?status=unknown")
        self.assertEqual(invalid.status_code, 400)
        bad_range = self.client.get(f"{self.url}?date_from=2026-12-01&date_to=2026-01-01")
        self.assertEqual(bad_range.status_code, 400)

    def test_all_application_routes_are_user_scoped(self):
        application = self.create().data
        app_id = application["id"]
        self.authenticate_as(self.other_user)
        self.assertEqual(self.client.get(self.url).data["count"], 0)
        self.assertEqual(self.client.get(f"{self.url}{app_id}/").status_code, 404)
        self.assertEqual(
            self.client.patch(f"{self.url}{app_id}/", {"company": "Private"}, format="json").status_code,
            404,
        )
        self.assertEqual(
            self.client.post(f"{self.url}{app_id}/status/", {"status": "offer"}, format="json").status_code,
            404,
        )
        self.assertEqual(self.client.get(f"{self.url}{app_id}/history/").status_code, 404)
        self.assertEqual(
            self.client.post(f"{self.url}{app_id}/notes/", {"body": "secret"}, format="json").status_code,
            404,
        )
        self.assertEqual(self.client.delete(f"{self.url}{app_id}/").status_code, 404)
        self.assertTrue(JobApplication.objects.filter(pk=app_id, user=self.user).exists())

    def test_endpoints_require_jwt_and_invalid_fields_are_rejected(self):
        client = APIClient()
        self.assertEqual(client.get(self.url).status_code, 401)
        self.assertEqual(client.post(self.url, {}, format="json").status_code, 401)
        self.assertEqual(self.create(title="").status_code, 400)
        self.assertEqual(self.create(status="not-a-status").status_code, 400)

    def test_history_endpoint_returns_owner_status_history(self):
        application = self.create().data
        self.client.post(
            f"{self.url}{application['id']}/status/", {"status": "interview"}, format="json"
        )
        history = self.client.get(f"{self.url}{application['id']}/history/")
        self.assertEqual(history.status_code, 200)
        self.assertEqual([item["new_status"] for item in history.data], ["saved", "interview"])


class ApplicationAutomationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("automation@example.com", "SafePassword!902")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.url = "/api/applications/"

    def payload(self, **overrides):
        data = {
            "source": "arbeitnow",
            "source_id": "auto-job-1",
            "title": "Senior Python Developer",
            "company": "AutoHire Ltd",
            "location": "Remote",
            "url": "https://jobs.example.test/auto-1",
            "description": "We are looking for a Python developer with Django and React experience.",
            "employment_type": "full_time",
            "salary_text": "EUR 70k",
            "published_at": "2026-10-20T10:00:00Z",
        }
        data.update(overrides)
        return data

    def create(self, **overrides):
        return self.client.post(self.url, self.payload(**overrides), format="json")

    def test_automation_start_prepares_application(self):
        response = self.create()
        self.assertEqual(response.status_code, 201)
        app_id = response.data["id"]

        start_response = self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )
        self.assertEqual(start_response.status_code, 200)
        self.assertEqual(start_response.data["status"], "prepared")
        self.assertEqual(start_response.data["package"]["job_info"]["title"], "Senior Python Developer")

    def test_automation_start_creates_application_answers(self):
        response = self.create()
        self.assertEqual(response.status_code, 201)
        app_id = response.data["id"]

        self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )

        answers_response = self.client.get(f"{self.url}{app_id}/automation/answers/")
        self.assertEqual(answers_response.status_code, 200)
        self.assertGreaterEqual(len(answers_response.data), 1)
        email_answer = next(
            (a for a in answers_response.data if a["field_name"] == "email"), None
        )
        self.assertIsNotNone(email_answer)
        self.assertEqual(email_answer["answer"], "automation@example.com")

    def test_automation_review_get(self):
        response = self.create()
        app_id = response.data["id"]
        self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )

        review_response = self.client.get(f"{self.url}{app_id}/automation/review/")
        self.assertEqual(review_response.status_code, 200)
        self.assertEqual(review_response.data["title"], "Senior Python Developer")
        self.assertEqual(review_response.data["company"], "AutoHire Ltd")

    def test_automation_confirm_without_authorization_returns_403(self):
        response = self.create()
        app_id = response.data["id"]
        self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )

        confirm_response = self.client.post(
            f"{self.url}{app_id}/automation/confirm/",
            {"authorized": False},
            format="json",
        )
        self.assertEqual(confirm_response.status_code, 403)

    def test_automation_confirm_with_authorization_submits(self):
        response = self.create()
        app_id = response.data["id"]
        self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )

        confirm_response = self.client.post(
            f"{self.url}{app_id}/automation/confirm/",
            {"authorized": True},
            format="json",
        )
        self.assertEqual(confirm_response.status_code, 200)
        self.assertEqual(confirm_response.data["status"], "submitted")

        app = JobApplication.objects.get(pk=app_id)
        self.assertEqual(app.status, JobApplication.Status.APPLIED)
        self.assertEqual(app.automation_status, JobApplication.AutomationStatus.SUBMITTED)

    def test_automation_status_endpoint(self):
        response = self.create()
        app_id = response.data["id"]

        status_response = self.client.get(f"{self.url}{app_id}/automation/status/")
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.data["application_id"], app_id)

    def test_automation_routes_are_user_scoped(self):
        response = self.create()
        app_id = response.data["id"]

        other_user = User.objects.create_user("other-auto@example.com", "SafePassword!902")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(other_user)}")

        self.assertEqual(
            self.client.post(f"{self.url}{app_id}/automation/start/", {}, format="json").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"{self.url}{app_id}/automation/status/").status_code,
            404,
        )

    def test_idempotency_prevents_duplicate_start(self):
        response = self.create()
        app_id = response.data["id"]

        first_start = self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )
        self.assertEqual(first_start.status_code, 200)

        second_start = self.client.post(
            f"{self.url}{app_id}/automation/start/",
            {"external_ai_consent": False},
            format="json",
        )
        self.assertEqual(second_start.status_code, 200)
        self.assertEqual(second_start.data["application_id"], app_id)
        self.assertEqual(JobApplication.objects.filter(user=self.user).count(), 1)
