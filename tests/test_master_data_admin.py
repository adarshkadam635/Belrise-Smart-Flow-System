"""Master data admin: Product -> Sub Part -> checksheet / documents, all from the portal."""
from __future__ import annotations

import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.constants import UOM
from apps.master_data.models import Product, ProductComponent

from .factories import PASSWORD, build_world

MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA)
class MasterDataAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_world()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.assertTrue(self.client.login(username="SA-001", password=PASSWORD))

    def test_product_sub_part_checksheet_document_flow(self):
        r = self.client.post(reverse("portal:md_product_add"), {
            "product_code": "NEW-1", "name": "Handle Assy", "uom": UOM.NOS,
            "standard_target_qty": 0, "is_active": "on",
        })
        self.assertRedirects(r, reverse("portal:md_product_detail", args=["NEW-1"]))
        product = Product.objects.get(product_code="NEW-1")

        add_part = reverse("portal:md_sub_part_add", args=["NEW-1"])
        part_data = {"part_number": "SP-01", "name": "Pipe", "quantity_per_assembly": 1,
                     "sequence": 1, "is_active": "on"}
        self.client.post(add_part, part_data)
        part = ProductComponent.objects.get(product=product, part_number="SP-01")

        # Same Sub Part ID twice under one product is a form error, not a crash.
        r = self.client.post(add_part, part_data)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(product.components.count(), 1)

        self.client.post(reverse("portal:md_checksheet_add", args=["NEW-1", part.pk]), {
            "name": "Length", "lower_limit": "99.5", "upper_limit": "100.5", "sequence": 1,
        })
        row = part.quality_parameters.get()
        self.assertTrue(row.is_checksheet)

        r = self.client.post(reverse("portal:md_checksheet_add", args=["NEW-1", part.pk]), {
            "name": "Bad", "lower_limit": "5", "upper_limit": "1", "sequence": 2,
        })
        self.assertEqual(r.status_code, 200)

        self.client.post(reverse("portal:md_sub_part_document_add", args=["NEW-1", part.pk]), {
            "title": "Pipe drawing", "document_type": "DRAWING", "revision": "01",
            "file": SimpleUploadedFile("pipe.pdf", b"%PDF-1.4 test", "application/pdf"),
        })
        doc = part.documents.get()
        self.assertEqual(doc.product, product)

        r = self.client.get(reverse("portal:md_sub_part_detail", args=["NEW-1", part.pk]))
        self.assertContains(r, "Length")
        self.assertContains(r, doc.document_id)
