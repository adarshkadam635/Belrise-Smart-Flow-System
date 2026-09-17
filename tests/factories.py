"""Minimal fixtures for the BUDVE SmartFlow test suite."""
from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model

from apps.accounts.models import Role, RoleAssignment, UserProfile
from apps.core.constants import (
    UOM,
    MachineStatus,
    ProcessCode,
    RoleCode,
)
from apps.master_data.models import (
    Customer,
    Machine,
    Operation,
    Process,
    Product,
    ProductComponent,
    QualityParameter,
    Routing,
    RoutingStep,
)
from apps.organizations.models import Department, Organization, Plant, Shift
from apps.quality.models import RejectionReason

User = get_user_model()
PASSWORD = "TestPass!2026"


def build_world():
    """Create a small but complete plant: 3 processes, machines, routing, users."""
    org = Organization.objects.create(code="ORG", name="BELRISE INDUSTRIES")
    plant = Plant.objects.create(organization=org, code="P1", name="Main Plant")
    dept = Department.objects.create(plant=plant, code="D1", name="Production")
    shift = Shift.objects.create(plant=plant, code="A", name="Shift A",
                                 start_time=time(6, 0), end_time=time(14, 0))

    processes = {}
    for code, name, seq in [
        (ProcessCode.BENDING, "Bending", 1),
        (ProcessCode.WELDING, "Welding", 2),
        (ProcessCode.PDI, "PDI & Dispatch", 3),
    ]:
        processes[code] = Process.objects.create(
            code=code, name=name, sequence=seq, department=dept,
            requires_stages=(code == ProcessCode.WELDING),
        )

    machines = {
        ProcessCode.BENDING: Machine.objects.create(
            machine_id="BND-001", name="Press Brake 100T",
            process=processes[ProcessCode.BENDING], plant=plant,
            status=MachineStatus.IDLE,
        ),
        ProcessCode.WELDING: Machine.objects.create(
            machine_id="WLD-001", name="MIG Welding-01",
            process=processes[ProcessCode.WELDING], plant=plant,
            status=MachineStatus.IDLE,
        ),
    }

    operations = {
        ProcessCode.BENDING: Operation.objects.create(
            code="OP-BND-001", name="Tube Bending",
            process=processes[ProcessCode.BENDING], standard_time_min=Decimal("5.0"),
        ),
        ProcessCode.WELDING: Operation.objects.create(
            code="OP-WLD-001", name="Assembly Welding",
            process=processes[ProcessCode.WELDING], standard_time_min=Decimal("8.0"),
        ),
        ProcessCode.PDI: Operation.objects.create(
            code="OP-PDI-001", name="Pre-Dispatch Inspection",
            process=processes[ProcessCode.PDI], standard_time_min=Decimal("10.0"),
        ),
    }

    customer = Customer.objects.create(code="C1", name="ABC Auto Pvt Ltd")
    product = Product.objects.create(
        product_code="PRD-006", name="CABIN TILT HANDLE ASSY",
        part_number="IA343874", customer=customer, uom=UOM.NOS,
        revision_number="C", revision_date=date(2020, 7, 21),
    )
    component = ProductComponent.objects.create(
        product=product, part_number="IA343865", name="PIPE",
        quantity_per_assembly=1, sequence=1,
        primary_process=processes[ProcessCode.BENDING],
        primary_operation=operations[ProcessCode.BENDING],
    )

    routing = Routing.objects.create(product=product, revision="01")
    for step_no, code in enumerate(
        [ProcessCode.BENDING, ProcessCode.WELDING, ProcessCode.PDI], start=1
    ):
        RoutingStep.objects.create(
            routing=routing, step_no=step_no, process=processes[code],
            operation=operations[code], machine=machines.get(code),
            standard_time_min=Decimal("5.0"),
            quality_gate=code != ProcessCode.PDI,
        )

    for code in (ProcessCode.BENDING, ProcessCode.WELDING, ProcessCode.PDI):
        QualityParameter.objects.create(
            process=processes[code], name="Dimension", specification="100 +/- 2",
            lower_limit=Decimal("98"), upper_limit=Decimal("102"), sequence=1,
        )
    QualityParameter.objects.create(
        component=component, operation=operations[ProcessCode.BENDING],
        process=processes[ProcessCode.BENDING],
        name="Pipe Diameter", specification="D41 mm",
        lower_limit=Decimal("40.6"), upper_limit=Decimal("41.4"),
        sequence=1, is_checksheet=True,
    )

    RejectionReason.objects.create(code="REJ-DIM", name="Dimension out of specification")

    for code, label in RoleCode.choices:
        Role.objects.get_or_create(code=code, defaults={"name": label})

    users = {
        "super": make_user("SA-001", RoleCode.SUPER_ADMIN, plant, dept, is_super=True),
        "bending": make_user("BS-001", RoleCode.BENDING_SUB_ADMIN, plant, dept,
                             process=processes[ProcessCode.BENDING]),
        "welding": make_user("WS-001", RoleCode.WELDING_SUB_ADMIN, plant, dept,
                             process=processes[ProcessCode.WELDING]),
        "pdi": make_user("PD-001", RoleCode.PDI_SUB_ADMIN, plant, dept,
                         process=processes[ProcessCode.PDI]),
        "quality": make_user("QA-001", RoleCode.QUALITY_USER, plant, dept),
        "operator": make_user("OP-BND-001", RoleCode.MACHINE_USER, plant, dept,
                              process=processes[ProcessCode.BENDING],
                              machine=machines[ProcessCode.BENDING], shift=shift),
    }

    return {
        "org": org, "plant": plant, "department": dept, "shift": shift,
        "processes": processes, "machines": machines, "operations": operations,
        "customer": customer, "product": product, "component": component,
        "routing": routing, "users": users,
    }


def make_user(employee_id, role_code, plant, department, *, process=None,
              machine=None, shift=None, is_super=False):
    user = User.objects.create_user(
        employee_id=employee_id, password=PASSWORD,
        first_name=employee_id, last_name="User",
    )
    user.is_superuser = is_super
    user.is_staff = is_super
    user.save()
    role, _ = Role.objects.get_or_create(
        code=role_code, defaults={"name": str(role_code)}
    )
    RoleAssignment.objects.create(user=user, role=role, is_primary=True)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.plant = plant
    profile.department = department
    profile.process = process
    profile.machine = machine
    profile.shift = shift
    profile.save()
    return user
