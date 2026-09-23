"""Document previews: every operator document type shows its file, and
spreadsheets are converted to a PDF that shows the whole sheet."""
from __future__ import annotations

import io
import re
import shutil
import tempfile
import zipfile

from django.conf import settings
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from apps.core.constants import DocumentType
from apps.documents.models import Document
from apps.documents.pdf_convert import spreadsheet_to_pdf
from apps.documents.preview import build_preview, column_letter, load_sheets
from apps.documents.services import approve_document

from .factories import PASSWORD, build_world


def xlsx_bytes(rows=None, extra_sheet=True):
    book = Workbook()
    ws = book.active
    ws.title = "PFMEA"
    for row in rows or [["Step", "Failure Mode", "RPN"], ["Bending", "Crack at bend", 120]]:
        ws.append(row)
    if extra_sheet:
        book.create_sheet("Revisions").append(["Rev", "Note"])
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def docx_bytes():
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    xml = (f'<w:document {w}><w:body>'
           '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Packing Standard</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>Wrap each part in VCI film.</w:t></w:r></w:p>'
           '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Qty/Box</w:t></w:r></w:p></w:tc>'
           '<w:tc><w:p><w:r><w:t>20</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
           '</w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def page_sizes(pdf: bytes):
    """Width x height of every page, read from the PDF's MediaBoxes."""
    boxes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
    return [(float(w), float(h)) for w, h in boxes]


class BuildPreviewTests(TestCase):
    def test_spreadsheets_are_not_parsed_for_the_inline_preview(self):
        for name, ext in (("pfmea.xlsx", ".xlsx"), ("old.xls", ".xls"), ("cp.csv", ".csv")):
            self.assertEqual(build_preview(ContentFile(b"whatever", name=name)),
                             {"kind": "sheet", "extension": ext})

    def test_xlsx_is_loaded_sheet_by_sheet(self):
        sheets = load_sheets(ContentFile(xlsx_bytes(), name="pfmea.xlsx"))
        self.assertEqual([s["name"] for s in sheets], ["PFMEA", "Revisions"])
        self.assertEqual(sheets[0]["rows"][1], ["Bending", "Crack at bend", "120"])
        self.assertEqual(sheets[0]["columns"], ["A", "B", "C"])

    def test_the_whole_workbook_is_loaded(self):
        book = Workbook()
        ws = book.active
        for r in range(6000):
            ws.append([f"r{r}c{c}" for c in range(150)])
        for i in range(14):
            book.create_sheet(f"S{i}").append(["x"])
        buf = io.BytesIO()
        book.save(buf)

        sheets = load_sheets(ContentFile(buf.getvalue(), name="big.xlsx"))
        self.assertEqual(len(sheets), 15)
        self.assertEqual(len(sheets[0]["rows"]), 6000)
        self.assertEqual(sheets[0]["columns"][-1], "ET")
        self.assertEqual(sheets[0]["rows"][-1][-1], "r5999c149")
        self.assertFalse(sheets[0]["truncated"])

    def test_csv_with_semicolons_is_split_into_columns(self):
        sheets = load_sheets(ContentFile(b"Char;Spec\nOD;41 mm\n", name="cp.csv"))
        self.assertEqual(sheets[0]["rows"], [["Char", "Spec"], ["OD", "41 mm"]])

    def test_column_letters_follow_excel(self):
        self.assertEqual([column_letter(i) for i in (0, 25, 26, 51, 103)],
                         ["A", "Z", "AA", "AZ", "CZ"])

    def test_docx_keeps_headings_paragraphs_and_tables(self):
        p = build_preview(ContentFile(docx_bytes(), name="pack.docx"))
        self.assertEqual(p["kind"], "word")
        self.assertEqual(p["blocks"][0], {"type": "heading", "text": "Packing Standard"})
        self.assertEqual(p["blocks"][2]["rows"], [["Qty/Box", "20"]])

    def test_pdf_image_and_text(self):
        self.assertEqual(build_preview(ContentFile(b"%PDF", name="a.pdf"))["kind"], "pdf")
        self.assertEqual(build_preview(ContentFile(b"x", name="a.JPG"))["kind"], "image")
        self.assertEqual(build_preview(ContentFile(b"hello", name="a.txt"))["text"], "hello")

    def test_unreadable_or_unsupported_files_fall_back_to_download(self):
        broken = build_preview(ContentFile(b"not a docx", name="bad.docx"))
        self.assertEqual(broken["kind"], "none")
        self.assertIn("could not be previewed", broken["error"])
        self.assertEqual(build_preview(ContentFile(b"x", name="a.dwg"))["kind"], "none")


class SpreadsheetToPdfTests(TestCase):
    def test_every_sheet_becomes_pages_of_one_pdf(self):
        pdf = spreadsheet_to_pdf(ContentFile(xlsx_bytes(), name="pfmea.xlsx"), title="PFMEA")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertEqual(len(page_sizes(pdf)), 2)  # one page per (small) sheet

    def test_wide_sheets_get_wider_pages_instead_of_losing_columns(self):
        narrow = page_sizes(spreadsheet_to_pdf(ContentFile(xlsx_bytes(), name="n.xlsx")))
        wide_rows = [[f"Characteristic {c} value" for c in range(60)]] * 3
        wide = page_sizes(spreadsheet_to_pdf(
            ContentFile(xlsx_bytes(wide_rows, extra_sheet=False), name="w.xlsx")))
        self.assertAlmostEqual(narrow[0][0], 841.89, places=1)  # A4 landscape
        self.assertGreater(wide[0][0], 60 * 80)                  # all 60 columns side by side

    def test_long_sheets_flow_onto_more_pages_and_long_text_wraps(self):
        rows = [[f"row {r}", "x" * 900] for r in range(400)]
        pdf = spreadsheet_to_pdf(ContentFile(xlsx_bytes(rows, extra_sheet=False), name="l.xlsx"))
        sizes = page_sizes(pdf)
        self.assertGreater(len(sizes), 5)
        self.assertEqual(len(set(sizes)), 1)  # the text wrapped - no page grew for it

    def test_csv_converts_too(self):
        pdf = spreadsheet_to_pdf(ContentFile(b"Char,Spec\nOD,41 mm\n", name="cp.csv"))
        self.assertEqual(len(page_sizes(pdf)), 1)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="budve-test-media-"))
class PreviewScreenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def _doc(self, doc_type, name, data, *, approve=True):
        doc = Document.objects.create(
            document_id=f"DOC-{doc_type}", title=f"{doc_type} file",
            document_type=doc_type, product=self.world["product"],
            file=ContentFile(data, name=name),
        )
        if approve:
            approve_document(doc, approver=self.world["users"]["super"])
        return doc

    def _login(self, key):
        user = self.world["users"][key]
        self.assertTrue(self.client.login(username=user.employee_id, password=PASSWORD))

    def test_uploading_a_spreadsheet_makes_its_pdf(self):
        doc = self._doc(DocumentType.PFMEA, "pfmea.xlsx", xlsx_bytes())
        doc.refresh_from_db()
        self.assertTrue(doc.preview_pdf.name.endswith(".pdf"))
        self.assertEqual(doc.preview_source, doc.file.name)
        doc.preview_pdf.open("rb")
        try:
            self.assertTrue(doc.preview_pdf.read().startswith(b"%PDF"))
        finally:
            doc.preview_pdf.close()

    def test_a_new_file_is_converted_again(self):
        doc = self._doc(DocumentType.PFMEA, "pfmea.xlsx", xlsx_bytes())
        doc.refresh_from_db()
        first = doc.preview_pdf.name
        doc.file = ContentFile(xlsx_bytes(extra_sheet=False), name="pfmea-rev2.xlsx")
        doc.file_name = "pfmea-rev2.xlsx"
        doc.save()
        doc.refresh_from_db()
        self.assertNotEqual(doc.preview_pdf.name, first)
        self.assertFalse(doc.preview_pdf.storage.exists(first))

    def test_operator_sees_the_pdf_of_a_spreadsheet(self):
        doc = self._doc(DocumentType.CONTROL_PLAN, "cp.xlsx", xlsx_bytes())
        self._doc(DocumentType.PACKING_STANDARD, "pack.docx", docx_bytes())
        doc.refresh_from_db()
        self._login("operator")

        response = self.client.get(reverse("portal:op_documents", args=["CONTROL_PLAN"]))
        self.assertContains(response, f'src="{doc.preview_pdf.url}#view=FitH"')
        self.assertContains(response, "Download XLSX")
        self.assertNotContains(response, "Crack at bend")  # it is in the PDF, not the page

        # Word files still read in place.
        response = self.client.get(reverse("portal:op_documents", args=["PACKING_STANDARD"]))
        self.assertContains(response, "Wrap each part in VCI film.")

    def test_spreadsheets_uploaded_before_pdf_previews_are_converted_when_opened(self):
        doc = self._doc(DocumentType.PFD, "pfd.xlsx", xlsx_bytes())
        Document.objects.filter(pk=doc.pk).update(preview_pdf=None, preview_source="")
        self._login("super")
        response = self.client.get(reverse("portal:doc_detail", args=[doc.document_id]))
        doc.refresh_from_db()
        self.assertTrue(doc.preview_pdf)
        self.assertContains(response, doc.preview_pdf.url)

    def test_unconvertible_spreadsheet_still_uploads_and_says_why(self):
        doc = self._doc(DocumentType.PFD, "bad.xlsx", b"not a workbook")
        doc.refresh_from_db()
        self.assertFalse(doc.preview_pdf)
        self._login("super")
        response = self.client.get(reverse("portal:doc_detail", args=[doc.document_id]))
        self.assertContains(response, "could not be converted to PDF")
