"""PDI approval chain, packing and the server-side dispatch release rules."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.core.constants import (
    DispatchStatus,
    PackingStatus,
    PDIStatus,
    ProcessCode,
    ResultChoice,
)
from apps.dispatch.services import create_dispatch_order, release_check, set_dispatch_status
from apps.inventory.services import post_finished_goods
from apps.pdi.models import PDIApproval
from apps.pdi.services import (
    approve_pdi,
    complete_packing,
    create_packing_order,
    create_pdi_order,
    mark_package_packed,
    review_pdi,
    submit_pdi_inspection,
)
from apps.production.services import (
    complete_process,
    create_production_order,
    start_process,
    submit_production_count,
)
from apps.quality.services import submit_inspection

from .factories import build_world

PASS_ROWS = [
    {"parameter": "Dimension", "specification": "500 +/- 2",
     "lower_limit": "498", "upper_limit": "502", "actual_value": "500.5"},
    {"parameter": "Visual Inspection", "specification": "No Damage",
     "lower_limit": None, "upper_limit": None, "actual_value": "OK"},
]
FAIL_ROWS = [
    {"parameter": "Dimension", "specification": "500 +/- 2",
     "lower_limit": "498", "upper_limit": "502", "actual_value": "520"},
]


class PDIWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def setUp(self):
        self.order = self._run_production()

    def _run_production(self):
        order = create_production_order(
            product=self.world["product"], target_quantity=100,
            customer=self.world["customer"], actor=self.world["users"]["super"],
        )
        for code in (ProcessCode.BENDING, ProcessCode.WELDING, ProcessCode.PDI):
            pp = order.process_for(code)
            start_process(pp, actor=self.world["users"]["super"])
            submit_production_count(
                production_process=pp, input_quantity=100, good_quantity=100,
                actor=self.world["users"]["operator"],
            )
            submit_inspection(
                production_order=order, production_process=pp, process=pp.process,
                rows=[{"parameter_name": "Dimension", "lower_limit": 98,
                       "upper_limit": 102, "actual_value": "100"}],
                inspector=self.world["users"]["quality"],
            )
            complete_process(pp, actor=self.world["users"]["super"])
        order.refresh_from_db()
        return order

    def test_approval_chain_is_created_with_four_steps(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        self.assertEqual(pdi.approvals.count(), 4)
        self.assertEqual(
            list(pdi.approvals.order_by("sequence").values_list("step", flat=True)),
            [PDIApproval.Step.INSPECTION_COMPLETED, PDIApproval.Step.PDI_REVIEW,
             PDIApproval.Step.PDI_APPROVED, PDIApproval.Step.READY_FOR_PACKING],
        )

    def test_pdi_cannot_be_approved_without_a_passed_inspection(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        with self.assertRaises(ValidationError) as ctx:
            approve_pdi(pdi, approver=self.world["users"]["pdi"])
        self.assertIn("inspection has not passed", str(ctx.exception))

    def test_failed_pdi_inspection_blocks_approval(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        inspection = submit_pdi_inspection(pdi, rows=FAIL_ROWS,
                                           inspector=self.world["users"]["quality"])
        self.assertEqual(inspection.result, ResultChoice.FAIL)
        with self.assertRaises(ValidationError):
            approve_pdi(pdi, approver=self.world["users"]["pdi"])

    def test_full_pdi_happy_path(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        inspection = submit_pdi_inspection(pdi, rows=PASS_ROWS,
                                           inspector=self.world["users"]["quality"])
        self.assertEqual(inspection.result, ResultChoice.PASS)
        review_pdi(pdi, reviewer=self.world["users"]["quality"])
        approve_pdi(pdi, approver=self.world["users"]["pdi"])
        pdi.refresh_from_db()
        self.assertEqual(pdi.status, PDIStatus.APPROVED)
        self.assertTrue(pdi.is_approved)
        self.assertEqual(pdi.approvals.filter(is_complete=True).count(), 4)


class PackingTests(PDIWorkflowTests):
    def _approved_pdi(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        submit_pdi_inspection(pdi, rows=PASS_ROWS, inspector=self.world["users"]["quality"])
        approve_pdi(pdi, approver=self.world["users"]["pdi"])
        return pdi

    def test_packing_requires_an_approved_pdi(self):
        with self.assertRaises(ValidationError) as ctx:
            create_packing_order(production_order=self.order, quantity=100,
                                 actor=self.world["users"]["pdi"])
        self.assertIn("no approved PDI", str(ctx.exception))

    def test_packages_and_labels_are_generated(self):
        self._approved_pdi()
        packing = create_packing_order(production_order=self.order, quantity=100,
                                       units_per_package=40,
                                       actor=self.world["users"]["pdi"])
        self.assertEqual(packing.packages.count(), 3)   # 40 + 40 + 20
        self.assertEqual([p.quantity for p in packing.packages.all()], [40, 40, 20])
        self.assertTrue(all(p.qr_payload.startswith("BUDVE:PKG:") for p in packing.packages.all()))

    def test_packing_cannot_complete_while_packages_are_pending(self):
        self._approved_pdi()
        packing = create_packing_order(production_order=self.order, quantity=100,
                                       actor=self.world["users"]["pdi"])
        with self.assertRaises(ValidationError) as ctx:
            complete_packing(packing, actor=self.world["users"]["pdi"])
        self.assertIn("still pending", str(ctx.exception))

        for package in packing.packages.all():
            mark_package_packed(package, actor=self.world["users"]["pdi"])
        complete_packing(packing, actor=self.world["users"]["pdi"])
        packing.refresh_from_db()
        self.assertEqual(packing.status, PackingStatus.COMPLETED)


class DispatchReleaseTests(PDIWorkflowTests):
    def _ready_order(self):
        pdi = create_pdi_order(production_order=self.order, quantity=100,
                               actor=self.world["users"]["pdi"])
        submit_pdi_inspection(pdi, rows=PASS_ROWS, inspector=self.world["users"]["quality"])
        approve_pdi(pdi, approver=self.world["users"]["pdi"])
        packing = create_packing_order(production_order=self.order, quantity=100,
                                       actor=self.world["users"]["pdi"])
        for package in packing.packages.all():
            mark_package_packed(package, actor=self.world["users"]["pdi"])
        complete_packing(packing, actor=self.world["users"]["pdi"])
        post_finished_goods(production_order=self.order, quantity=100,
                            actor=self.world["users"]["pdi"])
        return packing

    def test_release_is_blocked_before_pdi_and_packing(self):
        reasons = release_check(self.order)
        self.assertTrue(reasons)
        self.assertTrue(any("PDI approval is missing" in r for r in reasons))
        self.assertTrue(any("Packing has not been completed" in r for r in reasons))

    def test_dispatch_is_refused_while_blocked(self):
        with self.assertRaises(ValidationError):
            create_dispatch_order(
                customer=self.world["customer"],
                items=[{"production_order": self.order, "quantity": 100}],
                actor=self.world["users"]["pdi"],
            )

    def test_dispatch_succeeds_once_every_rule_is_satisfied(self):
        packing = self._ready_order()
        self.assertEqual(release_check(self.order), [])
        dispatch = create_dispatch_order(
            customer=self.world["customer"],
            items=[{"production_order": self.order, "quantity": 100,
                    "packing_order": packing}],
            vehicle_number="MP-09-1234", actor=self.world["users"]["pdi"],
        )
        self.assertTrue(dispatch.dispatch_id.startswith("DISP-"))
        self.assertEqual(dispatch.total_quantity, 100)
        self.assertEqual(dispatch.status, DispatchStatus.PLANNED)

    def test_authorised_override_is_recorded_in_the_audit_trail(self):
        from apps.audit.models import AuditLog

        dispatch = create_dispatch_order(
            customer=self.world["customer"],
            items=[{"production_order": self.order, "quantity": 100}],
            actor=self.world["users"]["super"],
            allow_override=True,
            override_reason="Customer collected ex-works under concession.",
        )
        self.assertTrue(
            AuditLog.objects.filter(action="OVERRIDE", module="PDI & Dispatch",
                                    object_id=str(dispatch.pk)).exists()
        )

    def test_shipment_transitions_update_finished_goods(self):
        packing = self._ready_order()
        dispatch = create_dispatch_order(
            customer=self.world["customer"],
            items=[{"production_order": self.order, "quantity": 100,
                    "packing_order": packing}],
            actor=self.world["users"]["pdi"],
        )
        set_dispatch_status(dispatch, DispatchStatus.LOADED,
                            actor=self.world["users"]["pdi"])
        set_dispatch_status(dispatch, DispatchStatus.IN_TRANSIT,
                            actor=self.world["users"]["pdi"])
        fg = self.order.finished_goods.first()
        self.assertEqual(fg.dispatched_quantity, 100)
        self.assertEqual(fg.available_quantity, 0)
