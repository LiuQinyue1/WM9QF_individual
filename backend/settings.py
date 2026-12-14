"""Local-by-default Django settings; production requires explicit secrets."""

import os
import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .config import BASE_DIR, CONFIG, limit

PRODUCTION = os.environ.get("BASKET_ENV", "development") == "production"
STORAGE_DIR = Path(os.environ.get("BASKET_STORAGE_DIR", str(BASE_DIR / "storage"))).resolve()
BASKET_SECURE_LOCAL = (
    os.environ.get("BASKET_SECURE_LOCAL") == "1" or
    (STORAGE_DIR / "database" / ".secure-local").is_file()
) and not PRODUCTION
# HTTPS protects the connection. The local database format is independent.
BASKET_HTTPS_LOCAL = os.environ.get("BASKET_HTTPS_LOCAL") == "1" and not PRODUCTION
BASKET_DB_ENCRYPTED = PRODUCTION or BASKET_SECURE_LOCAL
SECURE_SITE = BASKET_HTTPS_LOCAL or BASKET_DB_ENCRYPTED
DEBUG = not SECURE_SITE
# A random generation is valid for a single application lifetime. A production
# supervisor can pass a NEW random value shared by workers of the same launch.
BASKET_SESSION_EPOCH = (
    (os.environ.get("BASKET_WORKER_GENERATION") if PRODUCTION else None)
    or secrets.token_hex(32)
)
BASKET_TRUST_PROXY = PRODUCTION and os.environ.get("BASKET_TRUST_PROXY") == "1"
if BASKET_TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
for directory in ("raw", "staging", "processed", "database", "exports", "logs"):
    (STORAGE_DIR / directory).mkdir(parents=True, exist_ok=True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if BASKET_SECURE_LOCAL:
    from .keyring_local import signing_key
    SECRET_KEY = signing_key()
if not SECRET_KEY:
    if PRODUCTION:
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY before production startup.")
    secret_file = STORAGE_DIR / ".development-secret"
    try:
        with secret_file.open("x", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(64))
    except FileExistsError:
        pass
    SECRET_KEY = secret_file.read_text(encoding="utf-8").strip()
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must contain at least 50 characters.")

ALLOWED_HOSTS = [
    s.strip()
    for s in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if s.strip()
]
if BASKET_HTTPS_LOCAL or BASKET_SECURE_LOCAL:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
if PRODUCTION and (
    not os.environ.get("DJANGO_ALLOWED_HOSTS") or not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS
):
    raise ImproperlyConfigured("Set explicit DJANGO_ALLOWED_HOSTS for production.")
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "database.apps.DatabaseConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "backend.middleware.UploadLimitMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "backend.session_guard.SessionGuard",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "backend.middleware.WebSafetyMiddleware",
]
if SECURE_SITE:
    MIDDLEWARE.insert(1, "backend.traffic.TrafficGuard")
if BASKET_TRUST_PROXY:
    MIDDLEWARE.insert(0, "backend.session_guard.TrustedGateway")
ROOT_URLCONF = "backend.urls"
WSGI_APPLICATION = "backend.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "frontend" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "backend.config.local_mode",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
DATABASES = {
    "default": {
        "ENGINE": (
            "backend.encrypted_sqlite" if BASKET_DB_ENCRYPTED else "django.db.backends.sqlite3"
        ),
        "NAME": STORAGE_DIR / "database" / "baskets.sqlite3",
        "OPTIONS": {"timeout": 20},
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/analytics/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "frontend" / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = SECURE_SITE
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# Isolate production cookies from the old HTTP demo and other localhost apps.
if SECURE_SITE:
    SESSION_COOKIE_NAME = "__Host-basketlab_session"
    CSRF_COOKIE_NAME = "__Host-basketlab_csrf"
SESSION_COOKIE_AGE = 3600
CSRF_COOKIE_SECURE = SECURE_SITE
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_SSL_REDIRECT = SECURE_SITE
# Local certificate trust is managed separately. Real domains
# start at one hour, without enrolling other subdomains or preload lists.
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "3600")) if PRODUCTION else 0
if PRODUCTION and SECURE_HSTS_SECONDS < 1:
    raise ImproperlyConfigured("Use a positive DJANGO_HSTS_SECONDS on the production domain.")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = limit("upload_bytes") + 65536
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
FILE_UPLOAD_HANDLERS = [
    "backend.uploads.BoundedUploadHandler",
    "django.core.files.uploadhandler.MemoryFileUploadHandler",
    "backend.uploads.ResilientTemporaryFileUploadHandler",
]
DATA_UPLOAD_MAX_NUMBER_FIELDS = 30
DATA_UPLOAD_MAX_NUMBER_FILES = 1
FILE_UPLOAD_TEMP_DIR = str(STORAGE_DIR / "staging")
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "basket-local-rate-limits",
        "OPTIONS": {"MAX_ENTRIES": 10000},
    },
}
RATE_LIMITS = CONFIG["rate_limits"]
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "{asctime} {levelname} {name} {message}", "style": "{"}},
    "handlers": {
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(STORAGE_DIR / "logs" / "application.log"),
            "maxBytes": 2_000_000,
            "backupCount": 3,
            "encoding": "utf-8",
            "formatter": "plain",
        },
    },
    "loggers": {"basket": {"handlers": ["file"], "level": "INFO", "propagate": False}},
}
