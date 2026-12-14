import time
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from urllib.parse import parse_qs, urlsplit

from apps.accounts.google_oauth import GoogleOAuthError, validate_google_claims
from apps.accounts.models import OAuthIdentity, OAuthState, User


class AuthenticationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)

    def csrf_headers(self, client=None):
        client = client or self.client
        response = client.get("/api/auth/csrf/")
        self.assertEqual(response.status_code, 200)
        token = client.cookies["csrftoken"].value
        return {"HTTP_X_CSRFTOKEN": token}

    def register(self, email="candidate@example.com", password="SafePassword!902"):
        headers = self.csrf_headers()
        return self.client.post(
            "/api/auth/register/",
            {"email": email, "password": password},
            format="json",
            **headers,
        )

    def login(self, client, email, password, refresh_token_transport="cookie"):
        headers = self.csrf_headers(client)
        return client.post(
            "/api/auth/login/",
            {
                "email": email,
                "password": password,
                "refresh_token_transport": refresh_token_transport,
            },
            format="json",
            **headers,
        )

    def refresh(self, client=None, refresh_token=None):
        client = client or self.client
        csrf = self.csrf_headers(client)
        data = {"refresh": refresh_token} if refresh_token else {}
        return client.post("/api/auth/refresh/", data, format="json", **csrf)

    def test_registration_creates_user_with_hashed_password(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(email="candidate@example.com")
        self.assertTrue(check_password("SafePassword!902", user.password))
        self.assertNotIn("password", response.data)

    def test_registration_requires_csrf_token(self):
        response = self.client.post(
            "/api/auth/register/",
            {"email": "candidate@example.com", "password": "SafePassword!902"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_csrf_endpoint_returns_masked_token_for_cross_site_clients(self):
        response = self.client.get("/api/auth/csrf/")
        self.assertEqual(response.status_code, 200)
        token = response.data["csrfToken"]
        self.assertTrue(token)

        # A cross-site browser cannot read the API host's cookie from
        # JavaScript, so the masked token from the response body must validate
        # against the cookie set by the same request.
        registration = self.client.post(
            "/api/auth/register/",
            {"email": "crosssite@example.com", "password": "SafePassword!902"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(registration.status_code, 201)

    def test_login_returns_access_token_and_httponly_refresh_cookie(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        response = self.login(self.client, user.email, "SafePassword!902")
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        self.assertEqual(response.data["user"]["email"], user.email)
        self.assertNotIn("refresh", response.data)
        self.assertNotIn("sessionid", self.client.cookies)

        access = AccessToken(response.data["access"])
        refresh_cookie = response.cookies[settings.JWT_REFRESH_COOKIE_NAME]
        refresh = RefreshToken(refresh_cookie.value)
        self.assertEqual(int(access["user_id"]), user.id)
        self.assertEqual(int(access["exp"] - access["iat"]), 15 * 60)
        self.assertEqual(int(refresh["exp"] - refresh["iat"]), 7 * 24 * 60 * 60)
        self.assertTrue(refresh_cookie["httponly"])
        self.assertEqual(refresh_cookie["path"], "/api/auth/")

    def test_invalid_credentials_are_rejected(self):
        User.objects.create_user("candidate@example.com", "SafePassword!902")
        response = self.login(self.client, "candidate@example.com", "wrong password")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Invalid email or password.", str(response.data))

    def test_protected_endpoint_requires_bearer_token(self):
        response = self.client.get("/api/auth/me/")
        self.assertEqual(response.status_code, 401)

    def test_access_token_authorizes_protected_endpoint(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        response = self.login(self.client, user.email, "SafePassword!902")
        protected = self.client.get(
            "/api/auth/me/",
            HTTP_AUTHORIZATION=f"Bearer {response.data['access']}",
        )
        self.assertEqual(protected.status_code, 200)
        self.assertEqual(protected.data["id"], user.id)

    def test_expired_access_token_is_rejected(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        expired = AccessToken.for_user(user)
        expired["exp"] = int(time.time()) - 1
        response = self.client.get(
            "/api/auth/me/",
            HTTP_AUTHORIZATION=f"Bearer {expired}",
        )
        self.assertEqual(response.status_code, 401)

    def test_refresh_rotates_and_blacklists_previous_refresh_token(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        self.login(self.client, user.email, "SafePassword!902")
        old_refresh = self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME].value

        response = self.refresh()
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        new_refresh = self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME].value
        self.assertNotEqual(new_refresh, old_refresh)

        self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = old_refresh
        rejected = self.refresh()
        self.assertEqual(rejected.status_code, 401)

    def test_refresh_requires_csrf_token(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        self.login(self.client, user.email, "SafePassword!902")
        client = APIClient(enforce_csrf_checks=True)
        client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = self.client.cookies[
            settings.JWT_REFRESH_COOKIE_NAME
        ].value
        response = client.post("/api/auth/refresh/", {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_mobile_transport_returns_rotated_refresh_token_in_body(self):
        user = User.objects.create_user("mobile@example.com", "SafePassword!902")
        login_response = self.login(
            APIClient(), user.email, "SafePassword!902", refresh_token_transport="body"
        )
        self.assertEqual(login_response.status_code, 200)
        self.assertIn("refresh", login_response.data)
        self.assertNotIn(settings.JWT_REFRESH_COOKIE_NAME, login_response.cookies)

        mobile_client = APIClient(enforce_csrf_checks=True)
        refreshed = self.refresh(mobile_client, login_response.data["refresh"])
        self.assertEqual(refreshed.status_code, 200)
        self.assertIn("access", refreshed.data)
        self.assertIn("refresh", refreshed.data)
        self.assertNotIn(settings.JWT_REFRESH_COOKIE_NAME, refreshed.cookies)

        logged_out = mobile_client.post(
            "/api/auth/logout/",
            {"refresh": refreshed.data["refresh"]},
            format="json",
            **self.csrf_headers(mobile_client),
        )
        self.assertEqual(logged_out.status_code, 204)
        rejected = self.refresh(mobile_client, refreshed.data["refresh"])
        self.assertEqual(rejected.status_code, 401)

    def test_logout_blacklists_refresh_token_and_prevents_refresh(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        self.login(self.client, user.email, "SafePassword!902")
        refresh = self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME].value
        headers = self.csrf_headers()
        response = self.client.post("/api/auth/logout/", {}, format="json", **headers)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]["max-age"], 0)

        self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = refresh
        rejected = self.refresh()
        self.assertEqual(rejected.status_code, 401)

    def test_logout_requires_csrf_token(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        self.login(self.client, user.email, "SafePassword!902")
        client = APIClient(enforce_csrf_checks=True)
        client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = self.client.cookies[
            settings.JWT_REFRESH_COOKIE_NAME
        ].value
        response = client.post("/api/auth/logout/", {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_secure_cookie_setting_can_be_enabled_for_production(self):
        user = User.objects.create_user("candidate@example.com", "SafePassword!902")
        with override_settings(JWT_REFRESH_COOKIE_SECURE=True):
            response = self.login(self.client, user.email, "SafePassword!902")
        self.assertTrue(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]["secure"])

    def test_user_tokens_are_scoped_to_authenticated_user(self):
        first = User.objects.create_user("first@example.com", "SafePassword!902")
        second = User.objects.create_user("second@example.com", "SafePassword!902")
        first_response = self.login(APIClient(), first.email, "SafePassword!902")
        second_response = self.login(APIClient(), second.email, "SafePassword!902")

        first_me = self.client.get(
            "/api/auth/me/",
            HTTP_AUTHORIZATION=f"Bearer {first_response.data['access']}",
        )
        second_me = self.client.get(
            "/api/auth/me/",
            HTTP_AUTHORIZATION=f"Bearer {second_response.data['access']}",
        )
        self.assertEqual(first_me.data["id"], first.id)
        self.assertEqual(second_me.data["id"], second.id)
        self.assertNotIn("password", first_me.data)


@override_settings(
    GOOGLE_CLIENT_ID="test-client-id",
    GOOGLE_CLIENT_SECRET="test-client-secret",
    GOOGLE_REDIRECT_URI="https://testserver/api/auth/google/callback/",
    FRONTEND_URL="https://frontend.example.test",
)
class GoogleOAuthTests(TestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)

    def start(self):
        return self.client.get("/api/auth/google/start/")

    def callback(self, state, code="one-time-code", **query):
        params = {"state": state, **query}
        if code is not None:
            params["code"] = code
        return self.client.get("/api/auth/google/callback/", params)

    def claims(self, state, **overrides):
        row = OAuthState.objects.get(state_digest=__import__("hashlib").sha256(state.encode()).hexdigest())
        return {
            "subject": "google-sub-123",
            "email": "person@example.com",
            "nonce": row.nonce,
            **overrides,
        }

    def test_start_redirects_with_state_nonce_and_s256_pkce_and_secure_cookie_attributes(self):
        with override_settings(GOOGLE_OAUTH_STATE_COOKIE_SECURE=True):
            response = self.start()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response["Location"]).netloc, "accounts.google.com")
        params = parse_qs(urlsplit(response["Location"]).query)
        self.assertEqual(params["client_id"], ["test-client-id"])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(len(params["code_challenge"][0]), 43)
        self.assertEqual(params["state"], [self.client.cookies["jobpilot_google_oauth_state"].value])
        self.assertTrue(self.client.cookies["jobpilot_google_oauth_state"]["httponly"])
        self.assertTrue(response.cookies["jobpilot_google_oauth_state"]["secure"])
        self.assertEqual(OAuthState.objects.count(), 1)

    def test_start_is_disabled_without_credentials_and_rejects_unsafe_frontend_url(self):
        with override_settings(GOOGLE_CLIENT_SECRET=""):
            self.assertEqual(self.client.get("/api/auth/google/start/").status_code, 503)
        with override_settings(FRONTEND_URL="https://attacker.example/path?next=https://evil.example"):
            response = self.client.get("/api/auth/google/start/")
        self.assertEqual(response.status_code, 503)

    def test_state_is_one_use_and_bound_to_browser_cookie(self):
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        self.client.cookies.pop("jobpilot_google_oauth_state", None)
        rejected = self.callback(state)
        self.assertIn("error=invalid_state", rejected["Location"])
        self.assertTrue(OAuthState.objects.exists())

        self.client.cookies["jobpilot_google_oauth_state"] = state
        with override_settings(FRONTEND_URL="https://frontend.example.test"):
            with patch("apps.accounts.views.exchange_code_for_id_token", return_value="signed-id-token"), patch(
                "apps.accounts.views.verify_google_id_token", side_effect=GoogleOAuthError("bad token")
            ):
                first = self.callback(state)
                self.assertIn("error=google_auth_failed", first["Location"])
                self.client.cookies["jobpilot_google_oauth_state"] = state
                second = self.callback(state)
        self.assertIn("error=invalid_state", second["Location"])

    def test_success_creates_google_user_and_sets_existing_jwt_refresh_cookie(self):
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        verifier = OAuthState.objects.get().code_verifier
        claims = self.claims(state)
        with override_settings(JWT_REFRESH_COOKIE_SECURE=True):
            with patch("apps.accounts.views.exchange_code_for_id_token", return_value="id-token") as exchange, patch(
                "apps.accounts.views.verify_google_id_token", return_value=claims
            ) as verify:
                response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://frontend.example.test/auth/callback?google_auth=success")
        self.assertNotIn("access", response["Location"])
        cookie = response.cookies[settings.JWT_REFRESH_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        self.assertEqual(cookie["path"], "/api/auth/")
        self.assertNotIn("id-token", cookie.value)
        user = User.objects.get(email="person@example.com")
        self.assertFalse(user.has_usable_password())
        identity = OAuthIdentity.objects.get(provider="google", subject="google-sub-123")
        self.assertEqual(identity.user_id, user.id)
        exchange.assert_called_once_with("one-time-code", verifier)
        verify.assert_called_once_with("id-token", claims["nonce"])
        access = self.client.post("/api/auth/refresh/", {}, format="json", **self.csrf_headers())
        self.assertEqual(access.status_code, 200)
        self.assertEqual(int(AccessToken(access.data["access"])["user_id"]), user.id)
        self.assertNotIn("sessionid", self.client.cookies)

    def csrf_headers(self):
        csrf = self.client.get("/api/auth/csrf/")
        return {"HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value}

    def test_existing_google_identity_logs_into_linked_account(self):
        user = User.objects.create_user("person@example.com", "OriginalPassword!123")
        OAuthIdentity.objects.create(user=user, provider="google", subject="google-sub-123")
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        with patch("apps.accounts.views.exchange_code_for_id_token", return_value="token"), patch(
            "apps.accounts.views.verify_google_id_token", return_value=self.claims(state)
        ):
            response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.count(), 1)
        user.refresh_from_db()
        self.assertTrue(user.check_password("OriginalPassword!123"))
        self.assertEqual(OAuthIdentity.objects.count(), 1)

    def test_verified_google_email_links_existing_account_without_changing_password(self):
        user = User.objects.create_user("person@example.com", "OriginalPassword!123")
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        with patch("apps.accounts.views.exchange_code_for_id_token", return_value="token"), patch(
            "apps.accounts.views.verify_google_id_token", return_value=self.claims(state)
        ):
            response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(OAuthIdentity.objects.get().user_id, user.id)
        user.refresh_from_db()
        self.assertTrue(user.check_password("OriginalPassword!123"))

    def test_inactive_matching_account_is_rejected_without_creating_identity(self):
        user = User.objects.create_user("person@example.com", "OriginalPassword!123", is_active=False)
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        with patch("apps.accounts.views.exchange_code_for_id_token", return_value="token"), patch(
            "apps.accounts.views.verify_google_id_token", return_value=self.claims(state)
        ):
            response = self.callback(state)
        self.assertIn("error=account_conflict", response["Location"])
        self.assertEqual(OAuthIdentity.objects.count(), 0)
        user.refresh_from_db()
        self.assertTrue(user.check_password("OriginalPassword!123"))

    def test_google_denial_returns_safe_frontend_error_and_consumes_state(self):
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        response = self.callback(state, code=None, error="access_denied")
        self.assertIn("google_auth=error", response["Location"])
        self.assertIn("error=cancelled", response["Location"])
        self.assertFalse(OAuthState.objects.exists())

    def test_exchange_failure_is_safe_and_does_not_create_account(self):
        start = self.start()
        state = parse_qs(urlsplit(start["Location"]).query)["state"][0]
        with patch("apps.accounts.views.exchange_code_for_id_token", side_effect=GoogleOAuthError("private detail")):
            response = self.callback(state)
        self.assertIn("error=google_auth_failed", response["Location"])
        self.assertNotIn("private", response["Location"])
        self.assertEqual(User.objects.count(), 0)

    def test_google_id_claim_validation_rejects_bad_nonce_issuer_audience_email_and_expiry(self):
        now = int(__import__("time").time())
        valid = {"iss": "https://accounts.google.com", "aud": "test-client-id", "exp": now + 300, "iat": now, "nonce": "nonce", "email_verified": True, "sub": "sub-1", "email": "person@example.com"}
        self.assertEqual(validate_google_claims(valid, "nonce")["subject"], "sub-1")
        invalid_cases = (
            ({**valid, "aud": "other-client"}, "nonce"),
            ({**valid, "exp": now - 1}, "nonce"),
            ({**valid, "iss": "https://evil.example"}, "nonce"),
            ({**valid, "nonce": "other"}, "nonce"),
            ({**valid, "email_verified": False}, "nonce"),
            ({**valid, "email": "not-an-email"}, "nonce"),
        )
        for claims, nonce in invalid_cases:
            with self.subTest(claims=claims):
                with self.assertRaises(GoogleOAuthError):
                    validate_google_claims(claims, nonce)

    def test_google_signature_verification_failure_rejects_id_token(self):
        from apps.accounts.google_oauth import verify_google_id_token

        with patch("apps.accounts.google_oauth._verify_google_signature", side_effect=ValueError("bad signature")):
            with self.assertRaises(GoogleOAuthError):
                verify_google_id_token("invalid.jwt", "expected-nonce")
