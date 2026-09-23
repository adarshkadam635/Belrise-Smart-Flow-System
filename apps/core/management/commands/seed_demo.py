"""
Seed BUDVE SmartFlow with the demonstration data from the reference screens.

    python manage.py seed_demo            # idempotent - safe to re-run
    python manage.py seed_demo --reset    # wipe transactional data first

NOTE: the demonstration figures below are illustrative sample data for the
BUDVE SmartFlow prototype.  They are NOT Belrise Industries' historical
production records.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand, OutputWrapper
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, RoleAssignment, User, UserMachineAssignment, UserProfile
from apps.core.constants import (
    UOM,
    ApprovalStatus,
    DispatchStatus,
    DocumentType,
    MachineStatus,
    MaterialType,
    NCRStatus,
    PackingStatus,
    PDIStatus,
    Priority,
    ProcessCode,
    ProcessStatus,
    ProductionOrderStatus,
    RejectionStatus,
    ReworkStatus,
    RoleCode,
    Severity,
)
from apps.dispatch.models import (
    DispatchHistory,
    DispatchItem,
    DispatchOrder,
    Shipment,
    Transporter,
)
from apps.documents.models import Document
from apps.inventory.models import BatchLot, FinishedGoods, StorageLocation
from apps.maintenance.models import MaintenanceHistory, MaintenanceRequest
from apps.master_data.models import (
    BOM,
    BOMItem,
    ComponentOperation,
    Customer,
    DefectType,
    Machine,
    NCRType,
    Operation,
    OperationStage,
    Process,
    ProcessInstruction,
    Product,
    ProductComponent,
    QualityParameter,
    RawMaterial,
    Routing,
    RoutingStep,
    Standard,
    Supplier,
)
from apps.organizations.models import Department, Organization, Plant, Shift
from apps.production.models import (
    ProductionComponent,
    ProductionCount,
    ProductionHistory,
    ProductionOrder,
    ProductionProcess,
)
from apps.quality.models import (
    NCR,
    Defect,
    Inspection,
    InspectionResult,
    InspectionType,
    Rejection,
    RejectionReason,
    Rework,
)
from apps.workflow.models import StateTransition, Workflow, WorkflowEntity, WorkflowStep

PASSWORD = "Belrise@2026"
TODAY = date(2026, 9, 16)   # replaced at run time with the real date


class Command(BaseCommand):
    help = "Seed BUDVE SmartFlow demonstration data."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true",
                            help="Delete transactional data before seeding.")

    @transaction.atomic
    def handle(self, *args, **options):
        if int(options.get("verbosity", 1)) == 0:
            import io

            self.stdout = OutputWrapper(io.StringIO())

        # Anchor the demonstration data on the real current date so "today's
        # production", machine utilisation and the 6-month trend are populated.
        global TODAY
        TODAY = timezone.localdate()
        random.seed(20260916)
        if options["reset"]:
            self._reset()

        self.stdout.write(self.style.MIGRATE_HEADING("BUDVE SmartFlow - seeding demo data"))
        org, plant, departments, shifts = self._organisation()
        roles = self._roles()
        processes = self._processes(departments)
        customers, suppliers = self._partners()
        machines = self._machines(processes, plant)
        operations = self._operations(processes)
        self._operation_stages(operations)
        # The fixed skeleton the Master Data Admin builds on: Pressing's four
        # operations, Painting's two coating lines and Welding's seven stages.
        call_command("seed_process_catalogue", verbosity=0)
        materials = self._materials(suppliers)
        products = self._products(customers)
        components = self._components(products, processes, operations)
        self._component_operations(components, processes, operations, machines)
        self._bom(products, materials)
        self._routing(products, processes, operations, machines)
        self._quality_master(processes, products, components, operations)
        users = self._users(roles, org, plant, departments, processes, machines, shifts)
        self._workflows(roles)
        locations = self._locations(plant)
        orders = self._production(products, customers, plant, processes, machines, users, shifts)
        self._quality_records(orders, processes, machines, users)
        self._documents(products, processes, components, users)
        self._maintenance(machines, users)
        self._finished_goods_pdi_dispatch(orders, customers, locations, users)
        self._restock(materials, users)

        self.stdout.write(self.style.SUCCESS("\nDemo data seeded."))
        self._print_credentials()

    # ------------------------------------------------------------------
    def _reset(self):
        self.stdout.write("  Resetting transactional data...")
        from apps.pdi.models import (
            PackingOrder,
            PackingPackage,
            PDIApproval,
            PDIInspection,
            PDIInspectionItem,
            PDIOrder,
        )
        for model in (
            DispatchHistory, DispatchItem, Shipment, DispatchOrder,
            PackingPackage, PackingOrder, PDIInspectionItem, PDIInspection,
            PDIApproval, PDIOrder,
            FinishedGoods, BatchLot,
            InspectionResult, Inspection, Defect, Rework, Rejection, NCR,
            ProductionCount, ProductionHistory, ProductionComponent,
            ProductionProcess, ProductionOrder,
            MaintenanceHistory, MaintenanceRequest,
        ):
            model.objects.all().delete()

    # ------------------------------------------------------------------
    def _organisation(self):
        org, _ = Organization.objects.update_or_create(
            code="BELRISE",
            defaults={
                "name": "BELRISE INDUSTRIES",
                "legal_name": "Belrise Industries Limited",
                "city": "Pune", "state": "Maharashtra", "country": "India",
            },
        )
        plant, _ = Plant.objects.update_or_create(
            code="PLANT-01",
            defaults={"organization": org, "name": "Main Plant",
                      "location": "Pune, Maharashtra", "incharge": "Plant Head"},
        )
        departments = {}
        for code, name in [
            ("DEPT-PROD", "Production"),
            ("DEPT-BND", "Production - Bending"),
            ("DEPT-PRS", "Production - Pressing"),
            ("DEPT-WLD", "Production - Welding"),
            ("DEPT-PNT", "Production - Painting"),
            ("DEPT-PDI", "PDI"),
            ("DEPT-DSP", "Dispatch"),
            ("DEPT-QA", "Quality Assurance"),
            ("DEPT-MNT", "Maintenance"),
            ("DEPT-STR", "Stores"),
        ]:
            departments[code], _ = Department.objects.update_or_create(
                code=code, defaults={"plant": plant, "name": name},
            )

        shifts = {}
        for code, name, start, end in [
            ("A", "Shift A", time(6, 0), time(14, 0)),
            ("B", "Shift B", time(14, 0), time(22, 0)),
            ("C", "Shift C", time(22, 0), time(6, 0)),
        ]:
            shifts[code], _ = Shift.objects.update_or_create(
                plant=plant, code=code,
                defaults={"name": name, "start_time": start, "end_time": end},
            )
        self.stdout.write("  Organisation, plant, departments, shifts")
        return org, plant, departments, shifts

    # ------------------------------------------------------------------
    def _roles(self):
        roles = {}
        descriptions = {
            RoleCode.SUPER_ADMIN: "Full system access across every plant and module.",
            RoleCode.MASTER_DATA_ADMIN: "Owns products, components, operations, BOM and routing.",
            RoleCode.BENDING_SUB_ADMIN: "Bending process supervisor.",
            RoleCode.PRESSING_SUB_ADMIN: "Pressing process supervisor.",
            RoleCode.WELDING_SUB_ADMIN: "Welding process supervisor.",
            RoleCode.PAINTING_SUB_ADMIN: "Painting process supervisor.",
            RoleCode.PDI_SUB_ADMIN: "Pre-dispatch inspection supervisor.",
            RoleCode.DISPATCH_SUB_ADMIN: "Packing and dispatch supervisor.",
            RoleCode.MACHINE_USER: "Shop-floor operator executing assigned work.",
            RoleCode.QUALITY_USER: "Inspections, NCR, CAPA and quality gate overrides.",
            RoleCode.MAINTENANCE_USER: "Machine maintenance and breakdown response.",
            RoleCode.MANAGEMENT_USER: "Read-only reporting and analytics.",
        }
        for code, label in RoleCode.choices:
            roles[code], _ = Role.objects.update_or_create(
                code=code,
                defaults={"name": label, "is_system": True,
                          "description": descriptions.get(code, "")},
            )
        self.stdout.write(f"  {len(roles)} roles")
        return roles

    # ------------------------------------------------------------------
    def _processes(self, departments):
        rows = [
            (ProcessCode.BENDING, "Bending", 1, "DEPT-BND",
             "Drive Quality Bending, Build a Better Tomorrow.",
             "Precision Today. A Better Tomorrow.", "#16A34A", False, False),
            (ProcessCode.PRESSING, "Pressing", 2, "DEPT-PRS",
             "Drive Precision Pressing, Power Production.",
             "Precision in Pressing. Progress in Performance.", "#2563EB", False, False),
            (ProcessCode.WELDING, "Welding", 3, "DEPT-WLD",
             "Precision in Welding. Strength in Every Joint.",
             "Strong Connections. Stronger Tomorrow.", "#F59E0B", True, False),
            (ProcessCode.PAINTING, "Painting", 4, "DEPT-PNT",
             "Bringing Colour to Quality. Finishing for a Better Tomorrow.",
             "Finishing Today. A Brighter Tomorrow.", "#0E9F8E", False, True),
            (ProcessCode.PDI, "PDI", 5, "DEPT-PDI",
             "Ensure Quality Dispatch, Deliver Trust.",
             "Delivering Quality. Driving Tomorrow.", "#1D4ED8", False, False),
            (ProcessCode.DISPATCH, "Dispatch", 6, "DEPT-DSP",
             "Pack it Right, Ship it Right.",
             "Delivering Quality. Driving Tomorrow.", "#7C3AED", False, False),
        ]
        processes = {}
        for code, name, seq, dept, greeting, tagline, colour, stages, consumables in rows:
            label = name
            processes[code], _ = Process.objects.update_or_create(
                code=code,
                defaults={
                    "name": name, "sequence": seq,
                    "department": departments.get(dept),
                    "supervisor_title": "Supervisor",
                    "workspace_label": f"Sub Admin - {label}",
                    "greeting_subtitle": greeting,
                    "footer_tagline": tagline,
                    "accent_color": colour,
                    "requires_stages": stages,
                    "tracks_consumables": consumables,
                },
            )
        self.stdout.write("  5 processes")
        return processes

    # ------------------------------------------------------------------
    def _partners(self):
        customers = {}
        for code, name, city in [
            ("CUST-001", "ABC Auto Pvt Ltd", "Pune"),
            ("CUST-002", "XYZ Components", "Nashik"),
            ("CUST-003", "Global Tech", "Indore"),
            ("CUST-004", "Precision Parts", "Aurangabad"),
            ("CUST-005", "Auto Systems", "Chennai"),
            ("CUST-006", "ABC Industries", "Pune"),
        ]:
            customers[code], _ = Customer.objects.update_or_create(
                code=code,
                defaults={"name": name, "city": city,
                          "contact_person": "Purchase Head",
                          "email": f"purchase@{name.split()[0].lower()}.example",
                          "phone": "+91 98765 43210"},
            )
        suppliers = {}
        for code, name in [
            ("SUP-001", "Steel Source India"),
            ("SUP-002", "Coatings & Chemicals Co."),
            ("SUP-003", "Fastener World"),
            ("SUP-004", "WeldGas Supplies"),
        ]:
            suppliers[code], _ = Supplier.objects.update_or_create(
                code=code, defaults={"name": name, "contact_person": "Sales Desk"},
            )
        self.stdout.write(f"  {len(customers)} customers, {len(suppliers)} suppliers")
        return customers, suppliers

    # ------------------------------------------------------------------
    def _machines(self, processes, plant):
        rows = [
            ("BND-001", "Press Brake 100T", "CNC", ProcessCode.BENDING, "Bending Shop", "100 Ton", MachineStatus.RUNNING, date(2026, 9, 1), date(2026, 12, 1)),
            ("BND-002", "Press Brake 200T", "CNC", ProcessCode.BENDING, "Bending Shop", "200 Ton", MachineStatus.RUNNING, date(2026, 8, 5), date(2026, 11, 5)),
            ("BND-003", "Hydraulic Press", "Manual", ProcessCode.BENDING, "Bending Shop", "80 Ton", MachineStatus.IDLE, date(2026, 8, 10), date(2026, 11, 10)),
            ("BND-004", "CNC Tube Bender", "CNC", ProcessCode.BENDING, "Bending Shop", "Ø60 mm", MachineStatus.RUNNING, date(2026, 9, 12), date(2026, 12, 12)),
            ("BND-005", "Sheet Bender", "Manual", ProcessCode.BENDING, "Bending Shop", "60 Ton", MachineStatus.MAINTENANCE, date(2026, 7, 20), date(2026, 10, 20)),
            ("PRS-001", "Press 200T", "Mechanical", ProcessCode.PRESSING, "Press Shop", "200 Ton", MachineStatus.RUNNING, date(2026, 9, 10), date(2026, 12, 10)),
            ("PRS-002", "Press 160T", "Mechanical", ProcessCode.PRESSING, "Press Shop", "160 Ton", MachineStatus.RUNNING, date(2026, 8, 5), date(2026, 11, 5)),
            ("PRS-003", "Press 100T", "Mechanical", ProcessCode.PRESSING, "Press Shop", "100 Ton", MachineStatus.IDLE, date(2026, 8, 12), date(2026, 11, 12)),
            ("PRS-004", "Press 60T", "Mechanical", ProcessCode.PRESSING, "Press Shop", "60 Ton", MachineStatus.RUNNING, date(2026, 9, 1), date(2026, 12, 1)),
            ("PRS-005", "Hydraulic Press 80T", "Hydraulic", ProcessCode.PRESSING, "Press Shop", "80 Ton", MachineStatus.MAINTENANCE, date(2026, 7, 15), date(2026, 10, 15)),
            ("WLD-001", "MIG Welding-01", "MIG", ProcessCode.WELDING, "Welding Shop", "400 A", MachineStatus.RUNNING, date(2026, 9, 8), date(2026, 12, 8)),
            ("WLD-002", "MIG Welding-02", "MIG", ProcessCode.WELDING, "Welding Shop", "400 A", MachineStatus.RUNNING, date(2026, 8, 5), date(2026, 11, 5)),
            ("WLD-003", "Spot Welding-01", "SPOT", ProcessCode.WELDING, "Welding Shop", "35 kVA", MachineStatus.IDLE, date(2026, 8, 18), date(2026, 11, 18)),
            ("WLD-004", "Robotic Welding", "ROBOT", ProcessCode.WELDING, "Welding Shop", "6-axis", MachineStatus.RUNNING, date(2026, 8, 12), date(2026, 11, 12)),
            ("WLD-005", "TIG Welding-01", "TIG", ProcessCode.WELDING, "Welding Shop", "300 A", MachineStatus.MAINTENANCE, date(2026, 7, 25), date(2026, 10, 25)),
            ("PNT-001", "Powder Coating Booth", "Booth", ProcessCode.PAINTING, "Painting Shop", "6 m", MachineStatus.RUNNING, date(2026, 9, 10), date(2026, 12, 10)),
            ("PNT-002", "Spray Booth-1", "Booth", ProcessCode.PAINTING, "Painting Shop", "4 m", MachineStatus.RUNNING, date(2026, 9, 9), date(2026, 12, 9)),
            ("PNT-003", "Spray Booth-2", "Booth", ProcessCode.PAINTING, "Painting Shop", "4 m", MachineStatus.IDLE, date(2026, 8, 20), date(2026, 11, 20)),
            ("PNT-004", "Conveyor Oven", "Oven", ProcessCode.PAINTING, "Painting Shop", "180 °C", MachineStatus.RUNNING, date(2026, 9, 5), date(2026, 12, 5)),
            ("PNT-005", "Air Compressor", "Utility", ProcessCode.PAINTING, "Utility Area", "15 HP", MachineStatus.RUNNING, date(2026, 8, 30), date(2026, 11, 30)),
            ("PDI-001", "CMM Inspection Station", "Metrology", ProcessCode.PDI, "PDI Bay", "-", MachineStatus.RUNNING, date(2026, 9, 1), date(2026, 12, 1)),
            ("PDI-002", "Packing Station-1", "Packing", ProcessCode.PDI, "Packing Bay", "-", MachineStatus.RUNNING, date(2026, 9, 1), date(2026, 12, 1)),
        ]
        machines = {}
        for mid, name, mtype, pcode, location, capacity, status, last, nxt in rows:
            machines[mid], _ = Machine.objects.update_or_create(
                machine_id=mid,
                defaults={
                    "name": name, "machine_type": mtype, "process": processes[pcode],
                    "plant": plant, "location": location, "capacity": capacity,
                    "status": status, "last_maintenance": last, "next_maintenance": nxt,
                    "maintenance_interval_days": 90,
                },
            )
        self.stdout.write(f"  {len(machines)} machines")
        return machines

    # ------------------------------------------------------------------
    def _operations(self, processes):
        rows = [
            ("OP-BND-001", "Sheet Bending", ProcessCode.BENDING, "5.0"),
            ("OP-BND-002", "Angle Bending", ProcessCode.BENDING, "3.0"),
            ("OP-BND-003", "Tube Bending", ProcessCode.BENDING, "7.5"),
            ("OP-BND-004", "Forming", ProcessCode.BENDING, "4.0"),
            ("OP-BND-005", "Hole Bending", ProcessCode.BENDING, "6.0"),
            ("OP-PRE-001", "Blank Pressing", ProcessCode.PRESSING, "2.5"),
            ("OP-PRE-002", "Deep Drawing", ProcessCode.PRESSING, "3.0"),
            ("OP-PRE-003", "Forming", ProcessCode.PRESSING, "4.0"),
            ("OP-PRE-004", "Piercing", ProcessCode.PRESSING, "1.5"),
            ("OP-PRE-005", "Coining", ProcessCode.PRESSING, "2.0"),
            ("OP-WLD-001", "MIG Welding", ProcessCode.WELDING, "4.0"),
            ("OP-WLD-002", "Spot Welding", ProcessCode.WELDING, "3.0"),
            ("OP-WLD-003", "TIG Welding", ProcessCode.WELDING, "5.0"),
            ("OP-WLD-004", "Bracket Welding", ProcessCode.WELDING, "6.0"),
            ("OP-WLD-005", "Assembly Welding", ProcessCode.WELDING, "8.0"),
            ("OP-PNT-001", "Surface Preparation", ProcessCode.PAINTING, "5.0"),
            ("OP-PNT-002", "Primer Application", ProcessCode.PAINTING, "8.0"),
            ("OP-PNT-003", "Top Coat Application", ProcessCode.PAINTING, "10.0"),
            ("OP-PNT-004", "Curing / Baking", ProcessCode.PAINTING, "15.0"),
            ("OP-PNT-005", "Final Inspection", ProcessCode.PAINTING, "5.0"),
            ("OP-PDI-001", "Pre-Dispatch Inspection", ProcessCode.PDI, "10.0"),
            ("OP-PDI-002", "Packing", ProcessCode.PDI, "8.0"),
            ("OP-PDI-003", "Dispatch", ProcessCode.PDI, "5.0"),
        ]
        operations = {}
        for index, (code, name, pcode, std) in enumerate(rows, start=1):
            operations[code], _ = Operation.objects.update_or_create(
                code=code,
                defaults={"name": name, "process": processes[pcode],
                          "standard_time_min": Decimal(std), "sequence": index},
            )
        self.stdout.write(f"  {len(operations)} operations")
        return operations

    def _operation_stages(self, operations):
        """Welding is multi-stage and the sequence is enforced."""
        stages = [
            (1, "Fixture & Tack Welding",
             "Load the assembly into the fixture and tack at the marked points.",
             "WPS-001", "Tacks intact, no gaps"),
            (2, "Main Welding", "Complete the full weld run as per WPS.",
             "WPS-001", "Continuous weld bead, no undercut"),
            (3, "Cleaning & Visual Check",
             "Remove spatter and slag; inspect visually.", "", "Clean weld, no visible cracks"),
            (4, "Final Inspection",
             "Measure weld size and penetration; record on the checksheet.", "",
             "Weld size 5.0 ± 0.5 mm"),
        ]
        operation = operations["OP-WLD-005"]
        for seq, name, instructions, wps, expected in stages:
            OperationStage.objects.update_or_create(
                operation=operation, sequence=seq,
                defaults={"name": name, "instructions": instructions,
                          "wps_reference": wps, "expected_result": expected},
            )
        self.stdout.write("  4 welding stages (sequence enforced)")

    # ------------------------------------------------------------------
    def _materials(self, suppliers):
        rows = [
            ("RM-001", "MS Sheet 2mm", MaterialType.RAW, UOM.KG, 5000, 800, "SUP-001"),
            ("RM-002", "GI Sheet 1.5mm", MaterialType.RAW, UOM.KG, 3200, 600, "SUP-001"),
            ("RM-003", "Welding Wire", MaterialType.CONSUMABLE, UOM.KG, 850, 900, "SUP-004"),
            ("RM-004", "Powder Coating", MaterialType.RAW, UOM.KG, 1200, 300, "SUP-002"),
            ("RM-005", "Bolts M6", MaterialType.CONSUMABLE, UOM.PCS, 10000, 2000, "SUP-003"),
            ("RM-006", "Nut M6", MaterialType.CONSUMABLE, UOM.PCS, 9000, 2000, "SUP-003"),
            ("RM-007", "CO2 Gas", MaterialType.CONSUMABLE, UOM.LTR, 1800, 400, "SUP-004"),
            ("RM-008", "Lubricant", MaterialType.CONSUMABLE, UOM.LTR, 420, 100, "SUP-002"),
            ("RM-009", "Die Set", MaterialType.CONSUMABLE, UOM.PCS, 24, 6, "SUP-001"),
            ("RM-010", "Fasteners", MaterialType.CONSUMABLE, UOM.PCS, 12000, 3000, "SUP-003"),
            ("RM-011", "MS Tube Ø41 x 2.0", MaterialType.RAW, UOM.KG, 2400, 500, "SUP-001"),
            ("CHM-001", "Epoxy Primer", MaterialType.PAINT, UOM.LTR, 500, 100, "SUP-002"),
            ("CHM-002", "PU Top Coat", MaterialType.PAINT, UOM.LTR, 320, 80, "SUP-002"),
            ("CHM-003", "Thinner", MaterialType.THINNER, UOM.LTR, 200, 50, "SUP-002"),
            ("CHM-004", "Hardener", MaterialType.HARDENER, UOM.LTR, 120, 150, "SUP-002"),
            ("CHM-005", "Degreaser", MaterialType.DEGREASER, UOM.LTR, 80, 40, "SUP-002"),
        ]
        materials = {}
        for code, name, mtype, uom, stock, minimum, supplier in rows:
            materials[code], _ = RawMaterial.objects.update_or_create(
                material_code=code,
                defaults={"name": name, "material_type": mtype, "uom": uom,
                          "current_stock": Decimal(stock), "minimum_stock": Decimal(minimum),
                          "supplier": suppliers.get(supplier)},
            )
        self.stdout.write(f"  {len(materials)} materials (incl. paints & chemicals)")
        return materials

    # ------------------------------------------------------------------
    def _products(self, customers):
        rows = [
            ("PRD-001", "MS Cabinet Frame", "Enclosure", "DWG-001", "CUST-006", "", "04", date(2025, 6, 12), 500),
            ("PRD-002", "Control Panel", "Electrical", "DWG-002", "CUST-002", "", "03", date(2025, 8, 2), 300),
            ("PRD-003", "Steel Bracket", "Fabrication", "DWG-003", "CUST-003", "", "06", date(2025, 9, 19), 200),
            ("PRD-004", "Machine Frame", "Structure", "DWG-004", "CUST-004", "", "02", date(2025, 11, 5), 200),
            ("PRD-005", "Support Assembly", "Assembly", "DWG-005", "CUST-005", "", "01", date(2026, 1, 8), 500),
            ("PRD-006", "CABIN TILT HANDLE ASSY", "Assembly", "DWG-IA343874", "CUST-001",
             "IA343874", "C", date(2020, 7, 21), 500),
        ]
        products = {}
        for code, name, category, drawing, customer, part_no, rev, rev_date, target in rows:
            products[code], _ = Product.objects.update_or_create(
                product_code=code,
                defaults={"name": name, "category": category, "drawing_number": drawing,
                          "customer": customers[customer], "part_number": part_no,
                          "revision_number": rev, "revision_date": rev_date,
                          "uom": UOM.NOS, "standard_target_qty": target},
            )
        self.stdout.write(f"  {len(products)} products")
        return products

    def _components(self, products, processes, operations):
        """The CABIN TILT HANDLE ASSY sub-parts from the operator workflow."""
        rows = [
            ("PRD-006", "IA343865", "PIPE", 1, 1, "Ø41 x 2.0 mm, L 500 ± 2",
             "MS (IS 2062)", ProcessCode.BENDING, "OP-BND-003"),
            ("PRD-006", "IA343873", "SUPPORT BKT", 1, 2, "120 x 60 x 3 mm",
             "MS (IS 2062)", ProcessCode.PRESSING, "OP-PRE-002"),
            ("PRD-006", "IA349458", "PLATE 1", 1, 3, "126 x 120 x 4 mm",
             "MS (IS 2062)", ProcessCode.PRESSING, "OP-PRE-001"),
            ("PRD-006", "IA349459", "PLATE 2", 1, 4, "Ø90 x 4 mm",
             "MS (IS 2062)", ProcessCode.PRESSING, "OP-PRE-004"),
            ("PRD-001", "MSC-001", "Frame Panel", 2, 1, "600 x 400 x 2 mm",
             "MS Sheet 2mm", ProcessCode.BENDING, "OP-BND-001"),
            ("PRD-001", "MSC-002", "Frame Door", 1, 2, "600 x 400 x 2 mm",
             "MS Sheet 2mm", ProcessCode.BENDING, "OP-BND-001"),
            ("PRD-002", "CP-001", "Panel Body", 1, 1, "500 x 350 x 1.5 mm",
             "GI Sheet 1.5mm", ProcessCode.PRESSING, "OP-PRE-002"),
            ("PRD-003", "SB-001", "Bracket Arm", 2, 1, "180 x 60 x 3 mm",
             "MS Sheet 2mm", ProcessCode.WELDING, "OP-WLD-002"),
        ]
        components = {}
        for pcode, part_no, name, qty, seq, dims, material, process_code, op_code in rows:
            components[part_no], _ = ProductComponent.objects.update_or_create(
                product=products[pcode], part_number=part_no,
                defaults={"name": name, "quantity_per_assembly": qty, "sequence": seq,
                          "dimensions": dims, "material": material,
                          "primary_process": processes[process_code],
                          "primary_operation": operations[op_code]},
            )
        self.stdout.write(f"  {len(components)} components")
        return components

    def _component_operations(self, components, processes, operations, machines):
        """Operator 'Process Details' screens - driven entirely by master data."""
        pipe_specs = [
            {"label": "Material", "value": "MS (IS 2062)"},
            {"label": "Tube Size", "value": "Ø41 mm"},
            {"label": "Thickness", "value": "2.0 mm"},
            {"label": "Length", "value": "500 ± 2 mm"},
            {"label": "Bend Angle", "value": "90° ± 1°"},
            {"label": "Bend Radius", "value": "R38 (TYP)"},
            {"label": "Surface Finish", "value": "As per drawing"},
        ]
        pipe_instructions = [
            "Verify material identification.",
            "Check tube size and thickness.",
            "Load tube into machine fixture.",
            "Set bending program BND-04.",
            "Ensure bend radius as per drawing (R38).",
            "Check overall dimensions.",
            "Continue production after approval.",
        ]

        definitions = [
            ("IA343865", ProcessCode.BENDING, "OP-BND-003", "BND-001", "DIE-BND-04",
             pipe_specs, pipe_instructions, "Bend angle 90° ± 1°, R38"),
            ("IA343865", ProcessCode.WELDING, "OP-WLD-005", "WLD-001", "FIX-WLD-11",
             [{"label": "Material", "value": "MS (IS 2062)"},
              {"label": "Weld Type", "value": "MIG"},
              {"label": "Weld Size", "value": "5.0 ± 0.5 mm"},
              {"label": "Wire", "value": "ER70S-6 Ø1.2"},
              {"label": "Shielding Gas", "value": "CO2"}],
             ["Load sub-assembly into fixture FIX-WLD-11.",
              "Tack weld at the four marked points.",
              "Complete the main weld run as per WPS-001.",
              "Remove spatter and slag.",
              "Inspect weld size and penetration."],
             "Continuous weld, no porosity"),
            ("IA343865", ProcessCode.PAINTING, "OP-PNT-003", "PNT-002", "-",
             [{"label": "Material", "value": "MS (IS 2062)"},
              {"label": "Coating", "value": "PU Top Coat"},
              {"label": "Coating Thickness", "value": "60 - 80 µm"},
              {"label": "Colour", "value": "As per customer standard"},
              {"label": "Curing", "value": "150 °C / 20 min"}],
             ["Degrease and clean the surface.",
              "Apply epoxy primer evenly.",
              "Apply PU top coat in two passes.",
              "Cure in conveyor oven PNT-004.",
              "Check coating thickness and adhesion."],
             "Coating 60-80 µm, uniform finish"),
            ("IA343873", ProcessCode.PRESSING, "OP-PRE-002", "PRS-002", "DIE-PRS-21",
             [{"label": "Material", "value": "MS (IS 2062)"},
              {"label": "Sheet Size", "value": "120 x 60 mm"},
              {"label": "Thickness", "value": "3.0 mm"},
              {"label": "Draw Depth", "value": "18 ± 0.3 mm"},
              {"label": "Tonnage", "value": "160 Ton"}],
             ["Verify sheet thickness and grade.",
              "Apply lubricant to the blank.",
              "Load the blank into die DIE-PRS-21.",
              "Run the press cycle.",
              "Check draw depth and flatness."],
             "Draw depth within tolerance"),
            ("IA349458", ProcessCode.PRESSING, "OP-PRE-001", "PRS-001", "DIE-PRS-08",
             [{"label": "Material", "value": "MS (IS 2062)"},
              {"label": "Blank Size", "value": "126 x 120 mm"},
              {"label": "Thickness", "value": "4.0 mm"},
              {"label": "Hole Ø", "value": "Ø9 mm"}],
             ["Verify blank dimensions.",
              "Load into die DIE-PRS-08.",
              "Press and check hole position.",
              "Deburr edges."],
             "Hole Ø9 mm, no burrs"),
            ("IA349459", ProcessCode.PRESSING, "OP-PRE-004", "PRS-004", "DIE-PRS-14",
             [{"label": "Material", "value": "MS (IS 2062)"},
              {"label": "Blank Ø", "value": "Ø90 mm"},
              {"label": "Thickness", "value": "4.0 mm"},
              {"label": "Pierce Ø", "value": "Ø9 mm"}],
             ["Verify blank diameter.",
              "Load into die DIE-PRS-14.",
              "Pierce and check concentricity."],
             "Pierce concentric within 0.2 mm"),
        ]

        created = 0
        for part_no, pcode, op_code, machine_id, fixture, specs, instructions, expected in definitions:
            component = components.get(part_no)
            if component is None:
                continue
            co, _ = ComponentOperation.objects.update_or_create(
                component=component, operation=operations[op_code],
                defaults={
                    "process": processes[pcode],
                    "machine": machines.get(machine_id),
                    "fixture_die": fixture,
                    "spec_values": specs,
                    "expected_result": expected,
                    "sequence": processes[pcode].sequence,
                },
            )
            co.instructions.all().delete()
            for index, text in enumerate(instructions, start=1):
                ProcessInstruction.objects.create(
                    component_operation=co, sequence=index, text=text
                )
            created += 1
        self.stdout.write(f"  {created} component operations with process instructions")

    # ------------------------------------------------------------------
    def _bom(self, products, materials):
        boms = {
            "PRD-001": [("RM-001", "4.500"), ("RM-002", "1.200"), ("RM-003", "0.050"),
                        ("RM-004", "0.200"), ("RM-005", "4.000")],
            "PRD-002": [("RM-001", "4.500"), ("RM-002", "1.200"), ("RM-008", "0.050"),
                        ("RM-009", "1.000"), ("RM-010", "8.000")],
            "PRD-003": [("RM-001", "1.200"), ("RM-003", "0.050"), ("RM-007", "0.200"),
                        ("RM-006", "4.000"), ("RM-005", "4.000")],
            "PRD-006": [("RM-011", "2.800"), ("RM-001", "1.600"), ("RM-003", "0.060"),
                        ("CHM-001", "0.150"), ("CHM-002", "0.200"), ("CHM-003", "0.050")],
        }
        for pcode, items in boms.items():
            bom, _ = BOM.objects.update_or_create(
                product=products[pcode], revision="01",
                defaults={"effective_date": date(2026, 1, 1), "is_active": True},
            )
            bom.items.all().delete()
            for index, (mcode, qty) in enumerate(items, start=1):
                BOMItem.objects.create(
                    bom=bom, material=materials[mcode],
                    quantity_per_unit=Decimal(qty), sequence=index,
                )
        self.stdout.write(f"  {len(boms)} BOMs")

    def _routing(self, products, processes, operations, machines):
        routings = {
            "PRD-001": [(1, ProcessCode.BENDING, "OP-BND-001", "BND-001", "5.0"),
                        (2, ProcessCode.PRESSING, "OP-PRE-003", "PRS-001", "4.0"),
                        (3, ProcessCode.WELDING, "OP-WLD-002", "WLD-001", "8.0"),
                        (4, ProcessCode.PAINTING, "OP-PNT-003", "PNT-001", "6.0"),
                        (5, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
            "PRD-002": [(1, ProcessCode.BENDING, "OP-BND-002", "BND-001", "3.0"),
                        (2, ProcessCode.PRESSING, "OP-PRE-002", "PRS-002", "4.0"),
                        (3, ProcessCode.WELDING, "OP-WLD-002", "WLD-001", "5.0"),
                        (4, ProcessCode.PAINTING, "OP-PNT-003", "PNT-001", "6.0"),
                        (5, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
            "PRD-003": [(1, ProcessCode.BENDING, "OP-BND-001", "BND-001", "3.0"),
                        (2, ProcessCode.PRESSING, "OP-PRE-003", "PRS-002", "4.0"),
                        (3, ProcessCode.WELDING, "OP-WLD-002", "WLD-003", "6.0"),
                        (4, ProcessCode.PAINTING, "OP-PNT-003", "PNT-001", "5.0"),
                        (5, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
            "PRD-004": [(1, ProcessCode.BENDING, "OP-BND-001", "BND-002", "4.0"),
                        (2, ProcessCode.WELDING, "OP-WLD-005", "WLD-004", "9.0"),
                        (3, ProcessCode.PAINTING, "OP-PNT-003", "PNT-001", "7.0"),
                        (4, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
            "PRD-005": [(1, ProcessCode.PRESSING, "OP-PRE-001", "PRS-004", "2.5"),
                        (2, ProcessCode.WELDING, "OP-WLD-005", "WLD-002", "8.0"),
                        (3, ProcessCode.PAINTING, "OP-PNT-003", "PNT-002", "6.0"),
                        (4, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
            "PRD-006": [(1, ProcessCode.BENDING, "OP-BND-003", "BND-001", "7.5"),
                        (2, ProcessCode.PRESSING, "OP-PRE-002", "PRS-002", "3.0"),
                        (3, ProcessCode.WELDING, "OP-WLD-005", "WLD-001", "8.0"),
                        (4, ProcessCode.PAINTING, "OP-PNT-003", "PNT-002", "10.0"),
                        (5, ProcessCode.PDI, "OP-PDI-001", "PDI-001", "10.0")],
        }
        for pcode, steps in routings.items():
            routing, _ = Routing.objects.update_or_create(
                product=products[pcode], revision="01",
                defaults={"effective_date": date(2026, 1, 1), "is_active": True},
            )
            routing.steps.all().delete()
            for step_no, process_code, op_code, machine_id, std in steps:
                RoutingStep.objects.create(
                    routing=routing, step_no=step_no, process=processes[process_code],
                    operation=operations[op_code], machine=machines.get(machine_id),
                    standard_time_min=Decimal(std), is_required=True,
                    quality_gate=process_code != ProcessCode.PDI,
                )
        self.stdout.write(f"  {len(routings)} routings")

    # ------------------------------------------------------------------
    def _quality_master(self, processes, products, components, operations):
        process_params = {
            ProcessCode.BENDING: [
                ("Dimension (mm)", "100 ± 2", "98", "102", "mm"),
                ("Angle (°)", "90 ± 1", "89", "91", "°"),
                ("Surface Finish (Ra)", "≤ 3.2", None, "3.2", "Ra"),
                ("Visual", "No Crack", None, None, ""),
            ],
            ProcessCode.PRESSING: [
                ("Dimension (mm)", "50 ± 0.5", "49.5", "50.5", "mm"),
                ("Hole Dia. (mm)", "10 ± 0.2", "9.8", "10.2", "mm"),
                ("Surface Finish (Ra)", "≤ 3.2", None, "3.2", "Ra"),
                ("Visual", "No Crack", None, None, ""),
                ("Flatness", "≤ 0.3", None, "0.3", "mm"),
            ],
            ProcessCode.WELDING: [
                ("Weld Size", "5.0 ± 0.5", "4.5", "5.5", "mm"),
                ("Weld Penetration", "Full Penetration", None, None, ""),
                ("Surface Finish", "Ra ≤ 3.2", None, "3.2", "Ra"),
                ("Visual", "No Crack", None, None, ""),
                ("Spatter", "≤ 1.0", None, "1.0", "mm"),
            ],
            ProcessCode.PAINTING: [
                ("Coating Thickness", "60 - 80 µm", "60", "80", "µm"),
                ("Colour Match", "ΔE ≤ 1.0", None, "1.0", "ΔE"),
                ("Surface Finish", "No Defects", None, None, ""),
                ("Adhesion (Cross Cut)", "≥ 4B", None, None, ""),
                ("Visual Appearance", "Uniform", None, None, ""),
            ],
            ProcessCode.PDI: [
                ("Dimension", "500 ± 2 mm", "498", "502", "mm"),
                ("Surface Finish", "Ra ≤ 3.2", None, "3.2", "Ra"),
                ("Paint Quality", "No Defects", None, None, ""),
                ("Function Test", "As per spec", None, None, ""),
                ("Visual Inspection", "No Damage", None, None, ""),
            ],
        }
        created = 0
        for pcode, rows in process_params.items():
            for index, (name, spec, low, high, uom) in enumerate(rows, start=1):
                QualityParameter.objects.update_or_create(
                    process=processes[pcode], product=None, component=None, operation=None,
                    name=name,
                    defaults={"specification": spec, "sequence": index, "uom": uom,
                              "lower_limit": Decimal(low) if low else None,
                              "upper_limit": Decimal(high) if high else None},
                )
                created += 1

        checksheet = [
            ("Pipe Diameter", "Ø41 mm", "40.6", "41.4", "mm"),
            ("Pipe Thickness", "2.0 mm", "1.8", "2.2", "mm"),
            ("Overall Height", "126 mm", "125", "127", "mm"),
            ("Overall Width", "120 mm", "119", "121", "mm"),
            ("Bend Radius", "R38 mm", "37", "39", "mm"),
            ("Base Plate Hole Ø", "Ø9 mm", "8.8", "9.2", "mm"),
            ("Surface Finish", "As per drawing", None, None, ""),
        ]
        pipe = components.get("IA343865")
        if pipe:
            for index, (name, spec, low, high, uom) in enumerate(checksheet, start=1):
                QualityParameter.objects.update_or_create(
                    component=pipe, operation=operations["OP-BND-003"], name=name,
                    defaults={"specification": spec, "sequence": index, "uom": uom,
                              "is_checksheet": True, "is_critical": index <= 3,
                              "process": processes[ProcessCode.BENDING],
                              "lower_limit": Decimal(low) if low else None,
                              "upper_limit": Decimal(high) if high else None},
                )
                created += 1

        defects = [
            ("WD-001", "Porosity", ProcessCode.WELDING, "Welding", Severity.MAJOR),
            ("WD-002", "Crack", ProcessCode.WELDING, "Welding", Severity.CRITICAL),
            ("WD-003", "Incomplete Fusion", ProcessCode.WELDING, "Welding", Severity.MAJOR),
            ("WD-004", "Excess Spatter", ProcessCode.WELDING, "Welding", Severity.MINOR),
            ("WD-005", "Undercut", ProcessCode.WELDING, "Welding", Severity.MAJOR),
            ("WD-006", "Weld Size Out of Spec", ProcessCode.WELDING, "Welding", Severity.MAJOR),
            ("PD-001", "Paint Run", ProcessCode.PAINTING, "Surface", Severity.MAJOR),
            ("PD-002", "Orange Peel", ProcessCode.PAINTING, "Surface", Severity.MINOR),
            ("PD-003", "Dust Particles", ProcessCode.PAINTING, "Surface", Severity.MINOR),
            ("PD-004", "Poor Adhesion", ProcessCode.PAINTING, "Adhesion", Severity.MAJOR),
            ("PD-005", "Colour Mismatch", ProcessCode.PAINTING, "Appearance", Severity.MAJOR),
            ("BD-001", "Wrong Angle", ProcessCode.BENDING, "Dimension", Severity.MAJOR),
            ("BD-002", "Wrong Radius", ProcessCode.BENDING, "Dimension", Severity.MAJOR),
            ("BD-003", "Dimension Out of Spec", ProcessCode.BENDING, "Dimension", Severity.MAJOR),
            ("BD-004", "Surface Crack", ProcessCode.BENDING, "Surface", Severity.CRITICAL),
            ("PR-001", "Wrong Size", ProcessCode.PRESSING, "Dimension", Severity.MAJOR),
            ("PR-002", "Surface Crack", ProcessCode.PRESSING, "Surface", Severity.CRITICAL),
            ("PR-003", "Die Mark", ProcessCode.PRESSING, "Surface", Severity.MINOR),
            ("PR-004", "Deformation", ProcessCode.PRESSING, "Dimension", Severity.MAJOR),
        ]
        for code, name, pcode, category, severity in defects:
            DefectType.objects.update_or_create(
                code=code,
                defaults={"name": name, "process": processes[pcode],
                          "category": category, "severity": severity},
            )

        for code, name in [
            ("NCR-DIM", "Dimensional Non-Conformance"),
            ("NCR-SURF", "Surface Non-Conformance"),
            ("NCR-WELD", "Weld Non-Conformance"),
            ("NCR-PAINT", "Paint Non-Conformance"),
            ("NCR-DOC", "Documentation Non-Conformance"),
        ]:
            NCRType.objects.update_or_create(code=code, defaults={"name": name})

        for code, name in [
            ("REJ-DIM", "Dimension out of specification"),
            ("REJ-CRACK", "Crack / material failure"),
            ("REJ-SURF", "Surface finish not acceptable"),
            ("REJ-PAINT", "Paint defect beyond rework"),
            ("REJ-WELD", "Weld defect beyond rework"),
            ("REJ-CUST", "Customer rejection"),
        ]:
            RejectionReason.objects.update_or_create(
                code=code, defaults={"name": name, "requires_approval": True},
            )

        for code, name, body in [
            ("IS-2062", "Hot Rolled Medium and High Tensile Structural Steel", "BIS"),
            ("ISO-9001", "Quality Management Systems", "ISO"),
            ("IATF-16949", "Automotive Quality Management System", "IATF"),
            ("ISO-3834", "Quality Requirements for Fusion Welding", "ISO"),
        ]:
            Standard.objects.update_or_create(
                code=code, defaults={"name": name, "issuing_body": body, "revision": "2015",
                                     "approval_status": ApprovalStatus.APPROVED},
            )
        self.stdout.write(f"  {created} quality parameters, {len(defects)} defect types, "
                          f"rejection reasons and standards")

    # ------------------------------------------------------------------
    def _users(self, roles, org, plant, departments, processes, machines, shifts):
        rows = [
            ("SA-001", "Super", "Admin", "superadmin@belrise.com", RoleCode.SUPER_ADMIN,
             "DEPT-PROD", None, None, "A", "System Administrator", True),
            ("MD-001", "Master Data", "Admin", "masterdata@belrise.com", RoleCode.MASTER_DATA_ADMIN,
             "DEPT-PROD", None, None, "A", "Master Data Administrator", False),
            ("BS-001", "Bending", "Supervisor", "bending@belrise.com", RoleCode.BENDING_SUB_ADMIN,
             "DEPT-BND", ProcessCode.BENDING, "BND-001", "A", "Bending Supervisor", False),
            ("PS-001", "Pressing", "Supervisor", "pressing@belrise.com", RoleCode.PRESSING_SUB_ADMIN,
             "DEPT-PRS", ProcessCode.PRESSING, "PRS-002", "A", "Pressing Supervisor", False),
            ("WS-001", "Welding", "Supervisor", "welding@belrise.com", RoleCode.WELDING_SUB_ADMIN,
             "DEPT-WLD", ProcessCode.WELDING, "WLD-001", "A", "Welding Supervisor", False),
            ("PT-001", "Painting", "Supervisor", "painting@belrise.com", RoleCode.PAINTING_SUB_ADMIN,
             "DEPT-PNT", ProcessCode.PAINTING, "PNT-002", "A", "Painting Supervisor", False),
            ("PD-001", "PDI", "Supervisor", "pdi@belrise.com", RoleCode.PDI_SUB_ADMIN,
             "DEPT-PDI", ProcessCode.PDI, "PDI-001", "A", "PDI Supervisor", False),
            ("QA-001", "Amit", "Verma", "quality@belrise.com", RoleCode.QUALITY_USER,
             "DEPT-QA", None, None, "A", "Quality Inspector", False),
            ("MT-001", "Maintenance", "Technician", "maintenance@belrise.com",
             RoleCode.MAINTENANCE_USER, "DEPT-MNT", None, None, "B", "Maintenance Technician", False),
            ("MG-001", "Management", "User", "management@belrise.com", RoleCode.MANAGEMENT_USER,
             "DEPT-PROD", None, None, "A", "Plant Head", False),
            ("OP-BND-001", "Rahul", "Sharma", "rahul.sharma@belrise.com", RoleCode.MACHINE_USER,
             "DEPT-BND", ProcessCode.BENDING, "BND-001", "A", "Machine Operator", False),
            ("OP-BND-002", "Ramesh", "Singh", "ramesh.singh@belrise.com", RoleCode.MACHINE_USER,
             "DEPT-BND", ProcessCode.BENDING, "BND-002", "A", "Machine Operator", False),
            ("OP-PRS-001", "Suresh", "Patil", "suresh.patil@belrise.com", RoleCode.MACHINE_USER,
             "DEPT-PRS", ProcessCode.PRESSING, "PRS-002", "A", "Machine Operator", False),
            ("OP-WLD-001", "Sunil", "Pawar", "sunil.pawar@belrise.com", RoleCode.MACHINE_USER,
             "DEPT-WLD", ProcessCode.WELDING, "WLD-001", "B", "Welder", False),
            ("OP-PNT-001", "Rajesh", "Kumar", "rajesh.kumar@belrise.com", RoleCode.MACHINE_USER,
             "DEPT-PNT", ProcessCode.PAINTING, "PNT-002", "A", "Paint Operator", False),
        ]
        users = {}
        for (employee_id, first, last, email, role_code, dept, process_code,
             machine_id, shift_code, designation, is_super) in rows:
            user, _ = User.objects.get_or_create(
                employee_id=employee_id,
                defaults={"first_name": first, "last_name": last, "email": email,
                          "phone": "+91 98765 43210"},
            )
            user.first_name, user.last_name, user.email = first, last, email
            user.is_staff = is_super
            user.is_superuser = is_super
            user.is_active = True
            user.set_password(PASSWORD)
            user.must_change_password = False
            user.save()

            RoleAssignment.objects.get_or_create(
                user=user, role=roles[role_code], defaults={"is_primary": True}
            )
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.organization = org
            profile.plant = plant
            profile.department = departments.get(dept)
            profile.process = processes.get(process_code) if process_code else None
            profile.machine = machines.get(machine_id) if machine_id else None
            profile.shift = shifts.get(shift_code)
            profile.designation = designation
            profile.save()
            if machine_id:
                UserMachineAssignment.objects.get_or_create(
                    user=user, machine=machines[machine_id]
                )
            users[employee_id] = user
        self.stdout.write(f"  {len(users)} users")
        return users

    # ------------------------------------------------------------------
    def _workflows(self, roles):
        edges = [
            ("CREATED", "APPROVED"), ("CREATED", "QUEUED"), ("CREATED", "IN_PROGRESS"),
            ("APPROVED", "QUEUED"), ("APPROVED", "IN_PROGRESS"),
            ("QUEUED", "IN_PROGRESS"), ("QUEUED", "PAUSED"),
            ("IN_PROGRESS", "PAUSED"), ("IN_PROGRESS", "QC_HOLD"),
            ("IN_PROGRESS", "COMPLETED"), ("IN_PROGRESS", "REWORK"),
            ("IN_PROGRESS", "REJECTED"),
            ("PAUSED", "IN_PROGRESS"), ("QC_HOLD", "IN_PROGRESS"),
            ("QC_HOLD", "REWORK"), ("QC_HOLD", "REJECTED"),
            ("REWORK", "IN_PROGRESS"), ("REWORK", "COMPLETED"),
            ("COMPLETED", "PDI"), ("PDI", "PACKED"), ("PACKED", "DISPATCHED"),
            ("DISPATCHED", "CLOSED"), ("COMPLETED", "CLOSED"), ("REJECTED", "CLOSED"),
            ("PDI", "DISPATCHED"), ("COMPLETED", "DISPATCHED"),
        ]
        for src, dst in edges:
            StateTransition.objects.update_or_create(
                entity=WorkflowEntity.PRODUCTION_ORDER, from_status=src, to_status=dst,
                defaults={"requires_quality_pass": dst in {"COMPLETED", "PDI"}},
            )

        workflows = [
            ("WF-DOC", "Document Approval", WorkflowEntity.DOCUMENT,
             [("Prepared", RoleCode.MASTER_DATA_ADMIN), ("Reviewed", RoleCode.QUALITY_USER),
              ("Approved", RoleCode.SUPER_ADMIN)]),
            ("WF-NCR", "NCR Approval", WorkflowEntity.NCR,
             [("Raised", RoleCode.QUALITY_USER), ("Investigated", RoleCode.QUALITY_USER),
              ("Closed", RoleCode.SUPER_ADMIN)]),
            ("WF-PDI", "PDI Approval", WorkflowEntity.PDI,
             [("Inspection Completed", RoleCode.QUALITY_USER),
              ("PDI Review", RoleCode.PDI_SUB_ADMIN),
              ("PDI Approved", RoleCode.PDI_SUB_ADMIN),
              ("Ready for Packing", RoleCode.PDI_SUB_ADMIN)]),
            ("WF-PROD", "Production Approval", WorkflowEntity.PRODUCTION_ORDER,
             [("Created", RoleCode.MASTER_DATA_ADMIN), ("Approved", RoleCode.SUPER_ADMIN)]),
            ("WF-MD", "Master Data Approval", WorkflowEntity.MASTER_DATA,
             [("Submitted", RoleCode.MASTER_DATA_ADMIN), ("Approved", RoleCode.SUPER_ADMIN)]),
        ]
        for code, name, entity, steps in workflows:
            workflow, _ = Workflow.objects.update_or_create(
                code=code, defaults={"name": name, "entity": entity},
            )
            workflow.steps.all().delete()
            for index, (step_name, role_code) in enumerate(steps, start=1):
                WorkflowStep.objects.create(
                    workflow=workflow, sequence=index, name=step_name,
                    approver_role=roles.get(role_code),
                )
        self.stdout.write(f"  {len(edges)} state transitions, {len(workflows)} workflows")

    def _locations(self, plant):
        locations = {}
        for code, name, category in [
            ("FG-01", "Finished Goods Rack 1", "FINISHED_GOODS"),
            ("FG-02", "Finished Goods Rack 2", "FINISHED_GOODS"),
            ("FG-03", "Finished Goods Rack 3", "FINISHED_GOODS"),
            ("RM-STORE", "Raw Material Store", "RAW_MATERIAL"),
            ("WIP-01", "WIP Staging", "WIP"),
        ]:
            locations[code], _ = StorageLocation.objects.update_or_create(
                code=code, defaults={"name": name, "category": category, "plant": plant},
            )
        return locations

    # ------------------------------------------------------------------
    def _production(self, products, customers, plant, processes, machines, users, shifts):
        """
        Production orders from the reference screens.

        PROD-2026-00125 is the CABIN TILT HANDLE ASSY example carried through
        the whole operator workflow (spec sections 9, 59 and 67).
        """
        from apps.production.services import create_production_order

        year = TODAY.year
        # Six months of completed history, then the current reference orders.
        definitions = [
            (f"PROD-{year}-00112", "PRD-001", "CUST-006", 420,
             TODAY - timedelta(days=150), Priority.MEDIUM, 5),
            (f"PROD-{year}-00113", "PRD-002", "CUST-002", 260,
             TODAY - timedelta(days=125), Priority.MEDIUM, 5),
            (f"PROD-{year}-00114", "PRD-003", "CUST-003", 310,
             TODAY - timedelta(days=100), Priority.HIGH, 5),
            (f"PROD-{year}-00115", "PRD-005", "CUST-005", 480,
             TODAY - timedelta(days=72), Priority.MEDIUM, 4),
            (f"PROD-{year}-00116", "PRD-004", "CUST-004", 220,
             TODAY - timedelta(days=45), Priority.LOW, 4),
            (f"PROD-{year}-00117", "PRD-001", "CUST-006", 360,
             TODAY - timedelta(days=20), Priority.MEDIUM, 5),
            ("PROD-2026-00118", "PRD-001", "CUST-006", 300, date(2026, 8, 20), Priority.MEDIUM, 5),
            ("PROD-2026-00119", "PRD-002", "CUST-002", 250, date(2026, 8, 28), Priority.MEDIUM, 5),
            ("PROD-2026-00120", "PRD-001", "CUST-006", 400, date(2026, 9, 2), Priority.HIGH, 5),
            ("PROD-2026-00121", "PRD-005", "CUST-005", 500, date(2026, 9, 8), Priority.MEDIUM, 4),
            ("PROD-2026-00122", "PRD-004", "CUST-004", 200, date(2026, 9, 12), Priority.LOW, 4),
            ("PROD-2026-00123", "PRD-003", "CUST-003", 200, date(2026, 9, 14), Priority.MEDIUM, 4),
            ("PROD-2026-00124", "PRD-002", "CUST-002", 300, date(2026, 9, 15), Priority.MEDIUM, 4),
            ("PROD-2026-00125", "PRD-006", "CUST-001", 500, date(2026, 9, 18), Priority.HIGH, 2),
            ("PROD-2026-00126", "PRD-002", "CUST-002", 300, date(2026, 9, 22), Priority.MEDIUM, 0),
            ("PROD-2026-00127", "PRD-003", "CUST-003", 200, date(2026, 9, 24), Priority.MEDIUM, 0),
            ("PROD-2026-00128", "PRD-001", "CUST-006", 150, date(2026, 9, 26), Priority.LOW, 0),
            # One order parked in progress at each production process, so every
            # workspace dashboard has live WIP and today's output.
            (f"PROD-{year}-00129", "PRD-006", "CUST-001", 240,
             TODAY + timedelta(days=6), Priority.HIGH, 0),
            (f"PROD-{year}-00130", "PRD-002", "CUST-002", 260,
             TODAY + timedelta(days=7), Priority.MEDIUM, 1),
            (f"PROD-{year}-00131", "PRD-003", "CUST-003", 180,
             TODAY + timedelta(days=8), Priority.MEDIUM, 2),
            (f"PROD-{year}-00132", "PRD-001", "CUST-006", 320,
             TODAY + timedelta(days=9), Priority.HIGH, 3),
        ]
        live_orders = {f"PROD-{year}-00129", f"PROD-{year}-00130",
                       f"PROD-{year}-00131", f"PROD-{year}-00132"}

        admin = users["SA-001"]
        orders = {}
        for pid, product_code, customer_code, target, due, priority, completed_steps in definitions:
            existing = ProductionOrder.objects.filter(production_id=pid).first()
            if existing:
                orders[pid] = existing
                continue
            order = create_production_order(
                product=products[product_code],
                target_quantity=target,
                customer=customers[customer_code],
                plant=plant,
                due_date=due,
                priority=priority,
                production_id=pid,
                batch_lot=f"LOT-{pid[-3:]}",
                actor=admin,
            )
            orders[pid] = order
            if due and due < TODAY:
                # Backdate creation so the six-month trend buckets correctly.
                ProductionOrder.objects.filter(pk=order.pk).update(
                    created_at=timezone.make_aware(
                        datetime.combine(due - timedelta(days=21), time(8, 0))
                    )
                )
                order.refresh_from_db()
            self._advance(order, completed_steps, processes, machines, users, shifts, target)
            if pid in live_orders:
                self._todays_shift(order, completed_steps, machines, users, shifts)

        self.stdout.write(f"  {len(orders)} production orders with counts and history")
        return orders

    def _advance(self, order, completed_steps, processes, machines, users, shifts, target):
        """Post realistic counts for the first ``completed_steps`` routing steps."""
        from apps.production.services import submit_production_count

        operator_by_process = {
            ProcessCode.BENDING: users["OP-BND-002"],
            ProcessCode.PRESSING: users["OP-PRS-001"],
            ProcessCode.WELDING: users["OP-WLD-001"],
            ProcessCode.PAINTING: users["OP-PNT-001"],
            ProcessCode.PDI: users["PD-001"],
        }

        steps = list(order.ordered_processes)
        carry = target
        for index, pp in enumerate(steps):
            if index >= completed_steps:
                pp.status = (ProcessStatus.IN_PROGRESS if index == completed_steps
                             and completed_steps else ProcessStatus.WAITING)
                pp.pending_quantity = carry
                if pp.status == ProcessStatus.IN_PROGRESS:
                    pp.started_at = timezone.now()
                pp.save()
                break

            reject = max(int(carry * random.uniform(0.01, 0.025)), 0)
            rework = max(int(carry * random.uniform(0.005, 0.015)), 0)
            pending = 0
            good = carry - reject - rework - pending

            anchor = order.due_date or TODAY
            count_date = min(anchor - timedelta(days=(len(steps) - index) * 2), TODAY)
            # Keep the most recent order's last step on today so the dashboards
            # always show "today's production".
            if order.due_date and order.due_date >= TODAY and index == completed_steps - 1:
                count_date = TODAY
            submit_production_count(
                production_process=pp,
                input_quantity=carry,
                good_quantity=good,
                rework_quantity=rework,
                reject_quantity=reject,
                pending_quantity=pending,
                machine=pp.machine or machines.get("BND-001"),
                operator=operator_by_process.get(pp.process.code),
                shift=shifts["A"],
                count_date=count_date,
                start_time=time(9, 0),
                end_time=time(16, 30),
                paint_batch=(f"PB-2026-{random.randint(10, 18):03d}"
                             if pp.process.tracks_consumables else ""),
                consumables=({"Primer": 72, "Top Coat": 60, "Thinner": 18, "Hardener": 12}
                             if pp.process.tracks_consumables else {}),
                remarks=f"{pp.process.name} completed as per plan.",
                actor=operator_by_process.get(pp.process.code),
            )

            self._inspection(order, pp, users["QA-001"], count_date)

            pp.refresh_from_db()
            pp.status = ProcessStatus.COMPLETED
            pp.completed_at = timezone.now()
            pp.save()
            ProductionHistory.objects.create(
                production_order=order, process=pp.process,
                from_status=ProcessStatus.IN_PROGRESS, to_status=ProcessStatus.COMPLETED,
                note=f"{pp.process.name} completed", actor=users["SA-001"],
            )
            carry = good

        order.refresh_from_db()
        if completed_steps >= len(steps):
            order.status = ProductionOrderStatus.COMPLETED
            order.completed_date = TODAY
            order.current_process = steps[-1].process if steps else None
        elif completed_steps > 0:
            order.status = ProductionOrderStatus.IN_PROGRESS
            order.current_process = steps[completed_steps].process
        else:
            order.status = ProductionOrderStatus.QUEUED
        order.save()

    def _todays_shift(self, order, step_index, machines, users, shifts):
        """
        Post a part-finished count dated today on the order's current step.

        This is what gives every workspace a live "Today's Production", WIP and
        - for Painting - today's paint consumption.
        """
        from apps.production.services import submit_production_count

        steps = list(order.ordered_processes)
        if step_index >= len(steps):
            return
        pp = steps[step_index]
        if pp.process.code == ProcessCode.PDI:
            return

        operator_by_process = {
            ProcessCode.BENDING: users["OP-BND-001"],
            ProcessCode.PRESSING: users["OP-PRS-001"],
            ProcessCode.WELDING: users["OP-WLD-001"],
            ProcessCode.PAINTING: users["OP-PNT-001"],
        }

        carry = pp.input_quantity or order.target_quantity
        good = int(carry * 0.62)
        rework = max(int(carry * 0.01), 1)
        reject = max(int(carry * 0.015), 1)
        pending = carry - good - rework - reject

        submit_production_count(
            production_process=pp,
            input_quantity=carry, good_quantity=good,
            rework_quantity=rework, reject_quantity=reject, pending_quantity=pending,
            machine=pp.machine, operator=operator_by_process.get(pp.process.code),
            shift=shifts["A"], count_date=TODAY,
            start_time=time(6, 0), end_time=time(14, 0),
            paint_batch=(f"PB-{TODAY.year}-{random.randint(10, 18):03d}"
                         if pp.process.tracks_consumables else ""),
            consumables=({"Primer": 85, "Top Coat": 62, "Thinner": 28, "Hardener": 16}
                         if pp.process.tracks_consumables else {}),
            remarks=f"{pp.process.name} in progress - shift A.",
            actor=operator_by_process.get(pp.process.code),
        )
        pp.refresh_from_db()
        pp.status = ProcessStatus.IN_PROGRESS
        pp.started_at = timezone.now()
        pp.save(update_fields=["status", "started_at", "updated_at"])

        ProductionOrder.objects.filter(pk=order.pk).update(
            status=ProductionOrderStatus.IN_PROGRESS, current_process=pp.process
        )

    def _inspection(self, order, pp, inspector, when):
        """An in-process inspection per completed step (so quality gates pass)."""
        from apps.quality.services import submit_inspection

        parameters = QualityParameter.objects.filter(
            process=pp.process, component__isnull=True, product__isnull=True,
            is_checksheet=False,
        ).order_by("sequence")
        if not parameters:
            return
        rows = []
        for param in parameters:
            if param.lower_limit is not None and param.upper_limit is not None:
                actual = (param.lower_limit + param.upper_limit) / 2
                value = f"{actual:.2f}"
            elif param.upper_limit is not None:
                value = f"{param.upper_limit * Decimal('0.9'):.2f}"
            else:
                value = "OK"
            rows.append({
                "parameter_id": param.pk, "parameter_name": param.name,
                "specification": param.specification,
                "lower_limit": param.lower_limit, "upper_limit": param.upper_limit,
                "actual_value": value, "sequence": param.sequence,
            })
        inspection = submit_inspection(
            production_order=order, production_process=pp, process=pp.process,
            rows=rows, inspector=inspector,
            inspection_type=(InspectionType.PDI if pp.process.code == ProcessCode.PDI
                             else InspectionType.IN_PROCESS),
            sample_size=10, accepted_quantity=10, rejected_quantity=0,
            remarks="All parameters within specification.",
        )
        Inspection.objects.filter(pk=inspection.pk).update(inspection_date=when)

    # ------------------------------------------------------------------
    def _quality_records(self, orders, processes, machines, users):
        from apps.quality.services import create_ncr, create_rejection, create_rework

        ncr_rows = [
            ("PROD-2026-00123", ProcessCode.BENDING, "Dimension out of spec", 10,
             Severity.MAJOR, NCRStatus.OPEN, "BD-003"),
            ("PROD-2026-00121", ProcessCode.BENDING, "Surface crack", 5,
             Severity.CRITICAL, NCRStatus.IN_PROGRESS, "BD-004"),
            ("PROD-2026-00118", ProcessCode.BENDING, "Wrong bend angle", 8,
             Severity.MAJOR, NCRStatus.CLOSED, "BD-001"),
            ("PROD-2026-00123", ProcessCode.PRESSING, "Dimension out of spec", 10,
             Severity.MAJOR, NCRStatus.OPEN, "PR-001"),
            ("PROD-2026-00121", ProcessCode.PRESSING, "Surface crack", 5,
             Severity.CRITICAL, NCRStatus.IN_PROGRESS, "PR-002"),
            ("PROD-2026-00118", ProcessCode.PRESSING, "Die mark", 8,
             Severity.MINOR, NCRStatus.CLOSED, "PR-003"),
            ("PROD-2026-00125", ProcessCode.WELDING, "Porosity in weld", 10,
             Severity.MAJOR, NCRStatus.OPEN, "WD-001"),
            ("PROD-2026-00124", ProcessCode.WELDING, "Crack observed", 5,
             Severity.CRITICAL, NCRStatus.IN_PROGRESS, "WD-002"),
            ("PROD-2026-00122", ProcessCode.WELDING, "Incomplete fusion", 8,
             Severity.MAJOR, NCRStatus.CLOSED, "WD-003"),
            ("PROD-2026-00125", ProcessCode.PAINTING, "Paint peel off", 10,
             Severity.MAJOR, NCRStatus.OPEN, "PD-004"),
            ("PROD-2026-00124", ProcessCode.PAINTING, "Colour mismatch", 5,
             Severity.MAJOR, NCRStatus.IN_PROGRESS, "PD-005"),
            ("PROD-2026-00120", ProcessCode.PAINTING, "Contamination", 8,
             Severity.MINOR, NCRStatus.CLOSED, "PD-003"),
        ]
        created = 0
        for pid, pcode, issue, qty, severity, status, defect_code in ncr_rows:
            order = orders.get(pid)
            if order is None:
                continue
            if NCR.objects.filter(production_order=order, issue=issue,
                                  process=processes[pcode]).exists():
                continue
            ncr = create_ncr(
                issue=issue, quantity=qty, production_order=order,
                process=processes[pcode], severity=severity,
                defect_type=DefectType.objects.filter(code=defect_code).first(),
                owner=users["QA-001"], due_date=TODAY + timedelta(days=7),
                root_cause=("Tooling wear." if status == NCRStatus.CLOSED
                            else "Under investigation."),
                containment_action="Suspect lot segregated and re-inspected.",
                actor=users["QA-001"],
            )
            if status == NCRStatus.CLOSED:
                ncr.corrective_action = "Tool reconditioned and setup re-validated."
                ncr.preventive_action = "Added tool-life check to the preventive maintenance plan."
                ncr.closed_at = timezone.now()
            ncr.status = status
            ncr.save()
            created += 1

            if ncr.defect_type:
                Defect.objects.get_or_create(
                    defect_type=ncr.defect_type, production_order=order,
                    defaults={"quantity": qty, "severity": severity,
                              "detected_on": TODAY - timedelta(days=random.randint(1, 10)),
                              "description": issue, "created_by": users["QA-001"]},
                )

        rework_rows = [
            ("PROD-2026-00125", ProcessCode.BENDING, 5, "Angle correction", ReworkStatus.IN_PROGRESS),
            ("PROD-2026-00123", ProcessCode.BENDING, 8, "Surface finish", ReworkStatus.REWORKED),
            ("PROD-2026-00120", ProcessCode.BENDING, 10, "Dimension", ReworkStatus.REWORKED),
            ("PROD-2026-00125", ProcessCode.PRESSING, 5, "Minor crack", ReworkStatus.IN_PROGRESS),
            ("PROD-2026-00122", ProcessCode.PRESSING, 10, "Dimension under", ReworkStatus.OPEN),
            ("PROD-2026-00125", ProcessCode.WELDING, 5, "Weld rework", ReworkStatus.IN_PROGRESS),
            ("PROD-2026-00122", ProcessCode.WELDING, 10, "Porosity", ReworkStatus.REWORKED),
            ("PROD-2026-00120", ProcessCode.WELDING, 7, "Alignment", ReworkStatus.REWORKED),
            ("PROD-2026-00125", ProcessCode.PAINTING, 5, "Paint run", ReworkStatus.IN_PROGRESS),
            ("PROD-2026-00122", ProcessCode.PAINTING, 10, "Dust particles", ReworkStatus.REWORKED),
        ]
        for pid, pcode, qty, reason, status in rework_rows:
            order = orders.get(pid)
            if order is None:
                continue
            if Rework.objects.filter(production_order=order, reason=reason,
                                     process=processes[pcode]).exists():
                continue
            rework = create_rework(
                quantity=qty, reason=reason, production_order=order,
                process=processes[pcode], operator=users["OP-BND-002"],
                actor=users["QA-001"],
            )
            rework.status = status
            rework.save()

        rejection_rows = [
            ("PROD-2026-00123", ProcessCode.PRESSING, 7, "REJ-SURF", RejectionStatus.FAILED),
            ("PROD-2026-00120", ProcessCode.PRESSING, 3, "REJ-DIM", RejectionStatus.CLOSED),
            ("PROD-2026-00122", ProcessCode.PAINTING, 3, "REJ-PAINT", RejectionStatus.FAILED),
            ("PROD-2026-00121", ProcessCode.PAINTING, 4, "REJ-SURF", RejectionStatus.CLOSED),
        ]
        for pid, pcode, qty, reason_code, status in rejection_rows:
            order = orders.get(pid)
            if order is None:
                continue
            if Rejection.objects.filter(production_order=order,
                                        process=processes[pcode]).exists():
                continue
            rejection = create_rejection(
                quantity=qty, reason_code=reason_code, production_order=order,
                process=processes[pcode], operator=users["OP-PRS-001"],
                note="Recorded during in-process inspection.", actor=users["QA-001"],
            )
            rejection.status = status
            rejection.approved_by = users["QA-001"]
            rejection.save()

        self.stdout.write(f"  {created} NCRs, {len(rework_rows)} rework and "
                          f"{len(rejection_rows)} rejection records")

    # ------------------------------------------------------------------
    def _documents(self, products, processes, components, users):
        rows = [
            ("SOP-BND-001", "Bending Process SOP", DocumentType.SOP, "04", ProcessCode.BENDING, None, None),
            ("WI-BND-002", "Press Brake Work Instruction", DocumentType.WORK_INSTRUCTION, "02", ProcessCode.BENDING, None, None),
            ("DRW-001", "Cabinet Frame Drawing", DocumentType.DRAWING, "06", ProcessCode.BENDING, "PRD-001", None),
            ("QP-BND-001", "Bending QC Plan", DocumentType.CONTROL_PLAN, "03", ProcessCode.BENDING, None, None),
            ("SOP-PRE-001", "Pressing Process SOP", DocumentType.SOP, "04", ProcessCode.PRESSING, None, None),
            ("WI-PRE-001", "Press Shop Operation WI", DocumentType.WORK_INSTRUCTION, "02", ProcessCode.PRESSING, None, None),
            ("DWG-PRE-001", "Control Panel Drawing", DocumentType.DRAWING, "06", ProcessCode.PRESSING, "PRD-002", None),
            ("QCP-PRE-001", "Pressing QC Plan", DocumentType.CONTROL_PLAN, "03", ProcessCode.PRESSING, None, None),
            ("SOP-WLD-001", "Welding Process SOP", DocumentType.SOP, "04", ProcessCode.WELDING, None, None),
            ("WI-WLD-002", "MIG Welding Work Instruction", DocumentType.WORK_INSTRUCTION, "02", ProcessCode.WELDING, None, None),
            ("DWG-WLD-001", "Bracket Welding Drawing", DocumentType.DRAWING, "06", ProcessCode.WELDING, "PRD-003", None),
            ("STD-WLD-001", "Welding Quality Standard", DocumentType.QUALITY_STANDARD, "03", ProcessCode.WELDING, None, None),
            ("SOP-PNT-001", "Painting Process SOP", DocumentType.SOP, "04", ProcessCode.PAINTING, None, None),
            ("WI-PNT-002", "Spray Booth Operation", DocumentType.WORK_INSTRUCTION, "02", ProcessCode.PAINTING, None, None),
            ("DWG-PNT-001", "Painting Layout Drawing", DocumentType.DRAWING, "03", ProcessCode.PAINTING, None, None),
            ("SPEC-PNT-001", "Paint Specification", DocumentType.SPECIFICATION, "02", ProcessCode.PAINTING, None, None),
            ("STO-PNT-001", "Surface Finish Standard", DocumentType.QUALITY_STANDARD, "01", ProcessCode.PAINTING, None, None),
            ("DOC-PDI-001", "PDI Process SOP", DocumentType.SOP, "03", ProcessCode.PDI, None, None),
            ("DOC-PDI-002", "Inspection Report Template", DocumentType.INSPECTION_REPORT, "01", ProcessCode.PDI, None, None),
            ("DOC-PK-001", "Packing Instruction", DocumentType.WORK_INSTRUCTION, "02", ProcessCode.PDI, None, None),
            ("DOC-DIS-001", "Dispatch Checklist", DocumentType.FORM, "01", ProcessCode.PDI, None, None),
            ("DWG-IA343874", "CABIN TILT HANDLE ASSY - General Arrangement", DocumentType.DRAWING, "C", None, "PRD-006", None),
            ("DWG-IA343865", "IA343865 PIPE - Component Drawing", DocumentType.DRAWING, "C", ProcessCode.BENDING, "PRD-006", "IA343865"),
            ("PFD-IA343874", "CABIN TILT HANDLE ASSY - Process Flow Diagram", DocumentType.PFD, "02", None, "PRD-006", None),
            ("PFMEA-IA343874", "CABIN TILT HANDLE ASSY - PFMEA", DocumentType.PFMEA, "03", None, "PRD-006", None),
            ("CP-IA343874", "CABIN TILT HANDLE ASSY - Control Plan", DocumentType.CONTROL_PLAN, "03", None, "PRD-006", None),
            ("PKS-IA343874", "CABIN TILT HANDLE ASSY - Packing Standard", DocumentType.PACKING_STANDARD, "01", None, "PRD-006", None),
            ("QCP-018", "Quality Control Plan", DocumentType.CONTROL_PLAN, "03", None, None, None),
            ("PDI-008", "PDI Checklist", DocumentType.FORM, "01", ProcessCode.PDI, None, None),
        ]
        for doc_id, title, doc_type, revision, pcode, product_code, part_no in rows:
            approved = doc_id != "PDI-008"  # one draft, mirroring the reference screen
            Document.objects.update_or_create(
                document_id=doc_id,
                defaults={
                    "title": title, "document_type": doc_type, "revision": revision,
                    "process": processes.get(pcode) if pcode else None,
                    "product": products.get(product_code) if product_code else None,
                    "component": components.get(part_no) if part_no else None,
                    "approval_status": (ApprovalStatus.APPROVED if approved
                                        else ApprovalStatus.DRAFT),
                    "approved_by": users["SA-001"] if approved else None,
                    "approved_at": timezone.now() if approved else None,
                    "effective_date": date(2026, 1, 1) if approved else None,
                    "created_by": users["MD-001"],
                    "description": f"{title} maintained under document control.",
                },
            )
        self.stdout.write(f"  {len(rows)} controlled documents")

    # ------------------------------------------------------------------
    def _maintenance(self, machines, users):
        from apps.maintenance.services import complete_request, raise_request

        rows = [
            ("BND-005", "Ram alignment drifting", "BREAKDOWN", "HIGH", True),
            ("PRS-005", "Hydraulic oil leak", "BREAKDOWN", "HIGH", True),
            ("WLD-005", "Torch liner replacement", "PREVENTIVE", "MEDIUM", True),
            ("PNT-003", "Booth filter change due", "PREVENTIVE", "MEDIUM", False),
            ("BND-003", "Quarterly preventive maintenance", "PREVENTIVE", "LOW", False),
        ]
        for machine_id, issue, mtype, priority, complete in rows:
            machine = machines.get(machine_id)
            if machine is None:
                continue
            if MaintenanceRequest.objects.filter(machine=machine, issue=issue).exists():
                continue
            mr = raise_request(
                machine=machine, issue=issue, request_type=mtype, priority=priority,
                description=f"Reported by the {machine.process.name} supervisor.",
                actor=users["MT-001"],
            )
            mr.assigned_technician = users["MT-001"]
            mr.start_time = timezone.now() - timedelta(hours=6)
            mr.save()
            if complete:
                mr.end_time = timezone.now() - timedelta(hours=2)
                mr.save()
                complete_request(mr, resolution="Serviced, tested and released to production.",
                                 actor=users["MT-001"])
        self.stdout.write(f"  {len(rows)} maintenance records")

    # ------------------------------------------------------------------
    def _finished_goods_pdi_dispatch(self, orders, customers, locations, users):
        from apps.dispatch.services import create_dispatch_order, set_dispatch_status
        from apps.inventory.services import post_finished_goods
        from apps.pdi.models import PackingOrder, PDIOrder
        from apps.pdi.services import (
            approve_pdi,
            complete_packing,
            create_packing_order,
            create_pdi_order,
            mark_package_packed,
            review_pdi,
            submit_pdi_inspection,
        )

        pdi_admin = users["PD-001"]
        qa = users["QA-001"]

        fg_rows = [
            (f"PROD-{TODAY.year}-00113", 250, "FG-03"),
            (f"PROD-{TODAY.year}-00114", 300, "FG-01"),
            (f"PROD-{TODAY.year}-00115", 470, "FG-02"),
            (f"PROD-{TODAY.year}-00116", 210, "FG-03"),
            (f"PROD-{TODAY.year}-00117", 350, "FG-01"),
            ("PROD-2026-00125", 480, "FG-01"),
            ("PROD-2026-00124", 300, "FG-02"),
            ("PROD-2026-00123", 150, "FG-01"),
            ("PROD-2026-00122", 200, "FG-03"),
            ("PROD-2026-00121", 500, "FG-02"),
            ("PROD-2026-00120", 390, "FG-01"),
            ("PROD-2026-00119", 240, "FG-03"),
            ("PROD-2026-00118", 290, "FG-02"),
        ]
        for index, (pid, qty, location) in enumerate(fg_rows, start=1):
            order = orders.get(pid)
            if order is None:
                continue
            lot, _ = BatchLot.objects.get_or_create(
                lot_number=f"LOT-{index:03d}",
                defaults={"product": order.product, "production_order": order,
                          "quantity": Decimal(qty), "receipt_date": TODAY,
                          "created_by": pdi_admin},
            )
            post_finished_goods(
                production_order=order, quantity=qty, batch=lot,
                location=locations.get(location), actor=pdi_admin,
            )

        checklist = [
            {"parameter": "Dimension", "specification": "500 ± 2 mm",
             "lower_limit": "498", "upper_limit": "502", "actual_value": "500.5"},
            {"parameter": "Surface Finish", "specification": "Ra ≤ 3.2",
             "lower_limit": None, "upper_limit": "3.2", "actual_value": "2.8"},
            {"parameter": "Paint Quality", "specification": "No Defects",
             "lower_limit": None, "upper_limit": None, "actual_value": "OK"},
            {"parameter": "Function Test", "specification": "As per spec",
             "lower_limit": None, "upper_limit": None, "actual_value": "OK"},
            {"parameter": "Visual Inspection", "specification": "No Damage",
             "lower_limit": None, "upper_limit": None, "actual_value": "OK"},
        ]

        pdi_rows = [
            ("PDI-0003", f"PROD-{TODAY.year}-00113", 250, "approved", 125),
            ("PDI-0004", f"PROD-{TODAY.year}-00114", 300, "approved", 100),
            ("PDI-0005", f"PROD-{TODAY.year}-00115", 470, "approved", 70),
            ("PDI-0006", f"PROD-{TODAY.year}-00116", 210, "approved", 44),
            ("PDI-0007", f"PROD-{TODAY.year}-00117", 350, "approved", 18),
            ("PDI-0008", "PROD-2026-00121", 500, "rejected", 5),
            ("PDI-0009", "PROD-2026-00122", 200, "approved", 4),
            ("PDI-0010", "PROD-2026-00123", 150, "approved", 3),
            ("PDI-0011", "PROD-2026-00124", 300, "inspection", 2),
            ("PDI-0012", "PROD-2026-00125", 480, "pending", 0),
        ]
        for pdi_id, pid, qty, state, age_days in pdi_rows:
            order = orders.get(pid)
            if order is None or PDIOrder.objects.filter(pdi_id=pdi_id).exists():
                continue
            try:
                pdi = create_pdi_order(production_order=order, quantity=qty,
                                       actor=pdi_admin, pdi_id=pdi_id)
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f"    {pdi_id}: {exc}"))
                continue
            if state in {"inspection", "approved", "rejected"}:
                submit_pdi_inspection(pdi, rows=checklist, inspector=qa,
                                      remarks="All parameters within specification.")
            if state == "approved":
                review_pdi(pdi, reviewer=qa, comments="Reviewed - all parameters OK.")
                approve_pdi(pdi, approver=pdi_admin, comments="All parameters OK")
            elif state == "rejected":
                PDIOrder.objects.filter(pk=pdi.pk).update(status=PDIStatus.REJECTED)
            PDIOrder.objects.filter(pk=pdi.pk).update(
                created_on=TODAY - timedelta(days=age_days)
            )

        packing_rows = [
            ("PACK-0009", "PROD-2026-00122", 200),
            ("PACK-0010", "PROD-2026-00123", 150),
        ]
        for packing_id, pid, qty in packing_rows:
            order = orders.get(pid)
            if order is None or PackingOrder.objects.filter(packing_id=packing_id).exists():
                continue
            try:
                packing = create_packing_order(
                    production_order=order, quantity=qty, package_type="Carton Box",
                    units_per_package=50, actor=pdi_admin, packing_id=packing_id,
                )
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f"    {packing_id}: {exc}"))
                continue
            for package in packing.packages.all():
                mark_package_packed(package, actor=pdi_admin)
            complete_packing(packing, actor=pdi_admin)

        transporter, _ = Transporter.objects.get_or_create(
            code="TRN-001", defaults={"name": "SafeLogistics Pvt Ltd",
                                      "contact_person": "Dispatch Desk",
                                      "phone": "+91 98765 43210"},
        )
        dispatch_rows = [
            ("DISP-0007", "PROD-2026-00122", "CUST-004", 200, "MP-09-4321",
             TODAY - timedelta(days=3), DispatchStatus.DELIVERED),
            ("DISP-0008", "PROD-2026-00123", "CUST-003", 150, "MP-09-9876",
             TODAY - timedelta(days=2), DispatchStatus.DELIVERED),
        ]
        for dispatch_id, pid, customer_code, qty, vehicle, planned, status in dispatch_rows:
            order = orders.get(pid)
            if order is None or DispatchOrder.objects.filter(dispatch_id=dispatch_id).exists():
                continue
            packing = order.packing_orders.filter(status=PackingStatus.COMPLETED).first()
            try:
                dispatch = create_dispatch_order(
                    customer=customers[customer_code],
                    items=[{"production_order": order, "quantity": qty,
                            "packing_order": packing}],
                    planned_date=planned, vehicle_number=vehicle,
                    transporter=transporter, driver_name="Rakesh Singh",
                    driver_contact="+91 98765 43210", route="Indore → Pune",
                    remarks="Handle with care", actor=pdi_admin,
                    dispatch_id=dispatch_id,
                )
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f"    {dispatch_id}: {exc}"))
                continue
            for target in (DispatchStatus.LOADED, DispatchStatus.IN_TRANSIT, status):
                set_dispatch_status(dispatch, target, actor=pdi_admin,
                                    note=f"Seeded transition to {target}")
            # These shipments left on plan - the on-time metric reflects that.
            DispatchOrder.objects.filter(pk=dispatch.pk).update(actual_date=planned)
        self.stdout.write("  Finished goods, PDI orders, packing and dispatch")

    # ------------------------------------------------------------------
    def _restock(self, materials, users):
        """
        Replenish stores after the seeded production consumed paint and chemicals.

        The receipts are real stock movements, so the ledger still reconciles
        with the on-hand figures shown in the master-data screens.
        """
        from apps.inventory.services import receive_material

        baselines = {
            "RM-001": 5000, "RM-002": 3200, "RM-003": 850, "RM-004": 1200,
            "RM-005": 10000, "RM-006": 9000, "RM-007": 1800, "RM-008": 420,
            "RM-009": 24, "RM-010": 12000, "RM-011": 2400,
            "CHM-001": 500, "CHM-002": 320, "CHM-003": 200,
            "CHM-004": 120, "CHM-005": 80,
        }
        topped_up = 0
        for code, target in baselines.items():
            material = materials.get(code)
            if material is None:
                continue
            material.refresh_from_db()
            shortfall = Decimal(target) - material.current_stock
            if shortfall > 0:
                receive_material(
                    material=material, quantity=shortfall,
                    reference=f"GRN-{code}", note="Stores replenishment",
                    actor=users["MD-001"],
                )
                topped_up += 1
        self.stdout.write(f"  {topped_up} stock replenishment receipts")

    # ------------------------------------------------------------------
    def _print_credentials(self):
        self.stdout.write(self.style.MIGRATE_HEADING("\nDevelopment seed users"))
        self.stdout.write(f"  Password for every account: {PASSWORD}\n")
        rows = [
            ("Super Admin", "SA-001", "/admin-portal/"),
            ("Master Data Admin", "MD-001", "/admin-portal/master-data/products/"),
            ("Bending Sub Admin", "BS-001", "/workspace/bending/"),
            ("Pressing Sub Admin", "PS-001", "/workspace/pressing/"),
            ("Welding Sub Admin", "WS-001", "/workspace/welding/"),
            ("Painting Sub Admin", "PT-001", "/workspace/painting/"),
            ("PDI & Dispatch Sub Admin", "PD-001", "/pdi/"),
            ("Quality User", "QA-001", "/admin-portal/quality/inspections/"),
            ("Maintenance User", "MT-001", "/admin-portal/maintenance/"),
            ("Management User", "MG-001", "/admin-portal/reports/"),
            ("Operator (Rahul Sharma)", "OP-BND-001", "/operator/"),
        ]
        for label, employee_id, landing in rows:
            self.stdout.write(f"  {label:<26} {employee_id:<12} {landing}")
        self.stdout.write(
            "\n  These credentials are for development only. "
            "Rotate them before any production deployment.\n"
        )
