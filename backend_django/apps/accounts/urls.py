from django.urls import path

from apps.accounts.views import (
    CsrfView,
    CurrentUserView,
    GoogleOAuthCallbackView,
    GoogleOAuthStartView,
    LoginView,
    LogoutView,
    RefreshView,
    RegistrationView,
)


urlpatterns = [
    path("csrf/", CsrfView.as_view(), name="auth-csrf"),
    path("register/", RegistrationView.as_view(), name="auth-register"),
    path("login/", LoginView.as_view(), name="auth-login"),
    path("refresh/", RefreshView.as_view(), name="auth-refresh"),
    path("logout/", LogoutView.as_view(), name="auth-logout"),
    path("me/", CurrentUserView.as_view(), name="auth-me"),
    path("google/start/", GoogleOAuthStartView.as_view(), name="auth-google-start"),
    path("google/callback/", GoogleOAuthCallbackView.as_view(), name="auth-google-callback"),
]

