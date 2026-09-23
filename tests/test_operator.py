"""The operator workflow end to end, through the actual HTTP views."""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from apps.core.constants import DocumentType, ProcessCode
from apps.documents.models import Document
from apps.documents.services import approve_document
from apps.master_data.models import ComponentOperation, ProcessInstruction
from apps.production.models import ProductionCount
from apps.production.services import create_production_order, start_process
from apps.quality.models import Inspection

from .factories import PASSWORD, build_world


class OperatorWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=500,
            customer=cls.world["customer"], plant=cls.world["plant"],
            actor=cls.world["users"]["super"],
        )
        start_process(cls.order.process_for(ProcessCode.BENDING),
                      actor=cls.world["users"]["super"])

        cls.component_operation = ComponentOperation.objects.create(
            component=cls.world["component"],
            process=cls.world["processes"][ProcessCode.BENDING],
            operation=cls.world["operations"][ProcessCode.BENDING],
            machine=cls.world["machines"][ProcessCode.BENDING],
            fixture_die="DIE-BND-04",
            spec_values=[{"label": "Tube Size", "value": "D41 mm"},
                         {"label": "Bend Radius", "value": "R38 (TYP)"}],
        )
        for seq, text in enumerate(["Verify material identification.",
                                    "Check tube size and thickness."], start=1):
            ProcessInstruction.objects.create(
                component_operation=cls.component_operation, sequence=seq, text=text
            )

        cls.drawing = Document.objects.create(
            document_id="DWG-IA343865", title="IA343865 PIPE Drawing",
            document_type=DocumentType.DRAWING, product=cls.world["product"],
            component=cls.world["component"],
        )
        approve_document(cls.drawing, approver=cls.world["users"]["super"])

    def setUp(self):
        operator = self.world["users"]["operator"]
        self.assertTrue(self.client.login(username=operator.employee_id, password=PASSWORD))
        self.pid = self.order.production_id
        self.part = self.world["component"].part_number

    # -- navigation ----------------------------------------------------
    def test_dashboard_lists_only_assigned_work(self):
        response = self.client.get(reverse("portal:op_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.pid)

    def test_scanning_a_production_id_opens_the_assembly(self):
        response = self.client.post(reverse("portal:op_dashboard"),
                                    {"production_id": self.pid})
        self.assertRedirects(response, reverse("portal:op_product", args=[self.pid]))

    def test_scanning_an_unknown_id_shows_an_error(self):
        response = self.client.post(reverse("portal:op_dashboard"),
                                    {"production_id": "PROD-1999-00001"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "was not found")

    def test_assembly_screen_shows_the_product_details(self):
        response = self.client.get(reverse("portal:op_product", args=[self.pid]))
        self.assertContains(response, "CABIN TILT HANDLE ASSY")
        self.assertContains(response, "IA343874")

    def test_component_list_shows_the_sub_parts(self):
        response = self.client.get(reverse("portal:op_components", args=[self.pid]))
        self.assertContains(response, "IA343865")
        self.assertContains(response, "PIPE")

    def test_operation_picker_lists_the_routed_processes(self):
        response = self.client.get(
            reverse("portal:op_operations", args=[self.pid, self.part])
        )
        self.assertContains(response, "Bending")
        self.assertContains(response, "Welding")

    def test_process_details_come_from_master_data(self):
        response = self.client.get(
            reverse("portal:op_operation", args=[self.pid, self.part, "bending"])
        )
        self.assertContains(response, "Tube Size")
        self.assertContains(response, "R38 (TYP)")
        self.assertContains(response, "DIE-BND-04")
        self.assertContains(response, "Verify material identification.")

    # -- checksheet ----------------------------------------------------
    def test_checksheet_renders_the_component_tolerances(self):
        response = self.client.get(
            reverse("portal:op_checksheet", args=[self.pid, self.part, "bending"])
        )
        self.assertContains(response, "Pipe Diameter")

    def test_passing_checksheet_advances_to_the_counter(self):
        parameter = self.world["component"].quality_parameters.first()
        response = self.client.post(
            reverse("portal:op_checksheet", args=[self.pid, self.part, "bending"]),
            {f"actual_{parameter.pk}": "41.0", "remark": "All parameters within specification."},
        )
        self.assertRedirects(
            response, reverse("portal:op_counter", args=[self.pid, self.part, "bending"])
        )
        self.assertEqual(Inspection.objects.filter(production_order=self.order).count(), 1)
        self.assertEqual(Inspection.objects.first().status, "PASS")

    def test_failing_checksheet_keeps_the_operator_on_the_checksheet(self):
        parameter = self.world["component"].quality_parameters.first()
        response = self.client.post(
            reverse("portal:op_checksheet", args=[self.pid, self.part, "bending"]),
            {f"actual_{parameter.pk}": "48.0"}, follow=True,
        )
        self.assertEqual(Inspection.objects.first().status, "FAIL")
        self.assertContains(response, "QC hold")

    # -- production counter -------------------------------------------
    def test_reconciled_count_is_saved_and_success_screen_is_shown(self):
        response = self.client.post(
            reverse("portal:op_counter", args=[self.pid, self.part, "bending"]),
            {"input_quantity": 100, "good_quantity": 92, "rework_quantity": 5,
             "reject_quantity": 3, "pending_quantity": 0},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/success/", response["Location"])

        count = ProductionCount.objects.get()
        self.assertEqual(count.input_quantity, 100)
        self.assertEqual(count.good_quantity, 92)
        self.assertEqual(count.operator, self.world["users"]["operator"])
        self.assertEqual(count.component, self.world["component"])

        success = self.client.get(response["Location"])
        self.assertContains(success, "Production Updated Successfully!")
        self.assertContains(success, "IA343865")

    def test_counter_starts_from_what_is_still_pending_for_the_part(self):
        url = reverse("portal:op_counter", args=[self.pid, self.part, "bending"])
        required = self.order.components.get(component=self.world["component"]).required_quantity

        response = self.client.get(url)
        self.assertContains(response, f'name="input_quantity" data-count="input" value="{required}"')

        self.client.post(url, {"input_quantity": 50, "good_quantity": 40,
                               "rework_quantity": 0, "reject_quantity": 0,
                               "pending_quantity": 10})
        left = required - 40
        response = self.client.get(url)
        self.assertContains(response, f'name="input_quantity" data-count="input" value="{left}"')

        # Any operator of the process sees the same balance - and cannot overshoot it.
        response = self.client.post(url, {"input_quantity": left + 1, "good_quantity": left + 1,
                                           "rework_quantity": 0, "reject_quantity": 0,
                                           "pending_quantity": 0}, follow=True)
        self.assertContains(response, f"still pending for {self.part} at Bending")
        self.assertEqual(ProductionCount.objects.count(), 1)

    def test_unreconciled_count_is_refused_with_a_message(self):
        response = self.client.post(
            reverse("portal:op_counter", args=[self.pid, self.part, "bending"]),
            {"input_quantity": 100, "good_quantity": 90, "rework_quantity": 5,
             "reject_quantity": 3, "pending_quantity": 0},
            follow=True,
        )
        self.assertEqual(ProductionCount.objects.count(), 0)
        self.assertContains(response, "must equal Good + Rework + Reject + Pending")

    # -- documents -----------------------------------------------------
    def test_operator_sees_approved_drawings_only(self):
        Document.objects.create(
            document_id="DWG-DRAFT", title="Unapproved Drawing",
            document_type=DocumentType.DRAWING, product=self.world["product"],
        )
        response = self.client.get(
            reverse("portal:op_documents", args=["DRAWING"]) + f"?pid={self.pid}"
        )
        self.assertContains(response, "IA343865 PIPE Drawing")
        self.assertNotContains(response, "Unapproved Drawing")

    def test_operator_cannot_browse_a_restricted_document_category(self):
        response = self.client.get(reverse("portal:op_documents", args=["SOP"]))
        self.assertEqual(response.status_code, 403)

    def test_operator_navigation_has_no_admin_entries(self):
        response = self.client.get(reverse("portal:op_dashboard"))
        body = response.content.decode()
        for forbidden in ("Master Data", "HR & Access", "Audit & Compliance",
                          "System Settings", "Workflow Engine"):
            self.assertNotIn(forbidden, body)
        for allowed in ("Drawing", "PFD", "PFMEA", "Control Plan", "Packing Standard"):
            self.assertIn(allowed, body)
