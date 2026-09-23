"""
The Production Counter is a locked kiosk screen: leaving it needs a six-digit
supervisor code, which is checked on the server.
"""
import json

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.production.models import ProductionOrder

PW = "Belrise@2026"


class UnlockEndpointTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="OP-BND-001", password=PW)

    def _post(self, code):
        return self.client.post(reverse("portal:op_unlock"), {"code": code})

    def test_the_configured_code_unlocks(self):
        r = self._post("123456")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(json.loads(r.content)["ok"])

    def test_a_wrong_code_is_refused(self):
        r = self._post("000000")
        self.assertEqual(r.status_code, 403)
        self.assertFalse(json.loads(r.content)["ok"])

    def test_a_blank_code_is_refused(self):
        self.assertEqual(self._post("").status_code, 403)

    def test_get_is_not_allowed(self):
        r = self.client.get(reverse("portal:op_unlock"))
        self.assertEqual(r.status_code, 405)

    @override_settings(OPERATOR_EXIT_CODE="987654")
    def test_the_code_comes_from_settings(self):
        self.assertEqual(self._post("987654").status_code, 200)
        self.assertEqual(self._post("123456").status_code, 403)

    def test_both_outcomes_are_audited(self):
        before = AuditLog.objects.filter(module="Operator").count()
        self._post("123456")
        self._post("000000")
        rows = AuditLog.objects.filter(module="Operator").order_by("-id")[:2]
        self.assertEqual(AuditLog.objects.filter(module="Operator").count(), before + 2)
        self.assertEqual(
            sorted(r.new_value["granted"] for r in rows), [False, True]
        )

    def test_an_anonymous_visitor_cannot_unlock(self):
        self.client.logout()
        r = self._post("123456")
        self.assertIn(r.status_code, (302, 403))


class CounterScreenLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="OP-BND-001", password=PW)
        order = ProductionOrder.objects.filter(
            processes__process__code="BENDING", product__components__isnull=False
        ).distinct().first()
        assert order is not None, "seed_demo should leave a bending order"
        self.order = order
        self.component = order.product.components.first()

    def _counter(self):
        return self.client.get(reverse("portal:op_counter", args=[
            self.order.production_id, self.component.part_number, "bending"]))

    def test_the_counter_screen_carries_the_lock(self):
        r = self._counter()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "data-lock-shade")
        self.assertContains(r, "Supervisor Code")
        self.assertContains(r, reverse("portal:op_unlock"))

    def test_the_code_is_never_written_into_the_page(self):
        """The check is server-side, so the code must not be in the source."""
        r = self._counter()
        self.assertNotContains(r, "123456")

    def test_other_operator_screens_are_not_locked(self):
        r = self.client.get(reverse("portal:op_processes", args=[self.order.production_id]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "data-lock-shade")
