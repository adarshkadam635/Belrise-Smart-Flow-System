"""Master admin can add and edit products from the portal."""
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.master_data.models import Product

PW = "Belrise@2026"


class ProductCrudTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def _login(self, uid):
        assert self.client.login(username=uid, password=PW)

    def test_master_admin_can_add_and_edit_product(self):
        self._login("MD-001")
        r = self.client.post(reverse("portal:md_product_create"), {
            "product_code": "tst-001", "name": "Test Bracket", "part_number": "P-1",
            "uom": "Nos", "standard_target_qty": "50",
        })
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context.get("error"))
        p = Product.objects.get(product_code="TST-001")
        self.assertEqual(p.standard_target_qty, 50)
        r = self.client.post(reverse("portal:md_product_edit", args=["TST-001"]), {
            "name": "Renamed", "uom": "Nos", "standard_target_qty": "5", "is_active": "on",
        })
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.name, "Renamed")

    def test_super_admin_can_add(self):
        self._login("SA-001")
        r = self.client.post(reverse("portal:md_product_create"),
                             {"product_code": "TST-002", "name": "X", "uom": "Nos"})
        self.assertEqual(r.status_code, 302)

    def test_duplicate_code_rejected(self):
        self._login("MD-001")
        code = Product.objects.first().product_code
        r = self.client.post(reverse("portal:md_product_create"),
                             {"product_code": code, "name": "Dup", "uom": "Nos"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already exists")

    def test_other_roles_cannot_add(self):
        self._login("QA-001")
        r = self.client.post(reverse("portal:md_product_create"),
                             {"product_code": "NOPE", "name": "X"})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Product.objects.filter(product_code="NOPE").exists())


class ProductDocumentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def test_master_admin_adds_and_removes_document(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.documents.models import Document

        self.client.login(username="MD-001", password=PW)
        product = Product.objects.first()
        url = reverse("portal:md_product_document", args=[product.product_code])
        r = self.client.post(url, {
            "document_type": "PFMEA",
            "file": SimpleUploadedFile("pfmea.pdf", b"%PDF-1.4 test", content_type="application/pdf"),
        })
        self.assertEqual(r.status_code, 302)
        doc = Document.objects.get(product=product, document_type="PFMEA", title__contains="PFMEA")
        self.assertEqual(doc.approval_status, "APPROVED")
        self.assertContains(self.client.get(reverse("portal:md_product_detail",
                                                    args=[product.product_code])), doc.document_id)
        self.client.post(url, {"action": "remove", "document": str(doc.pk)})
        doc.refresh_from_db()
        self.assertFalse(doc.is_active)

    def test_master_admin_adds_multiple_documents_sequentially(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.documents.models import Document

        self.client.login(username="MD-001", password=PW)
        product = Product.objects.first()
        url = reverse("portal:md_product_document", args=[product.product_code])

        # Upload first document
        r1 = self.client.post(url, {
            "document_type": "PFMEA",
            "file": SimpleUploadedFile("pfmea.pdf", b"%PDF-1.4 test 1", content_type="application/pdf"),
        })
        self.assertEqual(r1.status_code, 302)

        # Upload second document (should not hit unique constraint)
        r2 = self.client.post(url, {
            "document_type": "CONTROL_PLAN",
            "file": SimpleUploadedFile("cp.pdf", b"%PDF-1.4 test 2", content_type="application/pdf"),
        })
        self.assertEqual(r2.status_code, 302)

        docs = Document.objects.filter(product=product).order_by("created_at")
        doc_ids = [d.document_id for d in docs]
        self.assertEqual(len(doc_ids), len(set(doc_ids)), "Document IDs must all be unique")

    def test_other_roles_denied(self):
        self.client.login(username="QA-001", password=PW)
        product = Product.objects.first()
        r = self.client.post(reverse("portal:md_product_document", args=[product.product_code]), {})
        self.assertEqual(r.status_code, 403)

