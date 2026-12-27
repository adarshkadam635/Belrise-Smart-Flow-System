"""Master data admin: component checksheet rows, managed from the component page."""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from apps.master_data.models import Product, ProductComponent

from .factories import PASSWORD, build_world


class ChecksheetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_world()

    def setUp(self):
        self.assertTrue(self.client.login(username="SA-001", password=PASSWORD))
        product = Product.objects.create(product_code="NEW-1", name="Handle Assy")
        self.part = ProductComponent.objects.create(product=product, part_number="SP-01",
                                                    name="Pipe")

    def test_add_checksheet_row(self):
        add = reverse("portal:md_checksheet_add", args=[self.part.pk])
        r = self.client.post(add, {"name": "Length", "lower_limit": "99.5",
                                   "upper_limit": "100.5", "sequence": 1})
        self.assertRedirects(r, reverse("portal:md_component_detail", args=[self.part.pk]))
        row = self.part.quality_parameters.get()
        self.assertTrue(row.is_checksheet)
        self.assertEqual(row.product, self.part.product)

        r = self.client.post(add, {"name": "Bad", "lower_limit": "5", "upper_limit": "1",
                                   "sequence": 2})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.part.quality_parameters.count(), 1)

        r = self.client.get(reverse("portal:md_component_detail", args=[self.part.pk]))
        self.assertContains(r, "Length")
