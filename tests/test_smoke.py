"""
Every screen renders against the seeded demonstration data.

This is the regression net for the UI: it seeds the demo plant and then walks
every route in every portal for the role that owns it.
"""
from __future__ import annotations

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

SEED_PASSWORD = "Belrise@2026"

SUPER_ADMIN_ROUTES = [
    "sa_dashboard", "md_products", "md_components", "md_raw_materials", "md_machines",
    "md_processes", "md_operations", "md_bom", "md_routing", "md_customers", "md_suppliers",
    "md_product_create",
    "prod_orders", "prod_create", "prod_enter_id", "prod_active", "prod_queue", "prod_history",
    "q_inspections", "q_defects", "q_ncr", "q_ncr_create", "q_rework", "q_rejection", "q_capa",
    "inv_index", "sa_pdi", "doc_control", "doc_upload", "maint_index", "hr_users",
    "hr_user_create", "reports_index", "workflow_engine", "audit_log", "system_settings",
    "notifications", "global_search",
]

WORKSPACE_ROUTES = [
    "ws_dashboard", "ws_products", "ws_materials", "ws_machines", "ws_processes",
    "ws_operations", "ws_bom", "ws_routing", "ws_enter_id", "ws_active", "ws_queue",
    "ws_count", "ws_history", "ws_quality", "ws_defects", "ws_ncr", "ws_rework",
    "ws_documents", "ws_maintenance", "ws_machine_status", "ws_reports", "ws_profile",
]

PDI_ROUTES = [
    "pdi_dashboard", "pdi_finished_goods", "pdi_orders", "pdi_order_create",
    "pdi_inspection_list", "pdi_approval_list", "packing_orders", "packing_create",
    "dispatch_orders", "dispatch_create", "dispatch_planning_list", "shipment_list",
    "dispatch_history", "pdi_documents", "pdi_quality", "pdi_reports", "pdi_profile",
]


class SeededPortalSmokeTests(TestCase):
    """Roughly 130 screens - every one must return 200."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def login(self, employee_id):
        self.assertTrue(self.client.login(username=employee_id, password=SEED_PASSWORD),
                        f"could not sign in as {employee_id}")

    def assertRenders(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, f"{url} returned {response.status_code}")
        return response

    # -- Super Admin ---------------------------------------------------
    def test_super_admin_screens(self):
        self.login("SA-001")
        for name in SUPER_ADMIN_ROUTES:
            self.assertRenders(reverse(f"portal:{name}"))

    def test_super_admin_tabs_and_detail_screens(self):
        self.login("SA-001")
        for tab in ("flow", "details", "counts", "history", "documents"):
            self.assertRenders(
                reverse("portal:prod_order_detail", args=["PROD-2026-00125"]) + f"?tab={tab}"
            )
        for tab in ("raw", "wip", "fg", "movements", "batches"):
            self.assertRenders(reverse("portal:inv_index") + f"?tab={tab}")
        for tab in ("production", "quality", "inventory", "dispatch", "oee", "cost"):
            self.assertRenders(reverse("portal:reports_index") + f"?tab={tab}")
        for tab in ("requests", "history", "machines"):
            self.assertRenders(reverse("portal:maint_index") + f"?tab={tab}")
        self.assertRenders(reverse("portal:md_product_detail", args=["PRD-006"]))
        self.assertRenders(reverse("portal:doc_detail", args=["SOP-BND-001"]))

    def test_super_admin_dashboard_numbers_come_from_the_database(self):
        from apps.production.models import ProductionOrder

        self.login("SA-001")
        response = self.assertRenders(reverse("portal:sa_dashboard"))
        self.assertContains(response, str(ProductionOrder.objects.count()))
        self.assertContains(response, "Production Overview")
        self.assertContains(response, "System Status")

    # -- Sub Admin workspaces -----------------------------------------
    def test_process_workspaces(self):
        for employee_id, slug in [("BS-001", "bending"), ("PS-001", "pressing"),
                                  ("WS-001", "welding"), ("PT-001", "painting")]:
            self.login(employee_id)
            for name in WORKSPACE_ROUTES:
                self.assertRenders(reverse(f"portal:{name}", kwargs={"process": slug}))
            for tab in ("waiting", "in_progress", "completed"):
                self.assertRenders(
                    reverse("portal:ws_queue", kwargs={"process": slug}) + f"?tab={tab}"
                )

    def test_painting_workspace_has_the_paint_chemicals_master(self):
        self.login("PT-001")
        response = self.assertRenders(
            reverse("portal:ws_chemicals", kwargs={"process": "painting"})
        )
        self.assertContains(response, "Epoxy Primer")
        self.assertContains(response, "Paint / Chemicals")

    def test_welding_workspace_uses_weld_specific_terminology(self):
        self.login("WS-001")
        response = self.assertRenders(
            reverse("portal:ws_defects", kwargs={"process": "welding"})
        )
        self.assertContains(response, "Weld Defects")
        self.assertContains(response, "Porosity")

    def test_bending_workspace_keeps_its_own_labels(self):
        self.login("BS-001")
        response = self.assertRenders(
            reverse("portal:ws_dashboard", kwargs={"process": "bending"})
        )
        self.assertContains(response, "Bending Supervisor")
        self.assertContains(response, "Sub Admin - Bending")
        self.assertContains(response, "Precision Today. A Better Tomorrow.")

    # -- PDI & Dispatch ------------------------------------------------
    def test_pdi_screens(self):
        from apps.dispatch.models import DispatchOrder
        from apps.pdi.models import PackingOrder, PDIOrder

        self.login("PD-001")
        for name in PDI_ROUTES:
            self.assertRenders(reverse(f"portal:{name}"))

        pdi = PDIOrder.objects.first()
        self.assertRenders(reverse("portal:pdi_inspection", args=[pdi.pdi_id]))
        self.assertRenders(reverse("portal:pdi_approval", args=[pdi.pdi_id]))

        packing = PackingOrder.objects.first()
        self.assertRenders(reverse("portal:packing_detail", args=[packing.packing_id]))

        dispatch = DispatchOrder.objects.first()
        self.assertRenders(reverse("portal:dispatch_planning", args=[dispatch.dispatch_id]))
        self.assertRenders(reverse("portal:shipment", args=[dispatch.dispatch_id]))

    # -- Operator ------------------------------------------------------
    def test_operator_screens(self):
        self.login("OP-BND-001")
        pid, part, proc = "PROD-2026-00125", "IA343865", "bending"
        self.assertRenders(reverse("portal:op_dashboard"))
        self.assertRenders(reverse("portal:op_product", args=[pid]))
        self.assertRenders(reverse("portal:op_components", args=[pid]))
        self.assertRenders(reverse("portal:op_operations", args=[pid, part]))
        self.assertRenders(reverse("portal:op_operation", args=[pid, part, proc]))
        self.assertRenders(reverse("portal:op_checksheet", args=[pid, part, proc]))
        self.assertRenders(reverse("portal:op_counter", args=[pid, part, proc]))
        self.assertRenders(reverse("portal:op_success", args=[pid, part, proc]))
        for doc_type in ("DRAWING", "PFD", "PFMEA", "CONTROL_PLAN", "PACKING_STANDARD"):
            self.assertRenders(reverse("portal:op_documents", args=[doc_type]))

    def test_operator_sees_the_cabin_tilt_handle_assembly(self):
        self.login("OP-BND-001")
        response = self.assertRenders(
            reverse("portal:op_product", args=["PROD-2026-00125"])
        )
        self.assertContains(response, "CABIN TILT HANDLE ASSY")
        self.assertContains(response, "IA343874")

        components = self.assertRenders(
            reverse("portal:op_components", args=["PROD-2026-00125"])
        )
        for part in ("IA343865", "IA343873", "IA349458", "IA349459"):
            self.assertContains(components, part)

    # -- Login screens -------------------------------------------------
    def test_login_screens_render_for_anonymous_visitors(self):
        self.assertRenders(reverse("portal:login"))
        self.assertRenders(reverse("portal:op_login"))

    def test_error_pages_render(self):
        from django.template.loader import render_to_string

        for template in ("errors/403.html", "errors/404.html", "errors/500.html"):
            self.assertIn("BELRISE SMART FLOW", render_to_string(template))

    # -- Exports -------------------------------------------------------
    def test_exports_produce_files(self):
        self.login("SA-001")
        for fmt, content_type in [
            ("csv", "text/csv"),
            ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("pdf", "application/pdf"),
        ]:
            response = self.client.get(reverse("portal:prod_history") + f"?export={fmt}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], content_type)
            self.assertIn("attachment;", response["Content-Disposition"])

    def test_export_is_audited(self):
        from apps.audit.models import AuditLog

        self.login("SA-001")
        self.client.get(reverse("portal:audit_log") + "?export=csv")
        self.assertTrue(AuditLog.objects.filter(action="EXPORT").exists())


class SeededDataIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def test_every_production_count_reconciles(self):
        from apps.production.models import ProductionCount

        counts = list(ProductionCount.objects.all())
        self.assertGreater(len(counts), 0)
        for count in counts:
            self.assertTrue(count.is_reconciled, f"{count} does not reconcile")

    def test_the_reference_production_id_exists_with_its_components(self):
        from apps.production.models import ProductionOrder

        order = ProductionOrder.objects.get(production_id="PROD-2026-00125")
        self.assertEqual(order.product.name, "CABIN TILT HANDLE ASSY")
        self.assertEqual(order.product.part_number, "IA343874")
        self.assertEqual(order.target_quantity, 500)
        self.assertEqual(
            sorted(c.component.part_number for c in order.components.all()),
            ["IA343865", "IA343873", "IA349458", "IA349459"],
        )

    def test_seeded_roles_cover_the_specification(self):
        from apps.accounts.models import Role

        # 12 = the 11 original roles plus the Dispatch Sub Admin, which owns the
        # Dispatch process now that it is split out of PDI.
        self.assertEqual(Role.objects.count(), 12)

    def test_seed_is_idempotent(self):
        from apps.production.models import ProductionOrder

        before = ProductionOrder.objects.count()
        call_command("seed_demo", verbosity=0)
        self.assertEqual(ProductionOrder.objects.count(), before)
