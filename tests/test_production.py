"""Production count reconciliation, routing sequence and quality gates."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.core.constants import (
    InspectionStatus,
    ProcessCode,
    ProcessStatus,
    ProductionOrderStatus,
)
from apps.production.models import ProductionCount, ProductionOrder
from apps.production.services import (
    complete_process,
    create_production_order,
    quality_gate,
    start_process,
    submit_production_count,
)
from apps.quality.services import create_ncr, submit_inspection

from .factories import build_world


class ProductionCountReconciliationTests(TestCase):
    """Input = Good + Rework + Reject + Pending - enforced server-side."""

    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(
            product=cls.world["product"], target_quantity=100,
            customer=cls.world["customer"], plant=cls.world["plant"],
            actor=cls.world["users"]["super"],
        )
        cls.bending = cls.order.process_for(ProcessCode.BENDING)

    def test_reconciled_count_is_accepted(self):
        count = submit_production_count(
            production_process=self.bending,
            input_quantity=100, good_quantity=92,
            rework_quantity=5, reject_quantity=3, pending_quantity=0,
            actor=self.world["users"]["operator"],
        )
        self.assertTrue(count.is_reconciled)
        self.assertEqual(count.reconciled_total, 100)
        self.bending.refresh_from_db()
        self.assertEqual(self.bending.good_quantity, 92)

    def test_unreconciled_count_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            submit_production_count(
                production_process=self.bending,
                input_quantity=100, good_quantity=90,
                rework_quantity=5, reject_quantity=3, pending_quantity=0,
                actor=self.world["users"]["operator"],
            )
        self.assertIn("input_quantity", ctx.exception.message_dict)
        self.assertEqual(ProductionCount.objects.count(), 0)

    def test_model_level_validation_also_blocks_direct_writes(self):
        """Even a direct ORM write cannot store an unreconciled count."""
        with self.assertRaises(ValidationError):
            ProductionCount.objects.create(
                production_order=self.order,
                production_process=self.bending,
                input_quantity=50, good_quantity=10,
                rework_quantity=0, reject_quantity=0, pending_quantity=0,
            )

    def test_zero_input_is_rejected(self):
        with self.assertRaises(ValidationError):
            submit_production_count(
                production_process=self.bending,
                input_quantity=0, good_quantity=0,
                actor=self.world["users"]["operator"],
            )


class RoutingSequenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def setUp(self):
        self.order = create_production_order(
            product=self.world["product"], target_quantity=100,
            actor=self.world["users"]["super"],
        )
        self.bending = self.order.process_for(ProcessCode.BENDING)
        self.welding = self.order.process_for(ProcessCode.WELDING)

    def test_routing_is_expanded_from_the_product(self):
        self.assertEqual(self.order.processes.count(), 3)
        self.assertEqual(
            [p.process.code for p in self.order.ordered_processes],
            [ProcessCode.BENDING, ProcessCode.WELDING, ProcessCode.PDI],
        )

    def test_cannot_start_a_later_step_first(self):
        with self.assertRaises(ValidationError) as ctx:
            start_process(self.welding, actor=self.world["users"]["welding"])
        self.assertIn("Routing sequence violation", str(ctx.exception))

    def test_first_step_starts_and_marks_machine_running(self):
        start_process(self.bending, actor=self.world["users"]["bending"])
        self.bending.refresh_from_db()
        self.assertEqual(self.bending.status, ProcessStatus.IN_PROGRESS)
        self.assertEqual(self.bending.machine.status, "RUNNING")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrderStatus.IN_PROGRESS)


class QualityGateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def setUp(self):
        self.order = create_production_order(
            product=self.world["product"], target_quantity=100,
            actor=self.world["users"]["super"],
        )
        self.bending = self.order.process_for(ProcessCode.BENDING)
        start_process(self.bending, actor=self.world["users"]["bending"])
        submit_production_count(
            production_process=self.bending, input_quantity=100,
            good_quantity=100, actor=self.world["users"]["operator"],
        )

    def _pass_inspection(self):
        return submit_inspection(
            production_order=self.order, production_process=self.bending,
            process=self.bending.process,
            rows=[{"parameter_name": "Dimension", "specification": "100 +/- 2",
                   "lower_limit": 98, "upper_limit": 102, "actual_value": "100.5"}],
            inspector=self.world["users"]["quality"],
        )

    def _fail_inspection(self):
        return submit_inspection(
            production_order=self.order, production_process=self.bending,
            process=self.bending.process,
            rows=[{"parameter_name": "Dimension", "specification": "100 +/- 2",
                   "lower_limit": 98, "upper_limit": 102, "actual_value": "105.0"}],
            inspector=self.world["users"]["quality"],
        )

    def test_gate_blocks_without_a_passed_inspection(self):
        gate = quality_gate(self.bending)
        self.assertFalse(gate.allowed)
        self.assertTrue(any("passed in-process inspection" in r for r in gate.reasons))

    def test_failed_inspection_blocks_and_puts_step_on_qc_hold(self):
        inspection = self._fail_inspection()
        self.assertEqual(inspection.status, InspectionStatus.FAIL)
        self.bending.refresh_from_db()
        self.assertEqual(self.bending.status, ProcessStatus.QC_HOLD)
        gate = quality_gate(self.bending)
        self.assertFalse(gate.allowed)
        self.assertTrue(any("failed" in r for r in gate.reasons))

    def test_open_ncr_blocks_completion(self):
        self._pass_inspection()
        create_ncr(issue="Dimension out of spec", quantity=5,
                   production_order=self.order, process=self.bending.process,
                   actor=self.world["users"]["quality"])
        gate = quality_gate(self.bending)
        self.assertFalse(gate.allowed)
        self.assertTrue(any("Open NCR" in r for r in gate.reasons))
        with self.assertRaises(ValidationError):
            complete_process(self.bending, actor=self.world["users"]["bending"])

    def test_clear_gate_allows_completion_and_advances_routing(self):
        self._pass_inspection()
        gate = quality_gate(self.bending)
        self.assertTrue(gate.allowed, gate.reasons)
        complete_process(self.bending, actor=self.world["users"]["bending"])
        self.bending.refresh_from_db()
        self.assertEqual(self.bending.status, ProcessStatus.COMPLETED)
        welding = self.order.process_for(ProcessCode.WELDING)
        self.assertEqual(welding.status, ProcessStatus.WAITING)

    def test_blocked_gate_can_be_overridden_by_an_authorised_user_and_is_audited(self):
        from apps.audit.models import AuditLog
        from apps.workflow.models import GateOverride

        self._fail_inspection()
        complete_process(
            self.bending, actor=self.world["users"]["quality"],
            override_reason="Customer concession CN-114 on file.",
        )
        self.bending.refresh_from_db()
        self.assertEqual(self.bending.status, ProcessStatus.COMPLETED)
        self.assertEqual(GateOverride.objects.count(), 1)
        self.assertTrue(
            AuditLog.objects.filter(action="OVERRIDE",
                                    production_id=self.order.production_id).exists()
        )

    def test_unauthorised_user_cannot_override(self):
        self._fail_inspection()
        with self.assertRaises(ValidationError) as ctx:
            complete_process(
                self.bending, actor=self.world["users"]["operator"],
                override_reason="Please let it through.",
            )
        self.assertIn("not authorised", str(ctx.exception))


class ProductionIdTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def test_production_ids_are_sequential_and_unique(self):
        first = create_production_order(product=self.world["product"], target_quantity=10)
        second = create_production_order(product=self.world["product"], target_quantity=10)
        self.assertNotEqual(first.production_id, second.production_id)
        self.assertTrue(first.production_id.startswith("PROD-"))
        self.assertEqual(ProductionOrder.objects.count(), 2)

    def test_components_are_expanded_onto_the_order(self):
        order = create_production_order(product=self.world["product"], target_quantity=25)
        self.assertEqual(order.components.count(), 1)
        self.assertEqual(order.components.first().required_quantity, 25)
