"""Django settings. Django is an adapter host here: the domain core never imports it."""
import os
import json
import socket
from pathlib import Path

from config.env import load_env_file, required

BASE_DIR = Path(__file__).resolve().parent.parent

# On the host, .env sits at the repository root (beside docker-compose.yml) or in backend/.
_ENV_DEFAULT = BASE_DIR / ".env" if (BASE_DIR / ".env").is_file() else BASE_DIR.parent / ".env"
ENV_FILE = Path(os.environ.get("ENV_FILE", _ENV_DEFAULT))
load_env_file(ENV_FILE)

SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = ["*"]

INSTANCE_ID = os.environ.get("INSTANCE_ID") or socket.gethostname()

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "adapters.persistence",
    "entrypoints.api",
    "entrypoints.worker",
]

MIDDLEWARE = [
    "entrypoints.api.middleware.InstanceHeaderMiddleware",
    "entrypoints.api.middleware.ConfigurationGuardMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "entrypoints.api.middleware.DatasetGuardMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]

LOGIN_URL = "/operator/login"
LOGIN_REDIRECT_URL = "/operator"
LOGOUT_REDIRECT_URL = LOGIN_URL
# Keep real operator credentials distinct from the frontend's development personas.
SESSION_COOKIE_NAME = "cb_operator_session"
CSRF_COOKIE_NAME = "cb_operator_csrf"
CSRF_TRUSTED_ORIGINS = [s.strip() for s in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if s.strip()]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "55432"),
        "NAME": required("DB_NAME"),
        "USER": required("DB_USER"),
        "PASSWORD": required("DB_PASSWORD"),
        "CONN_MAX_AGE": 0,
        "OPTIONS": {"connect_timeout": 3},
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
}

# Files that choose adapters and hold the SLO and agent policy.
PORTS_CONFIG = Path(os.environ.get("PORTS_CONFIG", BASE_DIR / "config" / "ports.yaml"))

MECHANISMS_CONFIG = Path(os.environ.get("MECHANISMS_CONFIG", BASE_DIR / "config" / "mechanisms.yaml"))
SLO_CONFIG = Path(os.environ.get("SLO_CONFIG", BASE_DIR / "config" / "slo.yaml"))
SAFETY_CONFIG = Path(os.environ.get("SAFETY_CONFIG", BASE_DIR / "config" / "safety.yaml"))
_controlled_root = os.environ.get("CONTROLLED_RECOVERY_ROOT", "").strip()
CONTROLLED_RECOVERY_ROOT = Path(_controlled_root).resolve() if _controlled_root else None
CONTROLLED_VERIFICATION_MERCHANT = os.environ.get("CONTROLLED_VERIFICATION_MERCHANT", "").strip()
CONTROLLED_PROBE_RETRY_STORM = os.environ.get("CONTROLLED_PROBE_RETRY_STORM", "").lower() == "true"
MERCHANT_SLO_POLICIES = json.loads(os.environ.get("MERCHANT_SLO_POLICIES") or "{}")

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.contrib.auth.context_processors.auth"]},
    }
]

WORKER_HEARTBEAT_SECONDS = 2
WORKER_STALE_AFTER_SECONDS = 10

# Compose enables the extension. Native PostgreSQL hosts can use the same
# schema and scoped lexical retrieval with LESSON_VECTOR_ENABLED=0.
LESSON_VECTOR_ENABLED = os.environ.get("LESSON_VECTOR_ENABLED", "0") == "1"
LESSON_RETRIEVAL_MODE = os.environ.get("LESSON_RETRIEVAL_MODE", "off")
LESSON_ENCODER_DIR = Path(os.environ.get("LESSON_ENCODER_DIR", BASE_DIR / "var" / "lesson-encoder"))
LESSON_VECTOR_MIN_SIMILARITY = os.environ.get("LESSON_VECTOR_MIN_SIMILARITY", "")
LESSON_CALIBRATED_BANK_DIGEST = os.environ.get("LESSON_CALIBRATED_BANK_DIGEST", "")
LESSON_HELD_OUT_FAMILIES = tuple(filter(None, os.environ.get("LESSON_HELD_OUT_FAMILIES", "").split(",")))
LESSON_EVAL_CAPTURE = os.environ.get("LESSON_EVAL_CAPTURE", "0") == "1"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
