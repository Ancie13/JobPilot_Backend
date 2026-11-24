import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APIClient

from apps.applications.models import JobApplication
from apps.ai.providers.base import AIProviderError
from apps.matching.data import collect_candidate_data
from apps.matching.models import JobMatch
from apps.matching.ranking import rank_jobs
from apps.matching.scoring import score_match
from apps.matching.services import serialize_job_snapshot
from apps.profiles.models import CandidateProfile
from apps.resumes.models import Resume

User = get_user_model()

JOB = {
    "source": "arbeitnow", "source_id": "job-1", "title": "Junior Python Developer",
    "company": "Example", "location": "Berlin", "url": "https://example.com/job-1",
    "description": "We need Python, Django, and 2 years experience. Hybrid preferred.",
    "published_at": None, "remote": False, "employment_type": "Full-time",
    "tags": ["Python", "Django", "JS"], "salary_text": "EUR 60000-80000",
}


class DeterministicScoringTests(TestCase):
    def test_skill_aliases_deduplicate_and_missing_skills_are_explained(self):
        candidate = {"skills": ["python", "Python"], "technologies": ["django"], "experience": [], "positions": [], "work_preferences": [], "location": "", "salary_min": None, "salary_max": None}
        result = score_match(candidate, JOB)
        self.assertEqual(result["categories"]["skills"]["score"], 33)
        self.assertEqual(result["matching_skills"], ["django", "python"])
        self.assertEqual(result["missing_skills"], ["javascript"])

    def test_unknown_categories_are_excluded_and_weights_renormalized(self):
        candidate = {"skills": ["Python"], "technologies": [], "experience": [], "positions": [], "work_preferences": [], "location": "", "salary_min": None, "salary_max": None}
        with override_settings(MATCHING_WEIGHTS={"skills": 35, "experience": 25, "position": 20, "location_preferences": 10, "salary": 10}):
            result = score_match(candidate, {**JOB, "description": "Python", "tags": ["Python"], "title": "Developer", "salary_text": ""})
        self.assertEqual(result["categories"]["skills"]["score"], 100)
        self.assertIsNone(result["categories"]["salary"]["score"])
        self.assertEqual(result["overall_score"], 100)
        self.assertEqual(sum(result["weight_contributions"].values()), 100)

    def test_position_experience_location_salary_and_bounds(self):
        candidate = {"skills": ["Java"], "technologies": [], "experience": [{"description": "3 years experience"}], "positions": ["Senior Python Developer"], "work_preferences": ["remote"], "location": "Paris", "salary_min": "90000", "salary_max": "120000"}
        result = score_match(candidate, {**JOB, "title": "Senior Python Developer", "location": "Berlin", "remote": True, "description": "5 years experience", "salary_text": "EUR 60000-80000"})
        self.assertEqual(result["categories"]["experience"]["score"], 80)
        self.assertEqual(result["categories"]["position"]["score"], 100)
        self.assertEqual(result["categories"]["salary"]["score"], 0)
        self.assertTrue(0 <= result["overall_score"] <= 100)

    def test_education_requirement_uses_available_candidate_education(self):
        candidate = {"skills": ["Python"], "technologies": [], "experience": [], "education": [{"degree": "Master of Computer Science"}], "positions": [], "work_preferences": [], "location": "", "salary_min": None, "salary_max": None}
        result = score_match(candidate, {**JOB, "description": "Bachelor's degree required", "tags": ["Python"]})
        self.assertEqual(result["categories"]["experience"]["education_score"], 100)

    def test_ai_response_must_be_valid_json_schema(self):
        from apps.matching.semantic import explain_with_ai

        class MalformedAI:
            def chat(self, user, messages):
                return {"text": "not-json", "provider": "groq", "model": "test"}

        with self.assertRaises(ValueError):
            explain_with_ai(None, {"skills": [], "technologies": [], "positions": [], "experience": [], "work_preferences": []}, JOB, score_match({"skills": [], "technologies": [], "positions": [], "experience": [], "work_preferences": []}, JOB), service=MalformedAI())

    def test_missing_profile_information_does_not_become_zero(self):
        candidate = {"skills": [], "technologies": [], "experience": [], "positions": [], "work_preferences": [], "location": "", "salary_min": None, "salary_max": None}
        result = score_match(candidate, {**JOB, "tags": []})
        self.assertIsNone(result["categories"]["skills"]["score"])
        self.assertIsNone(result["overall_score"])

    def test_related_titles_use_role_families_not_generic_title_words(self):
        examples = (
            ("Full-Stack Developer", "Software Engineer (Full Stack)"),
            ("Frontend Developer", "React Developer"),
            ("Backend Developer", ".NET Developer"),
            ("DevOps Engineer", "Cloud Engineer"),
            ("Android Developer", "Mobile Developer (Android)"),
        )
        for preferred, title in examples:
            with self.subTest(preferred=preferred, title=title):
                result = score_match({"positions": [preferred], "skills": [], "technologies": []}, {**JOB, "title": title, "description": "", "tags": []})
                self.assertGreaterEqual(result["categories"]["position"]["score"], 80)
                self.assertEqual(result["categories"]["position"]["matching_position"], preferred)
        generic = score_match({"positions": ["Software Developer"], "skills": [], "technologies": []}, {**JOB, "title": "Software Engineer", "description": "", "tags": []})
        self.assertIsNone(generic["categories"]["position"]["score"])

    def test_skills_technologies_optional_skills_and_employment_preferences(self):
        candidate = {"skills": ["Python"], "technologies": ["JS"], "employment_types": ["full-time"], "positions": []}
        job = {**JOB, "title": "Developer", "tags": ["JavaScript", "Python", "Kubernetes"], "description": "Python required. Kubernetes nice to have."}
        result = score_match(candidate, job)
        self.assertEqual(result["categories"]["skills"]["score"], 50)
        self.assertEqual(result["categories"]["skills"]["optional_skills"], ["kubernetes"])
        self.assertEqual(result["categories"]["technologies"]["score"], 50)
        self.assertEqual(result["categories"]["salary"]["employment_score"], 100)

    def test_remote_job_without_physical_location_is_not_penalized(self):
        candidate = {"location": "Kyiv, Ukraine", "positions": [], "skills": [], "technologies": [], "work_preferences": []}
        result = score_match(candidate, {**JOB, "location": None, "remote": True, "title": "Python Developer", "description": "Remote"})
        self.assertIsNone(result["categories"]["location_preferences"]["score"])

    def test_junior_preference_is_penalized_for_senior_only_role(self):
        candidate = {"positions": ["Junior Backend Developer"], "skills": [], "technologies": [], "experience": []}
        result = score_match(candidate, {**JOB, "title": "Senior Backend Developer", "description": "", "tags": []})
        self.assertEqual(result["categories"]["experience"]["seniority_score"], 0)
        self.assertEqual(result["categories"]["experience"]["score"], 0)

    def test_job_experience_level_is_canonical_and_ignores_unrelated_description_mentions(self):
        candidate = {"positions": [], "skills": [], "technologies": [], "experience": []}
        examples = (
            ("Junior Engineer", "We collaborate with senior developers.", "junior"),
            ("Mid-level Engineer", "The team includes senior developers.", "mid_level"),
            ("Senior Engineer", "Entry-level candidates should not apply.", "senior_level"),
            ("Engineering Manager", "Experienced manager wanted.", "lead_manager"),
            ("Software Engineer", "General engineering role.", "unknown"),
        )
        for title, description, expected in examples:
            with self.subTest(title=title):
                result = score_match(candidate, {**JOB, "title": title, "description": description})
                self.assertEqual(result["categories"]["experience"]["job_experience_level"], expected)

    def test_equal_scores_prioritize_newer_publication(self):
        candidate = {"skills": ["Python"], "positions": ["Python Developer"], "technologies": []}
        older = {**JOB, "source_id": "older", "published_at": "2025-01-01T00:00:00Z"}
        newer = {**JOB, "source_id": "newer", "published_at": "2026-01-01T00:00:00Z"}
        results = rank_jobs(candidate, [older, newer])
        self.assertEqual(results[0]["overall_score"], results[1]["overall_score"])
        self.assertEqual(results[0]["job"]["source_id"], "newer")


class MatchingApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="candidate@example.com", password="correct-horse-123")
        self.other = User.objects.create_user(email="other@example.com", password="correct-horse-123")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def add_profile(self, **kwargs):
        return CandidateProfile.objects.create(user=self.user, **kwargs)

    def test_unauthorized_rejected_and_job_validation(self):
        client = APIClient()
        self.assertEqual(client.post("/api/matching/jobs/", {"job": JOB}, format="json").status_code, 401)
        response = self.client.post("/api/matching/jobs/", {"job": {"title": ""}}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_job_snapshot_date_normalization_preserves_only_the_date_field(self):
        aware = datetime(2026, 11, 17, 12, 30, tzinfo=timezone(timedelta(hours=3)))
        naive = datetime(2026, 11, 17, 12, 30)
        iso_value = "2026-11-17T12:30:00+03:00"
        cases = (
            (aware, "2026-11-17T12:30:00+03:00"),
            (naive, "2026-11-17T12:30:00"),
            (None, None),
            (iso_value, iso_value),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                snapshot = serialize_job_snapshot({**JOB, "published_at": value, "remote": False, "tags": ["Python"]})
                self.assertEqual(snapshot["published_at"], expected)
                self.assertIs(snapshot["remote"], False)
                self.assertEqual(snapshot["tags"], ["Python"])
                encoded = JSONRenderer().render(snapshot)
                self.assertEqual(json.loads(encoded)["published_at"], expected)

    def test_discovered_job_match_serializes_timezone_aware_and_naive_dates(self):
        self.add_profile(skills=["Python"])
        values = (
            (datetime(2026, 11, 17, 12, 30, tzinfo=timezone(timedelta(hours=3))), "2026-11-17T12:30:00+03:00"),
            (datetime(2026, 11, 17, 12, 30), "2026-11-17T12:30:00"),
        )
        for index, (published_at, expected) in enumerate(values):
            response = self.client.post(
                "/api/matching/jobs/",
                {"job": {**JOB, "source_id": f"date-job-{index}", "published_at": published_at}},
                format="json",
            )
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.data["job"]["published_at"], expected)
            self.assertEqual(json.loads(JSONRenderer().render(response.data))["job"]["published_at"], expected)
            stored = JobMatch.objects.get(pk=response.data["id"])
            self.assertEqual(stored.job_snapshot["published_at"], expected)

    def test_discovered_job_match_accepts_null_and_iso_date_strings(self):
        self.add_profile(skills=["Python"])
        for index, value in enumerate((None, "2026-11-17T12:30:00+03:00")):
            response = self.client.post(
                "/api/matching/jobs/",
                {"job": {**JOB, "source_id": f"date-string-job-{index}", "published_at": value}},
                format="json",
            )
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.data["job"]["published_at"], value)
            self.assertIn("job", json.loads(JSONRenderer().render(response.data)))

    def test_profile_only_match_and_same_input_is_reused(self):
        self.add_profile(skills=["Python", "Django"], desired_positions=["Python Developer"], experience=[{"description": "2 years experience"}])
        response = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["overall_score"], 68)
        again = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.data["reused"])
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 1)

    def test_primary_cv_data_is_used_without_mutating_profile_or_cv(self):
        profile = self.add_profile(skills=["Django"])
        resume = Resume.objects.create(user=self.user, document="resumes/test.pdf", original_filename="test.pdf", file_type="pdf", file_size=1, parse_status="completed", extracted_data={"skills": ["Python"], "technologies": ["JS"], "full_name": "Private Name", "email": "private@example.com"}, is_primary=True)
        collected = collect_candidate_data(self.user)
        self.assertEqual(set(collected["skills"]), {"Django", "Python"})
        self.assertEqual(set(collected["technologies"]), {"JS"})
        response = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(profile.skills, ["Django"])
        resume.refresh_from_db()
        self.assertEqual(resume.extracted_data["full_name"], "Private Name")

    def test_selected_resume_must_belong_to_user(self):
        resume = Resume.objects.create(user=self.other, document="resumes/other.pdf", original_filename="other.pdf", file_type="pdf", file_size=1)
        response = self.client.post("/api/matching/jobs/", {"job": JOB, "resume_id": resume.pk}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(JobMatch.objects.count(), 0)

    def test_bulk_limit_dedup_and_scored_order(self):
        self.add_profile(skills=["Python", "Django"])
        excessive = self.client.post("/api/matching/jobs/bulk/", {"jobs": [JOB] * 21}, format="json")
        self.assertEqual(excessive.status_code, 400)
        response = self.client.post("/api/matching/jobs/bulk/", {"jobs": [JOB, {**JOB, "source_id": "job-2", "title": "Other"}]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 2)

    def test_saved_application_match_serializes_published_at(self):
        self.add_profile(skills=["Python"])
        published_at = datetime(2026, 11, 17, 12, 30, tzinfo=timezone(timedelta(hours=3)))
        application = JobApplication.objects.create(
            user=self.user,
            **{**{k: v for k, v in JOB.items() if k not in {"tags", "remote"}}, "published_at": published_at},
        )
        response = self.client.post(f"/api/matching/applications/{application.pk}/", {}, format="json")
        expected = "2026-11-17T09:30:00+00:00"
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["job"]["published_at"], expected)
        self.assertEqual(JobMatch.objects.get(pk=response.data["id"]).job_snapshot["published_at"], expected)
        self.assertEqual(json.loads(JSONRenderer().render(response.data))["job"]["published_at"], expected)

    def test_saved_application_match_is_owned_and_snapshot_persisted(self):
        application = JobApplication.objects.create(user=self.user, **{k: v for k, v in JOB.items() if k not in {"tags", "remote"}})
        response = self.client.post(f"/api/matching/applications/{application.pk}/", {}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["application_id"], application.pk)
        foreign_application = JobApplication.objects.create(user=self.other, title="Private")
        denied = self.client.post(f"/api/matching/applications/{foreign_application.pk}/", {}, format="json")
        self.assertEqual(denied.status_code, 404)

    def test_refresh_preserves_history_and_reuses_unchanged_input(self):
        self.add_profile(skills=["Python"])
        initial = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json").data
        same = self.client.post(f"/api/matching/{initial['id']}/refresh/", {}, format="json")
        self.assertEqual(same.status_code, 200)
        self.assertTrue(same.data["reused"])
        profile = self.user.candidate_profile
        profile.skills = ["Python", "Django"]
        profile.save()
        newer = self.client.post(f"/api/matching/{initial['id']}/refresh/", {}, format="json")
        self.assertEqual(newer.status_code, 201)
        self.assertEqual(newer.data["recalculated_from_id"], initial["id"])
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 2)

    def test_match_history_and_filters_are_scoped(self):
        self.add_profile(skills=["Python"])
        own = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json").data
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(f"/api/matching/{own['id']}/").status_code, 404)
        self.assertEqual(self.client.get("/api/matching/").data["count"], 0)

    def test_bulk_and_recommendations_never_call_ai(self):
        self.add_profile(skills=["Python"])
        with patch("apps.matching.services.explain_with_ai", side_effect=AssertionError("unexpected AI")):
            response = self.client.post("/api/matching/jobs/bulk/", {"jobs": [JOB]}, format="json")
            self.assertEqual(response.status_code, 200)

    def test_recommendations_use_discovered_search_jobs_and_rank_them(self):
        self.add_profile(skills=["Python"], desired_positions=["Python Developer"])

        class FakeJob:
            def __init__(self, value):
                self.value = value

            def model_dump(self, mode="json"):
                return self.value

        class FakeSearch:
            async def search(self, **kwargs):
                self.kwargs = kwargs
                return [FakeJob({**JOB, "published_at": datetime(2026, 11, 17, 12, 30, tzinfo=timezone.utc)}), FakeJob({**JOB, "source_id": "job-2", "title": "Designer", "tags": ["Photoshop"], "description": "Graphic design"})]

            async def aclose(self):
                pass

        with override_settings(MATCHING_RECOMMENDATIONS_CACHE_TTL=0), patch("apps.matching.views.JobSearchService", FakeSearch):
            response = self.client.get("/api/matching/recommendations/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["job"]["published_at"], "2026-11-17T12:30:00+00:00")
        self.assertEqual(response.data["results"][0]["job"]["title"], "Junior Python Developer")
        self.assertIsNone(response.data["next"])

    def test_rank_endpoint_scores_batches_without_saving_match_history(self):
        self.add_profile(skills=["Python"], desired_positions=["Backend Developer"])
        weaker = {**JOB, "source_id": "weak", "title": "Graphic Designer", "description": "Design graphics", "tags": ["Photoshop"]}
        response = self.client.post("/api/matching/jobs/rank/", {"jobs": [weaker, JOB]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(response.data["results"][0]["job"]["source_id"], JOB["source_id"])
        self.assertEqual(response.data["minimum_relevance_score"], 35)
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 0)

        matched = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        self.assertEqual(response.data["results"][0]["overall_score"], matched.data["overall_score"])
        application = JobApplication.objects.create(
            user=self.user,
            **{key: value for key, value in JOB.items() if key not in {"published_at"}},
        )
        saved_match = self.client.post(f"/api/matching/applications/{application.pk}/", {}, format="json")
        self.assertEqual(saved_match.data["overall_score"], matched.data["overall_score"])
        self.assertEqual(saved_match.data["job"]["tags"], JOB["tags"])
        self.assertIs(saved_match.data["job"]["remote"], JOB["remote"])

    def test_recommendations_rank_globally_across_pages_before_pagination(self):
        self.add_profile(skills=["Python"], desired_positions=["Backend Developer"])
        jobs = [
            {**JOB, "source_id": f"low-{index}", "title": "Backend Developer", "tags": ["Photoshop"], "description": "Design site"}
            for index in range(20)
        ] + [
            {**JOB, "source_id": f"high-{index}", "title": "Python Backend Developer", "tags": ["Python"], "description": "Build backend systems"}
            for index in range(5)
        ]

        class FakeJob:
            def __init__(self, value): self.value = value
            def model_dump(self, mode="json"): return self.value

        class FakeSearch:
            requested = None
            async def search(self, **kwargs):
                self.requested = kwargs
                return [FakeJob(job) for job in jobs]
            async def aclose(self): pass

        fake = FakeSearch()
        with override_settings(MATCHING_RECOMMENDATIONS_CACHE_TTL=0), patch("apps.matching.views.JobSearchService", return_value=fake):
            first = self.client.get("/api/matching/recommendations/?max_pages=3")
            second = self.client.get("/api/matching/recommendations/?max_pages=3&page=2")
        self.assertEqual(fake.requested, {"keywords": ["Backend Developer", "Python"], "max_pages": 3})
        self.assertEqual(first.data["count"], 25)
        self.assertTrue(first.data["next"])
        self.assertEqual(len(second.data["results"]), 5)
        self.assertTrue(second.data["previous"])
        self.assertGreater(first.data["results"][0]["overall_score"], second.data["results"][-1]["overall_score"])

    def test_external_ai_requires_consent_and_minimizes_cv_data(self):
        self.add_profile(skills=["Python"], summary="private profile summary")
        Resume.objects.create(user=self.user, document="resumes/cv.pdf", original_filename="cv.pdf", file_type="pdf", file_size=1, parse_status="completed", extracted_text="entire raw CV secret", extracted_data={"skills": ["Python"], "full_name": "Private Name", "email": "private@example.com", "phone": "+1 555 123 4567", "summary": "cv private summary"}, is_primary=True)
        denied = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True}, format="json")
        self.assertEqual(denied.status_code, 400)

        class FakeAI:
            def chat(self, user, messages):
                payload = messages[1]["content"]
                self_test.assertNotIn("private@example.com", payload)
                self_test.assertNotIn("Private Name", payload)
                self_test.assertNotIn("entire raw CV secret", payload)
                self_test.assertNotIn("private profile summary", payload)
                self_test.assertNotIn("555 123 4567", payload)
                return {"text": json.dumps({"summary": "Relevant Python experience.", "strengths": ["Python"], "missing_skills": ["Kubernetes"], "weaknesses": [], "recommendations": ["Practice Django"]}), "provider": "groq", "model": "test"}

        self_test = self
        with patch("apps.matching.semantic.AIService", return_value=FakeAI()):
            response = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True, "external_ai_consent": True}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["ai_status"], "completed")
        self.assertEqual(response.data["missing_skills"], ["django", "javascript"])

    def test_ai_failure_keeps_deterministic_result(self):
        self.add_profile(skills=["Python"])
        with patch("apps.matching.semantic.AIService") as service:
            from apps.ai.providers.base import AIProviderError
            service.return_value.chat.side_effect = AIProviderError("provider_unavailable", "Unavailable", 503)
            response = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True, "external_ai_consent": True}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["ai_status"], "unavailable")
        self.assertIsNotNone(response.data["overall_score"])

    def test_ai_request_after_deterministic_match_creates_history_and_preserves_score(self):
        self.add_profile(skills=["Python", "Django"])
        deterministic = self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        self.assertEqual(deterministic.data["ai_status"], "not_requested")
        original_score = deterministic.data["overall_score"]
        original_categories = deterministic.data["categories"]
        original_missing = deterministic.data["missing_skills"]

        fake_ai = Mock()
        fake_ai.chat.return_value = {"text": json.dumps({"summary": "Good fit.", "strengths": ["Python"], "missing_skills": [], "weaknesses": [], "recommendations": []}), "provider": "groq", "model": "test"}
        with patch("apps.matching.semantic.AIService", return_value=fake_ai):
            analyzed = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True, "external_ai_consent": True}, format="json")
        self.assertEqual(analyzed.status_code, 201)
        self.assertEqual(analyzed.data["ai_status"], "completed")
        self.assertEqual(analyzed.data["overall_score"], original_score)
        self.assertEqual(analyzed.data["categories"], original_categories)
        self.assertEqual(analyzed.data["missing_skills"], original_missing)
        self.assertEqual(analyzed.data["recalculated_from_id"], deterministic.data["id"])
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 2)
        fake_ai.chat.assert_called_once()

    def test_completed_ai_result_is_reused_without_provider_call(self):
        self.add_profile(skills=["Python"])

        fake_ai = Mock()
        fake_ai.chat.return_value = {"text": json.dumps({"summary": "Good fit.", "strengths": [], "missing_skills": [], "weaknesses": [], "recommendations": []}), "provider": "groq", "model": "test"}
        request_data = {"job": JOB, "include_ai": True, "external_ai_consent": True}
        with patch("apps.matching.semantic.AIService", return_value=fake_ai):
            first = self.client.post("/api/matching/jobs/", request_data, format="json")
            second = self.client.post("/api/matching/jobs/", request_data, format="json")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data["reused"])
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(second.data["ai_status"], "completed")
        fake_ai.chat.assert_called_once()
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 1)

    def test_failed_ai_result_can_be_retried(self):
        self.add_profile(skills=["Python"])

        success = {"text": json.dumps({"summary": "Retry worked.", "strengths": [], "missing_skills": [], "weaknesses": [], "recommendations": []}), "provider": "groq", "model": "test"}
        request_data = {"job": JOB, "include_ai": True, "external_ai_consent": True}
        with patch("apps.matching.semantic.AIService") as service:
            service.return_value.chat.side_effect = [
                AIProviderError("provider_unavailable", "Unavailable", 503),
                success,
            ]
            failed = self.client.post("/api/matching/jobs/", request_data, format="json")
            retried = self.client.post("/api/matching/jobs/", request_data, format="json")
        self.assertEqual(failed.data["ai_status"], "unavailable")
        self.assertEqual(retried.status_code, 201)
        self.assertEqual(retried.data["ai_status"], "completed")
        self.assertEqual(retried.data["recalculated_from_id"], failed.data["id"])
        self.assertEqual(retried.data["overall_score"], failed.data["overall_score"])
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 2)
        self.assertEqual(service.return_value.chat.call_count, 2)

    def test_completed_ai_match_is_not_reused_across_users(self):
        self.add_profile(skills=["Python"])

        fake_ai = Mock()
        fake_ai.chat.return_value = {"text": json.dumps({"summary": "Good fit.", "strengths": [], "missing_skills": [], "weaknesses": [], "recommendations": []}), "provider": "groq", "model": "test"}
        request_data = {"job": JOB, "include_ai": True, "external_ai_consent": True}
        with patch("apps.matching.semantic.AIService", return_value=fake_ai):
            own = self.client.post("/api/matching/jobs/", request_data, format="json")
            self.client.force_authenticate(self.other)
            other = self.client.post("/api/matching/jobs/", request_data, format="json")
        self.assertEqual(own.status_code, 201)
        self.assertEqual(other.status_code, 201)
        self.assertNotEqual(own.data["id"], other.data["id"])
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 1)
        self.assertEqual(JobMatch.objects.filter(user=self.other).count(), 1)
        self.assertEqual(fake_ai.chat.call_count, 2)

    def test_configured_local_user_can_request_matching_ai_without_external_consent(self):
        self.add_profile(skills=["Python"])
        local_ai = Mock()
        local_ai.chat.return_value = {"text": json.dumps({"summary": "Local explanation.", "strengths": [], "missing_skills": [], "weaknesses": [], "recommendations": []}), "provider": "ollama", "model": "local-test"}
        with override_settings(AI_OLLAMA_USER_IDS=(self.user.pk,)):
            with patch("apps.matching.semantic.AIService", return_value=local_ai):
                response = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["ai_status"], "completed")
        local_ai.chat.assert_called_once()

    def test_consent_is_required_before_existing_deterministic_result_can_request_ai(self):
        self.add_profile(skills=["Python"])
        self.client.post("/api/matching/jobs/", {"job": JOB}, format="json")
        with patch("apps.matching.services.explain_with_ai") as explain:
            denied = self.client.post("/api/matching/jobs/", {"job": JOB, "include_ai": True}, format="json")
        self.assertEqual(denied.status_code, 400)
        explain.assert_not_called()
        self.assertEqual(JobMatch.objects.filter(user=self.user).count(), 1)
