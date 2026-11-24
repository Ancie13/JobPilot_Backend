import base64
from dataclasses import dataclass
import hashlib
import hmac
import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from apps.accounts.models import OAuthIdentity, OAuthState

AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
STATE_TTL_SECONDS = 600


class GoogleOAuthError(Exception):
    """Safe-to-handle OAuth failure; never contains provider credentials or tokens."""


class OAuthAccountConflict(GoogleOAuthError):
    pass


@dataclass(frozen=True)
class ConsumedOAuthState:
    nonce: str
    code_verifier: str


def oauth_is_configured():
    return all((
        settings.GOOGLE_CLIENT_ID,
        settings.GOOGLE_CLIENT_SECRET,
        _valid_backend_redirect_uri(),
        _frontend_callback_url() is not None,
    ))


def create_authorization_request():
    if not oauth_is_configured():
        raise GoogleOAuthError("Google sign-in is not configured.")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    OAuthState.objects.filter(expires_at__lte=timezone.now()).delete()
    OAuthState.objects.create(
        state_digest=_digest(state),
        nonce=nonce,
        code_verifier=verifier,
        expires_at=timezone.now() + timedelta(seconds=STATE_TTL_SECONDS),
    )
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZATION_ENDPOINT}?{urlencode(params)}", state


def consume_authorization_state(query_state, cookie_state):
    if not query_state or not cookie_state or not hmac.compare_digest(query_state, cookie_state):
        return None
    now = timezone.now()
    with transaction.atomic():
        record = OAuthState.objects.select_for_update().filter(
            state_digest=_digest(cookie_state), expires_at__gt=now, consumed_at__isnull=True
        ).first()
        if record is None:
            return None
        consumed = ConsumedOAuthState(nonce=record.nonce, code_verifier=record.code_verifier)
        record.delete()
        return consumed


def exchange_code_for_id_token(code, code_verifier):
    try:
        response = httpx.post(
            TOKEN_ENDPOINT,
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
            timeout=10.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GoogleOAuthError("Google sign-in could not be completed.") from exc
    token = payload.get("id_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise GoogleOAuthError("Google did not return a valid identity token.")
    return token


def verify_google_id_token(raw_token, expected_nonce):
    try:
        claims = _verify_google_signature(raw_token)
    except Exception as exc:
        raise GoogleOAuthError("Google identity token is invalid or expired.") from exc
    return validate_google_claims(claims, expected_nonce)


def _verify_google_signature(raw_token):
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2 import id_token as google_id_token

    return google_id_token.verify_oauth2_token(
        raw_token, GoogleRequest(timeout=5), settings.GOOGLE_CLIENT_ID
    )


def validate_google_claims(claims, expected_nonce):
    if not isinstance(claims, dict):
        raise GoogleOAuthError("Google identity token is invalid.")
    issuer = claims.get("iss")
    if issuer not in {"https://accounts.google.com", "accounts.google.com"}:
        raise GoogleOAuthError("Google identity token has an invalid issuer.")
    audience = claims.get("aud")
    if audience != settings.GOOGLE_CLIENT_ID:
        raise GoogleOAuthError("Google identity token has an invalid audience.")
    expiration = claims.get("exp")
    issued_at = claims.get("iat")
    if not isinstance(expiration, (int, float)) or expiration <= time.time():
        raise GoogleOAuthError("Google identity token is invalid or expired.")
    if not isinstance(issued_at, (int, float)) or issued_at > time.time() + 300:
        raise GoogleOAuthError("Google identity token has an invalid issue time.")
    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
        raise GoogleOAuthError("Google identity token nonce is invalid.")
    if claims.get("email_verified") not in (True, "true", "True"):
        raise GoogleOAuthError("Google email address is not verified.")
    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject or len(subject) > 255 or not isinstance(email, str):
        raise GoogleOAuthError("Google identity token is missing required account details.")
    email = email.strip().lower()
    try:
        from django.core.validators import validate_email

        validate_email(email)
    except ValidationError as exc:
        raise GoogleOAuthError("Google identity token contains an invalid email address.") from exc
    return {"subject": subject, "email": email}


@transaction.atomic
def get_or_create_google_user(subject, email):
    User = get_user_model()
    identity = OAuthIdentity.objects.select_for_update().filter(
        provider=OAuthIdentity.Provider.GOOGLE, subject=subject
    ).select_related("user").first()
    if identity:
        if not identity.user.is_active:
            raise OAuthAccountConflict("This account is inactive.")
        return identity.user

    try:
        user = User.objects.select_for_update().get(email__iexact=email)
    except User.DoesNotExist:
        try:
            with transaction.atomic():
                user = User.objects.create_user(email=email, password=None)
        except IntegrityError:
            user = User.objects.select_for_update().filter(email__iexact=email).first()
            if user is None:
                raise OAuthAccountConflict("This Google account could not be linked.")
    except User.MultipleObjectsReturned as exc:
        raise OAuthAccountConflict("The account email matches multiple existing accounts.") from exc

    if not user.is_active:
        raise OAuthAccountConflict("This account is inactive.")
    try:
        with transaction.atomic():
            OAuthIdentity.objects.create(
                user=user, provider=OAuthIdentity.Provider.GOOGLE, subject=subject
            )
    except IntegrityError as exc:
        identity = OAuthIdentity.objects.filter(
            provider=OAuthIdentity.Provider.GOOGLE, subject=subject
        ).select_related("user").first()
        if identity is None or identity.user_id != user.pk:
            raise OAuthAccountConflict("This Google identity is already linked to another account.") from exc
    return user


def frontend_redirect_url(error=None):
    base = _frontend_callback_url()
    if base is None:
        return None
    parts = urlsplit(base)
    query = urlencode({"google_auth": "error", "error": error}) if error else urlencode({"google_auth": "success"})
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def _frontend_callback_url():
    value = getattr(settings, "FRONTEND_URL", "").strip()
    if not value:
        return None
    parts = urlsplit(value)
    local_http = settings.DEBUG and parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
    if (parts.scheme != "https" and not local_http) or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment:
        return None
    path = parts.path.rstrip("/") + "/auth/callback"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _valid_backend_redirect_uri():
    value = getattr(settings, "GOOGLE_REDIRECT_URI", "").strip()
    if not value:
        return False
    parts = urlsplit(value)
    local_http = settings.DEBUG and parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
    return bool(
        parts.netloc
        and (parts.scheme == "https" or local_http)
        and not parts.username
        and not parts.password
        and not parts.query
        and not parts.fragment
    )


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
