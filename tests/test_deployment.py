from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import LoginAudit
from apps.core.storage import PrivateBlobStorage


class DeploymentSecurityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("ADMIN", "strong-pass-123")

    def test_login_rejects_external_redirect(self):
        response = self.client.post(reverse("portal:login") + "?next=https://evil.example/",
                                    {"employee_id": "ADMIN", "password": "strong-pass-123"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("evil.example", response.url)

    @override_settings(AUTHENTICATION_BACKENDS=["apps.accounts.backends.RateLimitedBackend"])
    def test_rate_limit_is_shared_and_expires(self):
        for _ in range(10):
            LoginAudit.objects.create(employee_id="ADMIN", successful=False)
        self.assertFalse(self.client.login(username="ADMIN", password="strong-pass-123"))
        LoginAudit.objects.update(created_at=timezone.now() - timedelta(minutes=16))
        self.assertTrue(self.client.login(username="ADMIN", password="strong-pass-123"))

    def test_private_download_rejects_forged_token(self):
        self.assertEqual(self.client.get(reverse("private_upload"), {"token": "forged"}).status_code, 404)

    def test_private_download_rejects_expired_capability(self):
        with patch("django.core.signing.time.time", return_value=1):
            token = signing.dumps("documents/test.pdf", salt="private-upload")
        self.assertEqual(self.client.get(reverse("private_upload"), {"token": token}).status_code, 404)

    def test_private_download_uses_signed_name_and_prevents_caching(self):
        url = PrivateBlobStorage().url("documents/test.pdf")
        token = parse_qs(urlparse(url).query)["token"][0]
        self.assertEqual(signing.loads(token, salt="private-upload"), "documents/test.pdf")
        with patch("django.core.files.storage.default_storage.open", return_value=ContentFile(b"file")) as opened:
            response = self.client.get(url)
        opened.assert_called_once_with("documents/test.pdf", "rb")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
