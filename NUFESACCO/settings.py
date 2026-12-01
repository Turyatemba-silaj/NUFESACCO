"""Django settings for the NUFESACCO project."""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

DEPLOYED = (
    os.environ.get("VERCEL") == "1"
    or os.environ.get("DJANGO_DEPLOYED") == "1"
)

if DEPLOYED:
    SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
    DEBUG = False

        ALLOWED_HOSTS = [
        host.strip()
        for variable in (
            "DJANGO_ALLOWED_HOST",
            "VERCEL_PROJECT_PRODUCTION_URL",
            "VERCEL_URL",
            "VERCEL_BRANCH_URL",
        )
        if (host := os.environ.get(variable, "")).strip()
    ]

    if not ALLOWED_HOSTS:
        raise RuntimeError(
            "Set DJANGO_ALLOWED_HOST to the hostname shown in Vercel Domains."
        )

    CSRF_TRUSTED_ORIGINS = [f"https://{host}" for host in ALLOWED_HOSTS]

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
else:
    SECRET_KEY = "django-insecure-local-development-only"
    DEBUG = True
    ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "SaccoApp",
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

ROOT_URLCONF = "NUFESACCO.urls"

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

WSGI_APPLICATION = "NUFESACCO.wsgi.application"


database_url = os.environ.get("DATABASE_URL", "").strip()

if database_url:
    database = dj_database_url.parse(database_url, conn_max_age=0)
    if database["ENGINE"] != "django.db.backends.postgresql":
        raise RuntimeError("DATABASE_URL must be a PostgreSQL connection string.")
    DATABASES = {"default": database}
elif DEPLOYED:
    raise RuntimeError("Set DATABASE_URL to your hosted PostgreSQL connection string.")
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Kampala"
USE_I18N = True
USE_TZ = True


STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# Retains the existing console email configuration.
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}