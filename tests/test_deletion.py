"""
Deleting a product or a Production ID from the admin portal.

Both are guarded: the code has to be typed back, the cascade is audited, and a
product carrying manufacturing history is deactivated rather than deleted.
"""
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.master_data.models import Product, ProductComponent
from apps.production.models import ProductionOrder

PW = "Belrise@2026"


class ProductDeletionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _spare_product(self, code="DEL-001", with_component=True):
        self.client.post(reverse("portal:md_product_create"), {
            "product_code": code, "name": "Deletable", "uom": "Nos",
            "standard_target_qty": "1",
        })
        product = Product.objects.get(product_code=code)
        if with_component:
            ProductComponent.objects.create(
                product=product, part_number=f"{code}-SP", name="Sub", sequence=1
            )
        return product

    def _delete(self, code, confirm):
        return self.client.post(
            reverse("portal:md_product_delete", args=[code]), {"confirm": confirm}
        )

    def test_a_product_with_no_history_is_deleted(self):
        product = self._spare_product()
        r = self._delete(product.product_code, product.product_code)
        self.assertRedirects(r, reverse("portal:md_products"))
        self.assertFalse(Product.objects.filter(product_code="DEL-001").exists())

    def test_its_sub_parts_go_with_it(self):
        product = self._spare_product("DEL-002")
        self._delete(product.product_code, product.product_code)
        self.assertFalse(ProductComponent.objects.filter(part_number="DEL-002-SP").exists())

    def test_the_code_must_be_typed_back(self):
        product = self._spare_product("DEL-003")
        r = self._delete(product.product_code, "something else")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Product.objects.filter(product_code="DEL-003").exists())

    def test_confirmation_is_not_case_sensitive(self):
        product = self._spare_product("DEL-004")
        self._delete(product.product_code, product.product_code.lower())
        self.assertFalse(Product.objects.filter(product_code="DEL-004").exists())

    def test_a_product_with_production_history_is_refused(self):
        product = ProductionOrder.objects.select_related("product").first().product
        r = self._delete(product.product_code, product.product_code)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

        page = self.client.get(reverse("portal:md_product_detail", args=[product.product_code]))
        self.assertTrue(page.context["delete_blockers"])
        self.assertContains(page, "cannot be deleted")

    def test_the_deletion_is_audited_with_what_went_with_it(self):
        product = self._spare_product("DEL-005")
        self._delete(product.product_code, product.product_code)
        entry = AuditLog.objects.filter(
            module="Master Data", action="DELETE", object_label__startswith="DEL-005"
        ).first()
        self.assertIsNotNone(entry)
        self.assertIn("1 sub-part", entry.old_value["removed_with_it"])

    def test_a_get_request_never_deletes(self):
        product = self._spare_product("DEL-006")
        self.client.get(reverse("portal:md_product_delete", args=[product.product_code]))
        self.assertTrue(Product.objects.filter(product_code="DEL-006").exists())

    def test_deactivate_keeps_the_product_and_toggles_back(self):
        product = ProductionOrder.objects.select_related("product").first().product
        url = reverse("portal:md_product_deactivate", args=[product.product_code])

        self.client.post(url)
        product.refresh_from_db()
        self.assertFalse(product.is_active)

        self.client.post(url)
        product.refresh_from_db()
        self.assertTrue(product.is_active)

    def test_a_read_only_admin_cannot_delete(self):
        product = self._spare_product("DEL-007")
        self.client.logout()
        assert self.client.login(username="QA-001", password=PW)
        r = self._delete(product.product_code, product.product_code)
        self.assertIn(r.status_code, (302, 403))
        self.assertTrue(Product.objects.filter(product_code="DEL-007").exists())

    def test_an_operator_cannot_delete(self):
        product = self._spare_product("DEL-008")
        self.client.logout()
        assert self.client.login(username="OP-BND-001", password=PW)
        r = self._delete(product.product_code, product.product_code)
        self.assertIn(r.status_code, (302, 403))
        self.assertTrue(Product.objects.filter(product_code="DEL-008").exists())


class ProductionOrderDeletionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def setUp(self):
        assert self.client.login(username="MD-001", password=PW)

    def _order(self):
        return ProductionOrder.objects.exclude(status="DISPATCHED").first()

    def _delete(self, order, confirm):
        return self.client.post(
            reverse("portal:prod_order_delete", args=[order.production_id]),
            {"confirm": confirm},
        )

    def test_an_order_is_deleted_with_everything_recorded_against_it(self):
        order = self._order()
        pid, pk = order.production_id, order.pk
        counts = order.counts.count()

        r = self._delete(order, pid)
        self.assertRedirects(r, reverse("portal:prod_orders"))
        self.assertFalse(ProductionOrder.objects.filter(pk=pk).exists())

        from apps.production.models import ProductionCount
        self.assertEqual(
            ProductionCount.objects.filter(production_order_id=pk).count(), 0, counts
        )

    def test_the_production_id_must_be_typed_back(self):
        order = self._order()
        r = self._delete(order, "PROD-0000-00000")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(ProductionOrder.objects.filter(pk=order.pk).exists())

    def test_the_cascade_is_shown_before_deleting(self):
        order = self._order()
        r = self.client.get(reverse("portal:prod_order_detail", args=[order.production_id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Delete this Production ID")
        self.assertIsInstance(r.context["delete_cascade"], list)

    def test_the_deletion_is_audited(self):
        order = self._order()
        pid = order.production_id
        self._delete(order, pid)
        entry = AuditLog.objects.filter(
            module="Production", action="DELETE", object_label=pid
        ).first()
        self.assertIsNotNone(entry)
        self.assertIn("removed_with_it", entry.old_value)

    def test_a_get_request_never_deletes(self):
        order = self._order()
        self.client.get(reverse("portal:prod_order_delete", args=[order.production_id]))
        self.assertTrue(ProductionOrder.objects.filter(pk=order.pk).exists())

    def test_a_dispatched_order_is_kept(self):
        from apps.dispatch.models import DispatchItem

        item = DispatchItem.objects.select_related("production_order").first()
        if item is None or item.production_order is None:
            self.skipTest("seed_demo left no dispatched production order")
        order = item.production_order
        r = self._delete(order, order.production_id)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(ProductionOrder.objects.filter(pk=order.pk).exists())

    def test_an_operator_cannot_delete_a_production_id(self):
        order = self._order()
        self.client.logout()
        assert self.client.login(username="OP-BND-001", password=PW)
        r = self._delete(order, order.production_id)
        self.assertIn(r.status_code, (302, 403))
        self.assertTrue(ProductionOrder.objects.filter(pk=order.pk).exists())
