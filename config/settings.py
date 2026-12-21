"""Django settings for the Fuel Route Optimizer API."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me-in-production"
)
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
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
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# File-based cache: survives restarts and is shared between worker processes,
# so a repeated route never hits the routing API twice.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": BASE_DIR / ".cache",
        "TIMEOUT": 60 * 60 * 24,
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
}

# ---------------------------------------------------------------------------
# Fuel route settings
# ---------------------------------------------------------------------------
FUEL_ROUTE = {
    # Free, keyless routing API (OSRM public demo server). Swap for a
    # self-hosted OSRM instance in production by changing this URL.
    "OSRM_BASE_URL": os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org"),
    "OSRM_TIMEOUT_SECONDS": 25,
    # Free geocoder, used ONLY when a place name is not in the bundled
    # US-cities table (most "City, ST" inputs never need it).
    "NOMINATIM_URL": os.environ.get(
        "NOMINATIM_URL", "https://nominatim.openstreetmap.org/search"
    ),
    "NOMINATIM_ENABLED": os.environ.get("NOMINATIM_ENABLED", "1") == "1",
    "HTTP_USER_AGENT": "fuel-route-optimizer/1.0 (assessment project)",
    # Vehicle assumptions from the brief
    "VEHICLE_RANGE_MILES": 500.0,
    "VEHICLE_MPG": 10.0,
    # A station counts as "on the route" if it is within this many miles of it.
    "DEFAULT_MAX_DETOUR_MILES": 10.0,
    # Each extra stop must save at least this much fuel money to be planned.
    # Stops tiny "top-up" purchases that save cents. 0 = pure cheapest plan.
    "DEFAULT_STOP_PENALTY_USD": 10.0,
    # Max points of route geometry returned in the JSON / drawn on the map.
    "MAX_GEOMETRY_POINTS": 1500,
    "DATA_DIR": BASE_DIR / "routing" / "data",
}
