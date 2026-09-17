"""Test settings - fast, isolated, no external services."""
import os

os.environ.setdefault("USE_SQLITE", "True")

from .base import *  # noqa: E402,F401,F403

DEBUG = False
CELERY_TASK_ALWAYS_EAGER = True
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES["staticfiles"] = {  # noqa: F405
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
}
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

# Expected PermissionDenied / 404 responses are asserted by the suite - keep the
# test output readable.
LOGGING["loggers"]["django.request"] = {  # noqa: F405
    "handlers": ["console"], "level": "CRITICAL", "propagate": False,
}
LOGGING["loggers"]["budve.api"] = {  # noqa: F405
    "handlers": ["console"], "level": "CRITICAL", "propagate": False,
}
