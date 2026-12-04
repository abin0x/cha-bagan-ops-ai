"""Django settings. Django is an adapter host here: the domain core never imports it."""
import os
import socket
from pathlib import Path

from config.env import load_env_file, required

BASE_DIR = Path(__file__).resolve().parent.parent

# On the host, .env sits at the repository root (beside docker-compose.yml) or in backend/.
_ENV_DEFAULT = BASE_DIR / ".env" if (BASE_DIR / ".env").is_file() else BASE_DIR.parent / ".env"
load_env_file(Path(os.environ.get("ENV_FILE", _ENV_DEFAULT)))

SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = ["*"]

INSTANCE_ID = os.environ.get("INSTANCE_ID") or socket.gethostname()

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "rest_framework",
    "adapters.persistence",
    "entrypoints.api",
    "entrypoints.worker",
]

MIDDLEWARE = [
    "entrypoints.api.middleware.InstanceHeaderMiddleware",
    "entrypoints.api.middleware.ConfigurationGuardMiddleware",
    "django.middleware.common.CommonMiddleware",
]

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

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]

WORKER_HEARTBEAT_SECONDS = 2
WORKER_STALE_AFTER_SECONDS = 10

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
