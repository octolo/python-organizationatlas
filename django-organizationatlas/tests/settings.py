"""Django settings for tests."""

import os
from importlib.util import find_spec
from pathlib import Path

# Build paths
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = "django-insecure-test-key-only-for-testing"

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS: list[str] = []

# Application definition
INSTALLED_APPS = [
    "django_boosted",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_providerkit",
    "django_geoaddress",
    "simple_history",
    "django_organizationatlas",
]

if find_spec("django_aiproviders") is not None:
    INSTALLED_APPS = ["django_aiproviders", *INSTALLED_APPS]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_boosted.middleware.CurrentUserMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "tests.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Database
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# Password validation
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

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = "static/"

# Local files are stored under the project root and served at /organizationatlas/.
MEDIA_URL = "/"
MEDIA_ROOT = BASE_DIR

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

ORGANIZATIONATLAS_FEATURES = [
    {"code": "meetings", "description": "Meetings"},
    {"code": "capitalisation", "description": "Capitalisation"},
    {"code": "documents", "description": "Documents"},
]

if find_spec("djrichtextfield") is not None:
    INSTALLED_APPS += [
        "djrichtextfield",
    ]
    ORGANIZATIONATLAS_RICHTEXT_WIDGET = "djrichtextfield.widgets.RichTextWidget"
    DJRICHTEXTFIELD_CONFIG = {
        "js": [f"//cdn.tiny.cloud/1/{os.getenv('TINYMCE_API_KEY')}/tinymce/5/tinymce.min.js"],
        "init_template": "djrichtextfield/init/tinymce.js",
        "settings": {
            "menubar": False,
            "plugins": "link image",
            "toolbar": "bold italic | link image | removeformat",
            "width": 700,
        },
    }
