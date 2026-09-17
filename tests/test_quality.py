"""Tolerance evaluation, inspections, NCR closure, rejection reasons, documents."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.core.constants import (
    ApprovalStatus,
    DocumentType,
    InspectionStatus,
    NCRStatus,
    ProcessCode,
    ResultChoice,
)
from apps.core.utils import evaluate_tolerance
from apps.documents.models import Document
from apps.documents.services import approve_document, operator_documents, publish_revision
from apps.production.services import create_production_order
from apps.quality.services import (
    checksheet_parameters,
    close_ncr,
    create_ncr,
    create_rejection,
    submit_inspection,
)

from .factories import build_world


class ToleranceTests(TestCase):
    def test_numeric_within_limits_passes(self):
        self.assertEqual(evaluate_tolerance("100.5", 98, 102), ResultChoice.PASS)

    def test_below_lower_limit_fails(self):
        self.assertEqual(evaluate_tolerance("97.9", 98, 102), ResultChoice.FAIL)

    def test_above_upper_limit_fails(self):
        self.assertEqual(evaluate_tolerance("102.1", 98, 102), ResultChoice.FAIL)

    def test_open_upper_bound(self):
        self.assertEqual(evaluate_tolerance("2.8", None, "3.2"), ResultChoice.PASS)
        self.assertEqual(evaluate_tolerance("3.3", None, "3.2"), ResultChoice.FAIL)

    def test_qualitative_values(self):
        self.assertEqual(evaluate_tolerance("OK", None, None), ResultChoice.PASS)
        self.assertEqual(evaluate_tolerance("NOT OK", None, None), ResultChoice.FAIL)
        self.assertEqual(evaluate_tolerance("NG", None, None), ResultChoice.FAIL)


class InspectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=100,
            actor=cls.world["users"]["super"],
        )

    def test_result_is_recomputed_server_side_and_client_input_ignored(self):
        inspection = submit_inspection(
            production_order=self.order, process=self.world["processes"][ProcessCode.BENDING],
            rows=[{"parameter_name": "Dimension", "lower_limit": 98,
                   "upper_limit": 102, "actual_value": "150",
                   "result": ResultChoice.PASS}],   # a lying client
            inspector=self.world["users"]["quality"],
        )
        result = inspection.results.first()
        self.assertEqual(result.result, ResultChoice.FAIL)
        self.assertEqual(inspection.status, InspectionStatus.FAIL)

    def test_all_pass_marks_the_inspection_pass(self):
        inspection = submit_inspection(
            production_order=self.order, process=self.world["processes"][ProcessCode.BENDING],
            rows=[
                {"parameter_name": "Dimension", "lower_limit": 98, "upper_limit": 102,
                 "actual_value": "100"},
                {"parameter_name": "Visual", "actual_value": "OK"},
            ],
            inspector=self.world["users"]["quality"],
        )
        self.assertEqual(inspection.status, InspectionStatus.PASS)
        self.assertEqual(inspection.results.count(), 2)

    def test_empty_inspection_is_refused(self):
        with self.assertRaises(ValidationError):
            submit_inspection(
                production_order=self.order, rows=[],
                inspector=self.world["users"]["quality"],
            )

    def test_checksheet_parameters_prefer_the_component_specific_tolerance(self):
        params = checksheet_parameters(
            component=self.world["component"],
            operation=self.world["operations"][ProcessCode.BENDING],
            product=self.world["product"],
            process=self.world["processes"][ProcessCode.BENDING],
            checksheet_only=True,
        )
        self.assertEqual([p.name for p in params], ["Pipe Diameter"])


class NCRTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=100,
            actor=cls.world["users"]["super"],
        )

    def test_ncr_number_is_generated(self):
        ncr = create_ncr(issue="Dimension out of spec", quantity=5,
                         production_order=self.order,
                         process=self.world["processes"][ProcessCode.BENDING],
                         actor=self.world["users"]["quality"])
        self.assertTrue(ncr.ncr_number.startswith("NCR-"))
        self.assertEqual(ncr.status, NCRStatus.OPEN)
        self.assertTrue(ncr.is_open)

    def test_closing_requires_a_corrective_action(self):
        ncr = create_ncr(issue="Surface crack", quantity=2,
                         production_order=self.order,
                         actor=self.world["users"]["quality"])
        with self.assertRaises(ValidationError):
            close_ncr(ncr, corrective_action="   ", actor=self.world["users"]["quality"])
        close_ncr(ncr, corrective_action="Tool reconditioned.",
                  actor=self.world["users"]["quality"])
        ncr.refresh_from_db()
        self.assertEqual(ncr.status, NCRStatus.CLOSED)
        self.assertFalse(ncr.is_open)


class RejectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=100,
            actor=cls.world["users"]["super"],
        )

    def test_rejection_requires_an_approved_reason(self):
        with self.assertRaises(ValidationError) as ctx:
            create_rejection(quantity=3, reason_code="MADE-UP",
                             production_order=self.order,
                             actor=self.world["users"]["quality"])
        self.assertIn("not an approved rejection reason", str(ctx.exception))

    def test_rejection_with_an_approved_reason_is_recorded(self):
        rejection = create_rejection(quantity=3, reason_code="REJ-DIM",
                                     production_order=self.order,
                                     actor=self.world["users"]["quality"])
        self.assertTrue(rejection.reference_no.startswith("RJ-"))
        self.assertEqual(rejection.reason.code, "REJ-DIM")


class DocumentVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.draft = Document.objects.create(
            document_id="DOC-DRAFT", title="Draft Drawing",
            document_type=DocumentType.DRAWING, product=cls.world["product"],
            approval_status=ApprovalStatus.DRAFT,
        )
        cls.approved = Document.objects.create(
            document_id="DOC-OK", title="Approved Drawing",
            document_type=DocumentType.DRAWING, product=cls.world["product"],
        )

    def test_operators_only_see_approved_effective_documents(self):
        approve_document(self.approved, approver=self.world["users"]["super"])
        visible = operator_documents(product=self.world["product"],
                                     doc_types=[DocumentType.DRAWING])
        ids = {d.document_id for d in visible}
        self.assertIn("DOC-OK", ids)
        self.assertNotIn("DOC-DRAFT", ids)

    def test_publishing_a_revision_returns_the_document_to_draft(self):
        approve_document(self.approved, approver=self.world["users"]["super"])
        publish_revision(self.approved, revision="02", change_note="Dimension update",
                         actor=self.world["users"]["super"])
        self.approved.refresh_from_db()
        self.assertEqual(self.approved.revision, "02")
        self.assertEqual(self.approved.approval_status, ApprovalStatus.DRAFT)
        self.assertEqual(self.approved.revision_history.count(), 1)
        self.assertFalse(
            operator_documents(product=self.world["product"],
                               doc_types=[DocumentType.DRAWING])
            .filter(document_id="DOC-OK").exists()
        )
