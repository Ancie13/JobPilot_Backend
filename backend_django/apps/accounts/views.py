from datetime import timedelta

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.serializers import (
    LoginSerializer,
    PublicUserSerializer,
    RegistrationSerializer,
)
from apps.accounts.google_oauth import (
    GoogleOAuthError,
    OAuthAccountConflict,
    consume_authorization_state,
    create_authorization_request,
    exchange_code_for_id_token,
    frontend_redirect_url,
    get_or_create_google_user,
    oauth_is_configured,
    verify_google_id_token,
)


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        # ``ensure_csrf_cookie`` guarantees the ``csrftoken`` cookie is set.
        # Same-site deployments let the browser read that cookie directly. For
        # cross-site deployments, JavaScript cannot read a cookie scoped to the
        # API host, so return the masked token in the body as well. Django
        # accepts this masked token alongside the ``X-CSRFToken`` header.
        return Response({"detail": "CSRF cookie set.", "csrfToken": get_token(request)})


@method_decorator(csrf_protect, name="dispatch")
class RegistrationView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(PublicUserSerializer(user).data, status=status.HTTP_201_CREATED)


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        validated_data = serializer.validated_data
        user = validated_data["user"]
        transport = validated_data["refresh_token_transport"]
        refresh = RefreshToken.for_user(user)
        response_data = {
            "access": str(refresh.access_token),
            "user": PublicUserSerializer(user).data,
        }
        if transport == "body":
            response_data["refresh"] = str(refresh)
        response = Response(response_data)
        if transport == "cookie":
            set_refresh_cookie(response, str(refresh))
        return response


def set_refresh_cookie(response: Response, token: str) -> None:
    lifetime: timedelta = settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"]
    response.set_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        value=token,
        max_age=int(lifetime.total_seconds()),
        path=settings.JWT_REFRESH_COOKIE_PATH,
        domain=settings.JWT_REFRESH_COOKIE_DOMAIN,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=settings.JWT_REFRESH_COOKIE_HTTPONLY,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.set_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        value="",
        max_age=0,
        path=settings.JWT_REFRESH_COOKIE_PATH,
        domain=settings.JWT_REFRESH_COOKIE_DOMAIN,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=settings.JWT_REFRESH_COOKIE_HTTPONLY,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
    )


@method_decorator(csrf_protect, name="dispatch")
class RefreshView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        cookie_refresh = request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME)
        body_refresh = request.data.get("refresh")
        refresh = cookie_refresh or body_refresh
        if not refresh:
            response = Response({"detail": "Refresh cookie is missing."}, status=401)
            clear_refresh_cookie(response)
            return response

        serializer = TokenRefreshSerializer(data={"refresh": refresh})
        try:
            serializer.is_valid(raise_exception=True)
        except (InvalidToken, TokenError):
            response = Response({"detail": "Refresh token is invalid or expired."}, status=401)
            clear_refresh_cookie(response)
            return response

        tokens = serializer.validated_data
        response = Response({"access": tokens["access"]})
        if "refresh" in tokens:
            if cookie_refresh:
                set_refresh_cookie(response, tokens["refresh"])
            else:
                response.data["refresh"] = tokens["refresh"]
        return response


@method_decorator(csrf_protect, name="dispatch")
class LogoutView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        cookie_refresh = request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME)
        refresh = cookie_refresh or request.data.get("refresh")
        if refresh:
            try:
                RefreshToken(refresh).blacklist()
            except (InvalidToken, TokenError):
                pass
        response = Response(status=status.HTTP_204_NO_CONTENT)
        if cookie_refresh:
            clear_refresh_cookie(response)
        return response


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(PublicUserSerializer(request.user).data)


class GoogleOAuthStartView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        if not oauth_is_configured():
            return Response({"error": {"code": "google_oauth_unavailable", "detail": "Google sign-in is not configured."}}, status=503)
        try:
            authorization_url, state = create_authorization_request()
        except GoogleOAuthError:
            return Response({"error": {"code": "google_oauth_unavailable", "detail": "Google sign-in is not available."}}, status=503)
        response = HttpResponseRedirect(authorization_url)
        response.set_cookie(
            key=settings.GOOGLE_OAUTH_STATE_COOKIE_NAME,
            value=state,
            max_age=600,
            path=settings.GOOGLE_OAUTH_STATE_COOKIE_PATH,
            secure=settings.GOOGLE_OAUTH_STATE_COOKIE_SECURE,
            httponly=True,
            samesite=settings.GOOGLE_OAUTH_STATE_COOKIE_SAMESITE,
        )
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


class GoogleOAuthCallbackView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        if len(request.GET.getlist("state")) != 1:
            return _oauth_error_response("invalid_state")
        if not _google_callback_matches_request(request):
            return _oauth_error_response("invalid_state")
        state = request.GET.get("state", "")
        state_cookie = request.COOKIES.get(settings.GOOGLE_OAUTH_STATE_COOKIE_NAME, "")
        state_record = consume_authorization_state(state, state_cookie)
        if state_record is None:
            return _oauth_error_response("invalid_state")

        provider_errors = request.GET.getlist("error")
        if len(provider_errors) > 1 or provider_errors and request.GET.get("code"):
            return _oauth_error_response("invalid_response")
        provider_error = provider_errors[0] if provider_errors else None
        if provider_error:
            if request.GET.getlist("code"):
                return _oauth_error_response("invalid_response")
            return _oauth_error_response("cancelled" if provider_error == "access_denied" else "google_auth_failed")
        codes = request.GET.getlist("code")
        if len(codes) != 1:
            return _oauth_error_response("invalid_response")
        code = codes[0]
        if not code:
            return _oauth_error_response("invalid_response")

        try:
            raw_id_token = exchange_code_for_id_token(code, state_record.code_verifier)
            claims = verify_google_id_token(raw_id_token, state_record.nonce)
            user = get_or_create_google_user(claims["subject"], claims["email"])
        except OAuthAccountConflict:
            return _oauth_error_response("account_conflict")
        except GoogleOAuthError:
            return _oauth_error_response("google_auth_failed")
        except Exception:
            # Avoid returning provider or database details through the browser redirect.
            return _oauth_error_response("google_auth_failed")

        refresh = RefreshToken.for_user(user)
        # The existing frontend contract obtains its short-lived access token from /refresh/.
        # Derive it here to use the same SimpleJWT token configuration as password login.
        str(refresh.access_token)
        destination = frontend_redirect_url()
        if not destination:
            return _oauth_error_response("google_auth_unavailable")
        response = HttpResponseRedirect(destination)
        set_refresh_cookie(response, str(refresh))
        _clear_google_state_cookie(response)
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


def _oauth_error_response(code):
    destination = frontend_redirect_url(error=code)
    if destination is None:
        response = HttpResponse(
            '{"error":{"code":"google_auth_failed","detail":"Google sign-in could not be completed."}}',
            content_type="application/json",
            status=503,
        )
    else:
        response = HttpResponseRedirect(destination)
    _clear_google_state_cookie(response)
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _clear_google_state_cookie(response):
    response.delete_cookie(
        settings.GOOGLE_OAUTH_STATE_COOKIE_NAME,
        path=settings.GOOGLE_OAUTH_STATE_COOKIE_PATH,
        samesite=settings.GOOGLE_OAUTH_STATE_COOKIE_SAMESITE,
    )


def _google_callback_matches_request(request):
    from urllib.parse import urlsplit

    configured = urlsplit(settings.GOOGLE_REDIRECT_URI)
    try:
        request_host = request.get_host().casefold()
    except Exception:
        return False
    return bool(
        configured.netloc
        and configured.netloc.casefold() == request_host
        and configured.path.rstrip("/") == request.path.rstrip("/")
    )

