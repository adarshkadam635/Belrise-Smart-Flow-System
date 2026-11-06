"""Production settings - hardened."""
from decouple import config
from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403

DEBUG = False
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.RateLimitedBackend"]
X_FRAME_OPTIONS = "DENY"

if len(SECRET_KEY) < 50 or SECRET_KEY.startswith(("insecure-", "change-me")):
    raise ImproperlyConfigured("Set a random DJANGO_SECRET_KEY of at least 50 characters.")
if DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
    raise ImproperlyConfigured("Production requires persistent PostgreSQL storage.")

OPERATOR_EXIT_CODE = config("OPERATOR_EXIT_CODE")
if len(OPERATOR_EXIT_CODE) != 6 or not OPERATOR_EXIT_CODE.isdigit() or OPERATOR_EXIT_CODE == "123456":
    raise ImproperlyConfigured("Set a non-default six-digit OPERATOR_EXIT_CODE.")

SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=True, cast=bool)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # HTMX reads the token
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Never leak stack traces
ADMINS = [("BUDVE Ops", config("DEFAULT_FROM_EMAIL", default="ops@belrise.com"))]

if config("VERCEL", default=False, cast=bool):
    if not config("BLOB_READ_WRITE_TOKEN", default=""):
        raise ImproperlyConfigured("Vercel requires private Blob storage for uploads.")
    STORAGES["default"] = {"BACKEND": "apps.core.storage.PrivateBlobStorage"}
    # Select WSGI explicitly: this portal does not need a persistent Channels worker.
    ASGI_APPLICATION = None
