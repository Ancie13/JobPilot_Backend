from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.profiles.models import CandidateProfile


class CandidateProfileApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("profile@example.com", "SafePassword!902")
        self.other_user = User.objects.create_user("other@example.com", "SafePassword!902")
        self.client = APIClient()
        self.url = "/api/profile/me/"

    def authenticate_as(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def test_profile_requires_jwt(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_get_creates_and_returns_only_authenticated_users_profile(self):
        self.authenticate_as(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["location"], "")
        self.assertTrue(CandidateProfile.objects.filter(user=self.user).exists())
        self.assertFalse(CandidateProfile.objects.filter(user=self.other_user).exists())

    def test_patch_saves_validated_profile_data(self):
        self.authenticate_as(self.user)
        response = self.client.patch(
            self.url,
            {
                "location": "Kyiv, Ukraine",
                "desired_positions": ["Backend Engineer"],
                "skills": ["Python", "Django"],
                "work_preferences": ["remote", "hybrid"],
                "employment_preferences": ["full-time", "contract"],
                "experience": [{"title": "Developer", "company": "Example", "current": True}],
                "education": [{"institution": "Example University", "degree": "BSc"}],
                "languages": [{"language": "English", "proficiency": "C1"}],
                "salary_min": "50000.00",
                "salary_max": "80000.00",
                "salary_currency": "usd",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["salary_currency"], "USD")
        profile = CandidateProfile.objects.get(user=self.user)
        self.assertEqual(profile.skills, ["Python", "Django"])
        self.assertEqual(profile.experience[0]["title"], "Developer")
        self.assertEqual(profile.employment_preferences, ["full-time", "contract"])

    def test_invalid_nested_data_salary_and_work_preferences_are_rejected(self):
        self.authenticate_as(self.user)
        invalid_payloads = [
            {"experience": [{"company": "Missing title"}]},
            {"languages": [{"proficiency": "C1"}]},
            {"salary_min": "90000", "salary_max": "80000"},
            {"work_preferences": ["anywhere"]},
            {"employment_preferences": ["anything"]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.client.patch(self.url, payload, format="json").status_code, 400
                )

    def test_each_token_can_only_access_its_own_profile(self):
        self.authenticate_as(self.user)
        self.client.patch(self.url, {"location": "Private location"}, format="json")
        self.authenticate_as(self.other_user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["location"], "")
        self.assertEqual(CandidateProfile.objects.get(user=self.user).location, "Private location")
