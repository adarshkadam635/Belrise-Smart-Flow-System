"""Audit trail coverage, workflow transitions, barcode and stage sequencing."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.audit.models import AuditLog
from apps.core.barcode import (
    build_package_payload,
    build_production_payload,
    parse_payload,
    qr_data_uri,
)
from apps.core.constants import AuditAction, ProcessCode, ProcessStatus, ProductionOrderStatus
from apps.master_data.models import OperationStage
from apps.production.services import (
    complete_stage,
    create_production_order,
    set_order_status,
    start_process,
    submit_production_count,
)
from apps.workflow.models import StateTransition, WorkflowEntity
from apps.workflow.services import can_transition

from .factories import PASSWORD, build_world


class AuditTrailTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()

    def test_order_creation_is_audited(self):
        order = create_production_order(
            product=self.world["product"], target_quantity=50,
            actor=self.world["users"]["super"],
        )
        entry = AuditLog.objects.filter(
            action=AuditAction.CREATE, module="Production",
            production_id=order.production_id,
        ).first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.user, self.world["users"]["super"])
        self.assertEqual(entry.new_value["target_quantity"], 50)

    def test_count_submission_is_audited_with_the_quantities(self):
        order = create_production_order(product=self.world["product"], target_quantity=50)
        pp = order.process_for(ProcessCode.BENDING)
        submit_production_count(
            production_process=pp, input_quantity=50, good_quantity=48,
            reject_quantity=2, actor=self.world["users"]["operator"],
        )
        entry = AuditLog.objects.filter(action=AuditAction.SUBMIT,
                                        module="Production").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.new_value["good"], 48)
        self.assertEqual(entry.new_value["reject"], 2)

    def test_login_and_logout_are_audited(self):
        user = self.world["users"]["bending"]
        self.client.login(username=user.employee_id, password=PASSWORD)
        self.assertTrue(
            AuditLog.objects.filter(action=AuditAction.LOGIN, user=user).exists()
        )
        self.client.logout()
        self.assertTrue(
            AuditLog.objects.filter(action=AuditAction.LOGOUT, user=user).exists()
        )

    def test_failed_login_is_recorded(self):
        from apps.accounts.models import LoginAudit

        self.client.login(username="SA-001", password="wrong-password")
        self.assertTrue(LoginAudit.objects.filter(successful=False).exists())

    def test_user_creation_and_role_change_are_audited(self):
        from apps.accounts.services import assign_roles, create_user
        from apps.core.constants import RoleCode

        user = create_user(
            employee_id="NEW-001", password="Str0ng!Passw0rd",
            roles=[RoleCode.MACHINE_USER], actor=self.world["users"]["super"],
        )
        self.assertTrue(
            AuditLog.objects.filter(module="HR & Access", object_id=str(user.pk),
                                    action=AuditAction.CREATE).exists()
        )
        assign_roles(user, [RoleCode.QUALITY_USER], actor=self.world["users"]["super"])
        entry = AuditLog.objects.filter(module="HR & Access",
                                        action=AuditAction.UPDATE).first()
        self.assertEqual(entry.new_value["roles"], [str(RoleCode.QUALITY_USER)])

    def test_audit_log_is_read_only_in_the_admin(self):
        from django.contrib.admin.sites import site

        from apps.audit.admin import AuditLogAdmin

        admin = AuditLogAdmin(AuditLog, site)
        self.assertFalse(admin.has_add_permission(None))
        self.assertFalse(admin.has_change_permission(None))
        self.assertFalse(admin.has_delete_permission(None))


class WorkflowTransitionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        for src, dst in [("CREATED", "IN_PROGRESS"), ("IN_PROGRESS", "COMPLETED"),
                         ("COMPLETED", "PDI")]:
            StateTransition.objects.create(
                entity=WorkflowEntity.PRODUCTION_ORDER, from_status=src, to_status=dst
            )

    def test_configured_edges_are_allowed(self):
        self.assertTrue(can_transition(WorkflowEntity.PRODUCTION_ORDER,
                                       "CREATED", "IN_PROGRESS"))

    def test_unconfigured_edges_are_refused(self):
        self.assertFalse(can_transition(WorkflowEntity.PRODUCTION_ORDER,
                                        "CREATED", "DISPATCHED"))

    def test_service_refuses_an_illegal_transition(self):
        order = create_production_order(product=self.world["product"], target_quantity=10)
        with self.assertRaises(ValidationError):
            set_order_status(order, ProductionOrderStatus.DISPATCHED,
                             actor=self.world["users"]["super"])


class StageSequenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        welding_op = cls.world["operations"][ProcessCode.WELDING]
        for seq, name in enumerate(
            ["Fixture & Tack Welding", "Main Welding", "Cleaning & Visual Check",
             "Final Inspection"], start=1
        ):
            OperationStage.objects.create(operation=welding_op, sequence=seq, name=name)

    def setUp(self):
        self.order = create_production_order(
            product=self.world["product"], target_quantity=50,
            actor=self.world["users"]["super"],
        )
        bending = self.order.process_for(ProcessCode.BENDING)
        start_process(bending, actor=self.world["users"]["super"])
        submit_production_count(production_process=bending, input_quantity=50,
                                good_quantity=50, actor=self.world["users"]["operator"])
        bending.status = ProcessStatus.COMPLETED
        bending.save()
        self.welding = self.order.process_for(ProcessCode.WELDING)
        start_process(self.welding, actor=self.world["users"]["welding"])

    def test_stages_are_materialised_for_a_multi_stage_process(self):
        self.assertEqual(self.welding.stages.count(), 4)

    def test_stage_cannot_be_completed_out_of_sequence(self):
        third = self.welding.stages.get(sequence=3)
        with self.assertRaises(ValidationError) as ctx:
            complete_stage(third, actor=self.world["users"]["welding"])
        self.assertIn("Stage sequence violation", str(ctx.exception))

    def test_stages_complete_in_order(self):
        for stage in self.welding.stages.order_by("sequence"):
            complete_stage(stage, actor=self.world["users"]["welding"])
        self.assertEqual(
            self.welding.stages.filter(status=ProcessStatus.COMPLETED).count(), 4
        )

    def test_authorised_override_allows_out_of_sequence_completion(self):
        from apps.workflow.models import GateOverride

        third = self.welding.stages.get(sequence=3)
        complete_stage(third, actor=self.world["users"]["quality"],
                       override_reason="Stage 1 and 2 completed on the previous shift.")
        third.refresh_from_db()
        self.assertEqual(third.status, ProcessStatus.COMPLETED)
        self.assertEqual(GateOverride.objects.count(), 1)


class BarcodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.world = build_world()
        cls.order = create_production_order(product=cls.world["product"], target_quantity=10)

    def test_production_payload_round_trip(self):
        payload = build_production_payload(self.order)
        parsed = parse_payload(payload)
        self.assertEqual(parsed["kind"], "PROD")
        self.assertEqual(parsed["production_id"], self.order.production_id)

    def test_a_bare_production_id_is_accepted(self):
        parsed = parse_payload(self.order.production_id.lower())
        self.assertEqual(parsed["production_id"], self.order.production_id)

    def test_package_payload_resolves_back_to_the_production_id(self):
        class FakePacking:
            packing_id = "PACK-0001"
            production_order = self.order

        parsed = parse_payload(build_package_payload(FakePacking(), "CB-001"))
        self.assertEqual(parsed["kind"], "PKG")
        self.assertEqual(parsed["production_id"], self.order.production_id)

    def test_qr_image_is_generated(self):
        uri = qr_data_uri(build_production_payload(self.order))
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertGreater(len(uri), 200)

    def test_scan_endpoint_resolves_a_payload(self):
        user = self.world["users"]["super"]
        self.client.login(username=user.employee_id, password=PASSWORD)
        response = self.client.post(
            "/api/scan/", {"payload": build_production_payload(self.order)},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["order"]["production_id"], self.order.production_id)
