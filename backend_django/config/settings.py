import os
import json
from pathlib import Path
from datetime import timedelta
from django.core.exceptions import ImproperlyConfigured


BASE_DIR = Path(__file__).resolve().parent.parent


def _load_project_env(env_file: Path) -> None:
    """Load simple KEY=VALUE entries from the project-root .env without overriding the process environment."""
    try:
        lines = env_file.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return

    for line in lines:
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        if entry.startswith("export "):
            entry = entry[7:].lstrip()
        name, separator, value = entry.partition("=")
        name = name.strip()
        if not separator or not name or name in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace(r"\n", "\n").replace(r"\r", "\r").replace(r"\\", "\\")
        else:
            for marker in (" #", "\t#"):
                if marker in value:
                    value = value.split(marker, 1)[0].rstrip()
        os.environ[name] = value


_load_project_env(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


SECRET_KEY = os.getenv(
    "DJANGO_SECRET_KEY", "dev-only-insecure-secret-change-before-deployment-32chars"
)
DEBUG = env_bool("DJANGO_DEBUG", True)
if not DEBUG and SECRET_KEY == "dev-only-insecure-secret-change-before-deployment-32chars":
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG=0.")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = max(0, int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "0")))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", False)

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "apps.accounts",
    "apps.jobs",
    "apps.profiles",
    "apps.resumes",
    "apps.applications",
    "apps.ai",
    "apps.matching",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DB_ENGINE = os.getenv("DB_ENGINE", "sqlite").strip().lower()
if DB_ENGINE in {"postgres", "postgresql"}:
    database_options = {}
    db_sslmode = os.getenv("DB_SSLMODE", "").strip()
    if db_sslmode:
        database_options["sslmode"] = db_sslmode
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME", "jobpilot"),
            "USER": os.getenv("DB_USER", "jobpilot"),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "5432"),
            "CONN_MAX_AGE": max(0, int(os.getenv("DB_CONN_MAX_AGE", "60"))),
            "OPTIONS": database_options,
        }
    }
elif DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.getenv("SQLITE_PATH", str(BASE_DIR / "db.sqlite3")),
        }
    }
else:
    raise ImproperlyConfigured("DB_ENGINE must be 'sqlite', 'postgres', or 'postgresql'.")

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = os.getenv("STATIC_ROOT", str(BASE_DIR / "staticfiles"))
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

RESUME_MAX_UPLOAD_BYTES = int(os.getenv("RESUME_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
RESUME_MAX_EXPANDED_DOCX_BYTES = int(
    os.getenv("RESUME_MAX_EXPANDED_DOCX_BYTES", str(40 * 1024 * 1024))
)
RESUME_MAX_PDF_PAGES = int(os.getenv("RESUME_MAX_PDF_PAGES", "200"))
RESUME_GENERATION_MAX_INPUT_CHARS = max(
    1000, int(os.getenv("RESUME_GENERATION_MAX_INPUT_CHARS", "50000"))
)
RESUME_STORAGE_BACKEND = os.getenv("RESUME_STORAGE_BACKEND", "local").strip().lower()
if RESUME_STORAGE_BACKEND == "local":
    default_file_storage = {
        "BACKEND": "apps.resumes.storage.PrivateFileSystemStorage",
        "OPTIONS": {
            "location": os.getenv("RESUME_LOCAL_ROOT") or str(BASE_DIR / "private_media"),
        },
    }
elif RESUME_STORAGE_BACKEND == "azure":
    azure_connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
    azure_container = os.getenv("AZURE_RESUME_CONTAINER", "")
    if not azure_connection_string or not azure_container:
        raise ImproperlyConfigured(
            "AZURE_STORAGE_CONNECTION_STRING and AZURE_RESUME_CONTAINER are required "
            "when RESUME_STORAGE_BACKEND=azure."
        )
    default_file_storage = {
        "BACKEND": "apps.resumes.storage.PrivateAzureStorage",
        "OPTIONS": {
            "connection_string": azure_connection_string,
            "azure_container": azure_container,
            "expiration_secs": None,
            "overwrite_files": False,
        },
    }
else:
    raise ImproperlyConfigured("RESUME_STORAGE_BACKEND must be either 'local' or 'azure'.")

STORAGES = {
    "default": default_file_storage,
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "90"))
try:
    AI_OLLAMA_USER_IDS = tuple(int(value) for value in env_list("AI_OLLAMA_USER_IDS"))
except ValueError as exc:
    raise ImproperlyConfigured("AI_OLLAMA_USER_IDS must be a comma-separated list of user IDs.") from exc
AI_DEFAULT_PROVIDER = os.getenv("AI_DEFAULT_PROVIDER", "groq").strip().lower()
if AI_DEFAULT_PROVIDER not in {"groq", "ollama"}:
    raise ImproperlyConfigured("AI_DEFAULT_PROVIDER must be either 'groq' or 'ollama'.")
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_TIMEOUT = float(os.getenv("GROQ_TIMEOUT", "60"))
MATCHING_WEIGHTS = json.loads(os.getenv(
    "MATCHING_WEIGHTS",
    '{"skills":35,"position":25,"experience":15,"location_preferences":15,"technologies":5,"salary":5}',
))
MATCHING_MIN_RELEVANCE_SCORE = max(0, min(100, int(os.getenv("MATCHING_MIN_RELEVANCE_SCORE", "35"))))
MATCHING_RECOMMENDATIONS_CACHE_TTL = max(0, int(os.getenv("MATCHING_RECOMMENDATIONS_CACHE_TTL", "300")))
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
FRONTEND_URL = os.getenv("FRONTEND_URL", "").strip()
GOOGLE_OAUTH_STATE_COOKIE_NAME = "jobpilot_google_oauth_state"
GOOGLE_OAUTH_STATE_COOKIE_PATH = "/api/auth/google/"
GOOGLE_OAUTH_STATE_COOKIE_SAMESITE = os.getenv("GOOGLE_OAUTH_STATE_COOKIE_SAMESITE", "Lax")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "SIGNING_KEY": os.getenv("JWT_SIGNING_KEY", SECRET_KEY),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

JWT_REFRESH_COOKIE_NAME = os.getenv("JWT_REFRESH_COOKIE_NAME", "jobpilot_refresh")
JWT_REFRESH_COOKIE_PATH = os.getenv("JWT_REFRESH_COOKIE_PATH", "/api/auth/")
JWT_REFRESH_COOKIE_DOMAIN = os.getenv("JWT_REFRESH_COOKIE_DOMAIN") or None
JWT_REFRESH_COOKIE_SAMESITE = os.getenv("JWT_REFRESH_COOKIE_SAMESITE", "Lax")
JWT_REFRESH_COOKIE_SECURE = env_bool("JWT_REFRESH_COOKIE_SECURE", not DEBUG)
JWT_REFRESH_COOKIE_HTTPONLY = True
GOOGLE_OAUTH_STATE_COOKIE_SECURE = JWT_REFRESH_COOKIE_SECURE

CORS_ALLOWED_ORIGINS = env_list(
    "CORS_ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8443,http://127.0.0.1:8443" if DEBUG else "",
)
CORS_ALLOW_CREDENTIALS = True
CORS_EXPOSE_HEADERS = ["X-Job-Search-Warnings"]
CSRF_TRUSTED_ORIGINS = env_list(
    "CSRF_TRUSTED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8443,http://127.0.0.1:8443" if DEBUG else "",
)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", not DEBUG)
SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_DOMAIN = os.getenv("CSRF_COOKIE_DOMAIN") or None

JOB_SEARCH_TIMEOUT = float(os.getenv("JOB_SEARCH_TIMEOUT", "12"))
JOB_SEARCH_MAX_PAGES = min(20, max(1, int(os.getenv("JOB_SEARCH_MAX_PAGES", "5"))))
JOB_SEARCH_DEFAULT_MAX_PAGES = min(
    JOB_SEARCH_MAX_PAGES, max(1, int(os.getenv("JOB_SEARCH_DEFAULT_MAX_PAGES", "3")))
)
JOB_SEARCH_RESULT_LIMIT = max(1, int(os.getenv("JOB_SEARCH_RESULT_LIMIT", "500")))
JOB_SEARCH_CACHE_TTL = max(0, int(os.getenv("JOB_SEARCH_CACHE_TTL", "300")))
JOBICY_PAGE_SIZE = min(200, max(1, int(os.getenv("JOBICY_PAGE_SIZE", "100"))))
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "").strip()
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "").strip()
ADZUNA_COUNTRIES = env_list("ADZUNA_COUNTRIES", "gb")
ADZUNA_PAGE_SIZE = min(50, max(1, int(os.getenv("ADZUNA_PAGE_SIZE", "50"))))

