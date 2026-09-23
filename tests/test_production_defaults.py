"""
Creating a production order fills itself in from master data.

Picking a product carries over its customer, standard target quantity, UOM and
routing, so nothing entered once has to be typed again.
"""
import json

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.master_data.models import Customer, Product
from apps.production.models import ProductionOrder

PW = "Belrise@2026"


class ProductDefaultsPayloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _defaults(self):
        r = self.client.get(reverse("portal:prod_create"))
        self.assertEqual(r.status_code, 200)
        return r.context["product_defaults"]

    def _rendered_defaults(self, response):
        """Parse the payload the browser actually receives."""
        import html as html_mod
        import re

        match = re.search(
            r'id="productDefaults"[^>]*>(.*?)</script>', response.content.decode(), re.S
        )
        self.assertIsNotNone(match, "the defaults payload should be on the page")
        return json.loads(html_mod.unescape(match.group(1)))

    def test_every_active_product_is_covered(self):
        defaults = self._defaults()
        active = Product.objects.active()
        self.assertEqual(set(defaults), {str(p.pk) for p in active})

    def test_a_products_customer_and_target_are_carried_over(self):
        product = Product.objects.active().filter(
            customer__isnull=False, standard_target_qty__gt=0
        ).first()
        self.assertIsNotNone(product, "seed_demo should leave such a product")

        entry = self._defaults()[str(product.pk)]
        self.assertEqual(entry["customer"], str(product.customer_id))
        self.assertEqual(entry["customer_name"], product.customer.name)
        self.assertEqual(entry["target"], product.standard_target_qty)
        self.assertEqual(entry["uom"], product.get_uom_display())

    def test_the_routing_is_described_step_by_step(self):
        product = Product.objects.active().filter(routings__is_active=True).first()
        entry = self._defaults()[str(product.pk)]
        steps = [s["process"] for s in entry["steps"]]
        self.assertTrue(steps)
        self.assertEqual(
            [s["no"] for s in entry["steps"]],
            sorted(s["no"] for s in entry["steps"]),
        )
        self.assertIn("Rev", entry["routing"])

    def test_a_product_with_no_routing_reports_no_steps(self):
        product = Product.objects.create(
            product_code="ND-001", name="No Routing", standard_target_qty=5
        )
        entry = self._defaults()[str(product.pk)]
        self.assertEqual(entry["steps"], [])
        self.assertEqual(entry["routing"], "")

    def test_the_panel_and_payload_are_on_the_page(self):
        r = self.client.get(reverse("portal:prod_create"))
        self.assertContains(r, "From Master Data")
        self.assertContains(r, 'id="productDefaults"')

    def test_the_browser_receives_an_object_not_a_string(self):
        """json_script must not double-encode: the page script indexes by pk."""
        r = self.client.get(reverse("portal:prod_create"))
        payload = self._rendered_defaults(r)
        self.assertIsInstance(payload, dict)

        product = Product.objects.active().first()
        entry = payload[str(product.pk)]
        self.assertIsInstance(entry, dict)
        self.assertEqual(entry["code"], product.product_code)


class ProductDefaultsAppliedTests(TestCase):
    """The defaults are real, not only a browser convenience."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _product(self):
        return Product.objects.active().filter(
            customer__isnull=False, standard_target_qty__gt=0
        ).first()

    def test_a_blank_quantity_falls_back_to_the_standard_target(self):
        product = self._product()
        r = self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "", "priority": "MEDIUM",
        })
        self.assertEqual(r.status_code, 302)
        order = ProductionOrder.objects.latest("id")
        self.assertEqual(order.target_quantity, product.standard_target_qty)

    def test_a_typed_quantity_still_wins(self):
        product = self._product()
        self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "7", "priority": "MEDIUM",
        })
        self.assertEqual(ProductionOrder.objects.latest("id").target_quantity, 7)

    def test_a_blank_customer_falls_back_to_the_products_own(self):
        product = self._product()
        self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "5",
            "customer": "", "priority": "MEDIUM",
        })
        self.assertEqual(ProductionOrder.objects.latest("id").customer, product.customer)

    def test_a_chosen_customer_overrides_the_product_default(self):
        product = self._product()
        other = Customer.objects.active().exclude(pk=product.customer_id).first()
        self.assertIsNotNone(other)
        self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "5",
            "customer": other.pk, "priority": "MEDIUM",
        })
        self.assertEqual(ProductionOrder.objects.latest("id").customer, other)

    def test_the_routing_is_expanded_into_process_steps(self):
        product = Product.objects.active().filter(routings__is_active=True).first()
        self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "5", "priority": "MEDIUM",
        })
        order = ProductionOrder.objects.latest("id")
        self.assertEqual(
            [pp.process.name for pp in order.ordered_processes],
            [s.process.name for s in product.active_routing.steps.order_by("step_no")],
        )

    def test_a_product_with_no_default_target_is_still_rejected_when_blank(self):
        product = Product.objects.create(product_code="NT-001", name="No Target")
        before = ProductionOrder.objects.count()
        r = self.client.post(reverse("portal:prod_create"), {
            "product": product.pk, "target_quantity": "", "priority": "MEDIUM",
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "target quantity")
        self.assertEqual(ProductionOrder.objects.count(), before)
