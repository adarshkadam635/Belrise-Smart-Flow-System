"""
Master Data Admin process builder.

The admin never starts from a blank table.  The process catalogue (Bending,
Pressing, Welding, Painting, PDI, Dispatch and every operation and welding
stage under them) is seeded up front by ``seed_process_catalogue``; the admin
registers the major product and then walks down that skeleton:

    Product -> Process -> (operation | welding stage) -> sub-part -> checksheet

Pressing opens its four operations (Blanking, Forming, Piercing, Restriking),
Welding opens its seven stages, and Painting, PDI and Dispatch work on the
major product itself rather than on sub-parts.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from apps.audit.services import record_audit
from apps.core.constants import AuditAction, ProcessCode, RoleCode
from apps.core.permissions import role_required
from apps.master_data.models import (
    ComponentOperation,
    Operation,
    OperationStage,
    Process,
    Product,
    ProductComponent,
    QualityParameter,
    StageAssembly,
)

from .shared import crumbs, url
from .superadmin import (
    MASTER_WRITE_ROLES,
    _can_edit_master,
    _master_context,
    admin_required,
)

#: Tile artwork for the six process cards.
PROCESS_ICONS = {
    ProcessCode.BENDING: "git-branch",
    ProcessCode.PRESSING: "layers",
    ProcessCode.WELDING: "flame",
    ProcessCode.PAINTING: "paint-bucket",
    ProcessCode.PDI: "search-check",
    ProcessCode.DISPATCH: "truck",
}

#: ``node`` path segment used when a process has no operations to choose from.
DIRECT_NODE = "direct"
STAGE_PREFIX = "stage-"


# ==========================================================================
# Lookup helpers
# ==========================================================================
def _product(code: str) -> Product:
    return get_object_or_404(Product, product_code=code)


def _process(code: str) -> Process:
    return get_object_or_404(Process, code=code.upper())


def _resolve_node(process: Process, node: str) -> tuple[Operation, OperationStage | None]:
    """
    Turn a ``node`` path segment into the (operation, stage) a sub-part is
    booked against.

    ``direct``      - the process is not subdivided; use its default operation.
    ``stage-<n>``   - a welding stage, still booked on the default operation.
    ``<OP-CODE>``   - one of the process's own operations.
    """
    if node == DIRECT_NODE:
        return _default_operation(process), None

    if node.startswith(STAGE_PREFIX):
        try:
            sequence = int(node[len(STAGE_PREFIX):])
        except ValueError:
            raise ValidationError("Unknown stage.")
        stage = get_object_or_404(
            OperationStage, process=process, operation__isnull=True, sequence=sequence
        )
        return _default_operation(process), stage

    operation = get_object_or_404(Operation, code=node.upper(), process=process)
    return operation, None


def _default_operation(process: Process) -> Operation:
    if not process.default_operation_id:
        raise ValidationError(
            f"{process.name} has no default operation. "
            f"Run `manage.py seed_process_catalogue` to rebuild the catalogue."
        )
    return process.default_operation


def _node_key(operation: Operation, stage: OperationStage | None, process: Process) -> str:
    if stage is not None:
        return f"{STAGE_PREFIX}{stage.sequence}"
    if operation.pk == process.default_operation_id:
        return DIRECT_NODE
    return operation.code


def _node_label(operation: Operation, stage: OperationStage | None) -> str:
    return stage.name if stage is not None else operation.name


def _node_filter(process: Process, node: str, operation: Operation,
                 stage: OperationStage | None) -> dict:
    """
    Which bookings belong to this node.

    A process with no operation tiles has exactly one node, so every booking on
    that process belongs to it whichever operation it was routed through - that
    is what keeps sub-parts routed before the builder existed visible.
    """
    if stage is not None:
        return {"stage": stage}
    if node == DIRECT_NODE:
        return {"stage__isnull": True}
    return {"operation": operation, "stage__isnull": True}


def _builder_crumbs(*parts):
    return crumbs(("Master Data", url("md_products")), ("Process Builder", url("mb_home")), *parts)


# ==========================================================================
# Step 1 - pick the major product
# ==========================================================================
@admin_required
def mb_home(request):
    """Every build starts from the major product that was registered first."""
    from .shared import paginate, search_filter

    qs = Product.objects.active().select_related("customer").annotate(
        subpart_count=Count("components", filter=Q(components__is_active=True), distinct=True),
    ).order_by("product_code")
    qs = search_filter(request=request, queryset=qs, fields=["product_code", "part_number", "name"])
    page, querystring = paginate(request, qs)

    return render(request, "superadmin/mb_home.html", _master_context(
        "mb_home", "Process Builder", {
            "page_obj": page, "querystring": querystring,
            "can_edit_master": _can_edit_master(request.user),
            "crumbs": _builder_crumbs(("Products", None)),
        },
    ))


# ==========================================================================
# Step 2 - the six process tiles
# ==========================================================================
@admin_required
def mb_processes(request, code):
    product = _product(code)
    booked = {
        row["process"]: row["n"]
        for row in ComponentOperation.objects.filter(component__product=product)
        .values("process").annotate(n=Count("id"))
    }
    painted = set(product.painting_operations.values_list("process_id", flat=True))

    tiles = []
    for process in Process.objects.active().order_by("sequence"):
        tiles.append({
            "process": process,
            "icon": PROCESS_ICONS.get(process.code, "settings-2"),
            "count": booked.get(process.pk, 0),
            "major": process.builds_major_part,
            # Painting only claims the major part once a coating was picked at
            # registration; PDI and Dispatch always receive it.
            "selected": process.pk in painted or (
                process.builds_major_part and process.code != ProcessCode.PAINTING
            ),
            "url": url("mb_process", product.product_code, process.slug),
        })

    return render(request, "superadmin/mb_processes.html", {
        "product": product, "tiles": tiles,
        "page_title": f"{product.product_code} · Process Builder",
        "can_edit_master": _can_edit_master(request.user),
        "crumbs": _builder_crumbs(("Products", url("mb_home")), (product.product_code, None)),
    })


# ==========================================================================
# Step 3 - operations (Pressing / Painting) or stages (Welding)
# ==========================================================================
@admin_required
def mb_process(request, code, process):
    product = _product(code)
    proc = _process(process)

    if proc.requires_stages:
        nodes = [
            {
                "key": f"{STAGE_PREFIX}{stage.sequence}",
                "label": stage.name,
                "caption": f"Stage {stage.sequence}",
                "stage": stage,
                "count": ComponentOperation.objects.filter(
                    component__product=product, process=proc, stage=stage
                ).count(),
            }
            for stage in proc.stage_list
        ]
    else:
        operations = list(proc.operation_list)
        if not operations:
            # Nothing to choose between - go straight to the sub-parts.
            return redirect("portal:mb_node", code=product.product_code,
                            process=proc.slug, node=DIRECT_NODE)
        painted = set(product.painting_operations.values_list("pk", flat=True))
        nodes = [
            {
                "key": operation.code,
                "label": operation.name,
                "caption": operation.code,
                "operation": operation,
                "selected": operation.pk in painted,
                "count": ComponentOperation.objects.filter(
                    component__product=product, process=proc,
                    operation=operation, stage__isnull=True,
                ).count(),
            }
            for operation in operations
        ]

    for node in nodes:
        node["url"] = url("mb_node", product.product_code, proc.slug, node["key"])

    return render(request, "superadmin/mb_process.html", {
        "product": product, "process": proc, "nodes": nodes,
        "is_painting": proc.code == ProcessCode.PAINTING,
        "page_title": f"{product.product_code} · {proc.name}",
        "can_edit_master": _can_edit_master(request.user),
        "crumbs": _builder_crumbs(
            ("Products", url("mb_home")),
            (product.product_code, url("mb_processes", product.product_code)),
            (proc.name, None),
        ),
    })


# ==========================================================================
# Step 4 - sub-parts under one node, or the major part
# ==========================================================================
@admin_required
def mb_node(request, code, process, node):
    product = _product(code)
    proc = _process(process)
    try:
        operation, stage = _resolve_node(proc, node)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect("portal:mb_process", code=product.product_code, process=proc.slug)

    booked = ComponentOperation.objects.filter(
        component__product=product, process=proc, **_node_filter(proc, node, operation, stage)
    ).select_related("component", "machine").order_by("sequence", "id")

    attached = {co.component_id for co in booked}
    available = product.components.active().exclude(pk__in=attached).order_by("sequence", "part_number")

    label = _node_label(operation, stage)
    assembly = (
        StageAssembly.objects.filter(product=product, stage=stage).first()
        if stage is not None else None
    )
    # A welding stage is checked once, as an assembly.
    stage_rows = QualityParameter.objects.filter(
        product=product, component=None, operation=operation, stage=stage,
        is_checksheet=True,
    ).count() if stage is not None else 0
    return render(request, "superadmin/mb_node.html", {
        "product": product, "process": proc, "operation": operation, "stage": stage,
        "node": node, "node_label": label,
        "booked": booked, "available": available, "assembly": assembly,
        "stage_rows": stage_rows,
        "major": proc.builds_major_part,
        "major_selected": _major_applies(product, proc, operation),
        "checklist_url": url("mb_major_checksheet", product.product_code, proc.slug, node),
        "page_title": f"{product.product_code} · {proc.name} · {label}",
        "can_edit_master": _can_edit_master(request.user),
        "crumbs": _builder_crumbs(
            ("Products", url("mb_home")),
            (product.product_code, url("mb_processes", product.product_code)),
            (proc.name, url("mb_process", product.product_code, proc.slug)),
            (label, None),
        ),
    })


def _major_applies(product: Product, proc: Process, operation: Operation) -> bool:
    """Does the major part flow into this node?"""
    if not proc.builds_major_part:
        return False
    if proc.code != ProcessCode.PAINTING:
        return True
    return product.painting_operations.filter(pk=operation.pk).exists()


# ==========================================================================
# Sub-part mutations
# ==========================================================================
@role_required(*MASTER_WRITE_ROLES)
def mb_node_action(request, code, process, node):
    product = _product(code)
    proc = _process(process)
    back = redirect("portal:mb_node", code=product.product_code, process=proc.slug, node=node)
    if request.method != "POST":
        return back

    try:
        operation, stage = _resolve_node(proc, node)
        action = request.POST.get("action")

        if action == "create":
            component = _create_component(request, product)
            _book(request, component, proc, operation, stage)
            messages.success(
                request,
                f"Sub-part {component.part_number} added under "
                f"{proc.name} · {_node_label(operation, stage)}.",
            )

        elif action == "attach":
            component = get_object_or_404(
                ProductComponent, pk=request.POST.get("component"), product=product
            )
            _book(request, component, proc, operation, stage)
            messages.success(
                request,
                f"{component.part_number} booked on {_node_label(operation, stage)}.",
            )

        elif action == "detach":
            booking = get_object_or_404(
                ComponentOperation, pk=request.POST.get("booking"), component__product=product
            )
            part_number = booking.component.part_number
            record_audit(
                user=request.user, request=request, obj=booking.component, module="Master Data",
                action=AuditAction.UPDATE, reason="Sub-part removed from process node",
                new_value={"process": proc.code, "node": _node_label(operation, stage)},
            )
            booking.delete()
            messages.success(request, f"{part_number} removed from {_node_label(operation, stage)}.")

        else:
            raise ValidationError("Unknown action.")

    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))

    return back


def _create_component(request, product: Product) -> ProductComponent:
    part_number = (request.POST.get("part_number") or "").strip().upper()
    name = (request.POST.get("name") or "").strip()
    if not part_number:
        raise ValidationError("Part number is required.")
    if not name:
        raise ValidationError("Sub-part name is required.")
    if product.components.filter(part_number__iexact=part_number).exists():
        raise ValidationError(
            f"{part_number} already exists under {product.product_code}. "
            f"Use 'Book an existing sub-part' instead."
        )
    try:
        quantity = int(request.POST.get("quantity_per_assembly") or 1)
    except ValueError:
        raise ValidationError("Quantity per assembly must be a whole number.")
    if quantity < 1:
        raise ValidationError("Quantity per assembly must be at least 1.")

    next_sequence = (product.components.count() or 0) + 1
    component = ProductComponent(
        product=product, part_number=part_number, name=name,
        quantity_per_assembly=quantity, sequence=next_sequence,
        dimensions=(request.POST.get("dimensions") or "").strip(),
        material=(request.POST.get("material") or "").strip(),
        created_by=request.user, updated_by=request.user,
    )
    if request.FILES.get("image"):
        component.image = request.FILES["image"]
    component.full_clean(exclude=["created_by", "updated_by", "primary_process", "primary_operation"])
    component.save()
    record_audit(
        user=request.user, request=request, obj=component, module="Master Data",
        action=AuditAction.CREATE, reason="Sub-part created from the process builder",
        new_value={"part_number": component.part_number, "name": component.name},
    )
    return component


def _book(request, component: ProductComponent, proc: Process,
          operation: Operation, stage: OperationStage | None) -> ComponentOperation:
    """Attach a sub-part to one process node, keeping the booking unique."""
    node = _node_key(operation, stage, proc)
    existing = ComponentOperation.objects.filter(
        component=component, process=proc, **_node_filter(proc, node, operation, stage)
    ).first()
    if existing:
        raise ValidationError(
            f"{component.part_number} is already booked on {_node_label(operation, stage)}."
        )

    sequence = ComponentOperation.objects.filter(component=component).count() + 1
    booking = ComponentOperation.objects.create(
        component=component, process=proc, operation=operation, stage=stage,
        sequence=sequence, created_by=request.user, updated_by=request.user,
    )
    # The first process a sub-part is booked on becomes its primary route.
    if component.primary_process_id is None:
        component.primary_process = proc
        component.primary_operation = operation
        component.save(update_fields=["primary_process", "primary_operation"])
    record_audit(
        user=request.user, request=request, obj=component, module="Master Data",
        action=AuditAction.UPDATE, reason="Sub-part booked on a process node",
        new_value={"process": proc.code, "node": _node_label(operation, stage)},
    )
    return booking


@role_required(*MASTER_WRITE_ROLES)
def mb_stage_assembly(request, code, process, node):
    """The reference photo of how this stage's parts look once welded together."""
    product = _product(code)
    proc = _process(process)
    back = redirect("portal:mb_node", code=product.product_code, process=proc.slug, node=node)
    if request.method != "POST":
        return back

    try:
        _, stage = _resolve_node(proc, node)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return back
    if stage is None:
        messages.error(request, f"{proc.name} is not run stage-wise.")
        return back

    assembly, _ = StageAssembly.objects.get_or_create(
        product=product, stage=stage, defaults={"created_by": request.user},
    )
    if request.POST.get("action") == "clear":
        assembly.image = None
    elif request.FILES.get("image"):
        assembly.image = request.FILES["image"]
    assembly.notes = (request.POST.get("notes") or assembly.notes).strip()
    assembly.updated_by = request.user
    assembly.save()

    record_audit(
        user=request.user, request=request, obj=assembly, module="Master Data",
        action=AuditAction.UPDATE, reason="Welded assembly reference updated",
        new_value={"product": product.product_code, "stage": stage.name,
                   "has_image": bool(assembly.image)},
    )
    messages.success(request, f"Welded assembly reference saved for {stage.name}.")
    return back


# ==========================================================================
# Welding stage names
# ==========================================================================
@role_required(*MASTER_WRITE_ROLES)
def mb_stage_rename(request, code, process):
    product = _product(code)
    proc = _process(process)
    back = redirect("portal:mb_process", code=product.product_code, process=proc.slug)
    if request.method != "POST":
        return back

    stage = get_object_or_404(
        OperationStage, pk=request.POST.get("stage"), process=proc, operation__isnull=True
    )
    name = (request.POST.get("name") or "").strip()
    if not name:
        messages.error(request, "Stage name cannot be blank.")
        return back
    stage.name = name
    stage.instructions = request.POST.get("instructions", stage.instructions)
    stage.updated_by = request.user
    stage.save(update_fields=["name", "instructions", "updated_by", "updated_at"])
    record_audit(
        user=request.user, request=request, obj=stage, module="Master Data",
        action=AuditAction.UPDATE, reason="Welding stage renamed",
        new_value={"sequence": stage.sequence, "name": name},
    )
    messages.success(request, f"Stage {stage.sequence} renamed to {name}.")
    return back


# ==========================================================================
# Checksheets - one per sub-part, per node
# ==========================================================================
@admin_required
def mb_checksheet(request, pk):
    """Build the checksheet for one sub-part at one process node, by hand."""
    booking = get_object_or_404(
        ComponentOperation.objects.select_related(
            "component__product", "process", "operation", "stage"
        ),
        pk=pk,
    )
    product = booking.component.product
    if booking.stage_id:
        # A welding stage is checked once, as an assembly - its parts have no
        # checksheet of their own, so send an old link to the stage's sheet.
        return redirect(
            "portal:mb_major_checksheet", code=product.product_code,
            process=booking.process.slug,
            node=f"{STAGE_PREFIX}{booking.stage.sequence}",
        )

    scope = {
        "component": booking.component,
        "operation": booking.operation,
        "stage": None,
    }
    if request.method == "POST":
        return _checksheet_post(request, scope, request.path)

    label = _node_label(booking.operation, booking.stage)
    return render(request, "superadmin/mb_checksheet.html", {
        "rows": QualityParameter.objects.filter(is_checksheet=True, **scope).order_by("sequence", "id"),
        "subject": f"{booking.component.part_number} · {booking.component.name}",
        "context_label": f"{booking.process.name} · {label}",
        "product": product, "process": booking.process, "booking": booking,
        "page_title": f"Checksheet · {booking.component.part_number}",
        "can_edit_master": _can_edit_master(request.user),
        "crumbs": _builder_crumbs(
            ("Products", url("mb_home")),
            (product.product_code, url("mb_processes", product.product_code)),
            (booking.process.name, url("mb_process", product.product_code, booking.process.slug)),
            ("Checksheet", None),
        ),
    })


@admin_required
def mb_major_checksheet(request, code, process, node):
    """
    The major part's own checklist - the PDI checklist, and the equivalent
    sheet for Painting and Dispatch.
    """
    product = _product(code)
    proc = _process(process)
    try:
        operation, stage = _resolve_node(proc, node)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect("portal:mb_process", code=product.product_code, process=proc.slug)

    scope = {"product": product, "component": None, "operation": operation, "stage": stage}
    if request.method == "POST":
        return _checksheet_post(request, scope, request.path)

    label = _node_label(operation, stage)
    return render(request, "superadmin/mb_checksheet.html", {
        "rows": QualityParameter.objects.filter(is_checksheet=True, **scope).order_by("sequence", "id"),
        "subject": (
            f"{product.product_code} · {label}" if stage is not None
            else f"{product.product_code} · {product.name}"
        ),
        "context_label": f"{proc.name} · {label}",
        "product": product, "process": proc, "booking": None,
        "is_major": stage is None,
        "is_stage": stage is not None,
        "page_title": (
            f"{label} Checksheet · {product.product_code}" if stage is not None
            else f"{proc.name} Checklist · {product.product_code}"
        ),
        "can_edit_master": _can_edit_master(request.user),
        "crumbs": _builder_crumbs(
            ("Products", url("mb_home")),
            (product.product_code, url("mb_processes", product.product_code)),
            (proc.name, url("mb_process", product.product_code, proc.slug)),
            ("Checklist", None),
        ),
    })


def _checksheet_post(request, scope: dict, back_path: str):
    """Add, save or delete checksheet rows.  Shared by both checksheet views."""
    from apps.core.permissions import has_role, is_super_admin

    if not (is_super_admin(request.user) or has_role(request.user, RoleCode.MASTER_DATA_ADMIN)):
        messages.error(request, "Only the Master Data Admin can edit checksheets.")
        return redirect(back_path)

    action = request.POST.get("action")
    try:
        if action == "add":
            _add_checksheet_row(request, scope)
            messages.success(request, "Checksheet row added.")
        elif action == "save":
            saved = _save_checksheet_rows(request, scope)
            messages.success(request, f"{saved} checksheet row{'' if saved == 1 else 's'} saved.")
        elif action == "delete":
            row = get_object_or_404(QualityParameter, pk=request.POST.get("row"), **scope)
            name = row.name
            row.delete()
            messages.success(request, f"Row '{name}' removed.")
        else:
            raise ValidationError("Unknown checksheet action.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    return redirect(back_path)


def _limit(raw, label: str):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        raise ValidationError(f"{label} must be a number.")


def _add_checksheet_row(request, scope: dict) -> QualityParameter:
    name = (request.POST.get("name") or "").strip()
    if not name:
        raise ValidationError("Parameter name is required.")
    lower = _limit(request.POST.get("lower_limit"), "Lower limit")
    upper = _limit(request.POST.get("upper_limit"), "Upper limit")
    if lower is not None and upper is not None and lower > upper:
        raise ValidationError("Lower limit cannot be greater than the upper limit.")

    process = scope.get("operation").process if scope.get("operation") else None
    next_sequence = QualityParameter.objects.filter(**scope).count() + 1
    row = QualityParameter.objects.create(
        name=name,
        specification=(request.POST.get("specification") or "").strip(),
        lower_limit=lower, upper_limit=upper,
        uom=(request.POST.get("uom") or "").strip(),
        is_critical=request.POST.get("is_critical") == "on",
        is_checksheet=True, sequence=next_sequence,
        process=process, created_by=request.user, updated_by=request.user,
        **scope,
    )
    record_audit(
        user=request.user, request=request, obj=row, module="Master Data",
        action=AuditAction.CREATE, reason="Checksheet row added",
        new_value={"name": name, "limits": row.limits_label},
    )
    return row


def _save_checksheet_rows(request, scope: dict) -> int:
    rows = QualityParameter.objects.filter(**scope)
    saved = 0
    for row in rows:
        prefix = f"row_{row.pk}_"
        if f"{prefix}name" not in request.POST:
            continue
        name = (request.POST.get(f"{prefix}name") or "").strip()
        if not name:
            raise ValidationError(f"Row {row.sequence} needs a parameter name.")
        lower = _limit(request.POST.get(f"{prefix}lower_limit"), "Lower limit")
        upper = _limit(request.POST.get(f"{prefix}upper_limit"), "Upper limit")
        if lower is not None and upper is not None and lower > upper:
            raise ValidationError(f"'{name}': lower limit cannot exceed the upper limit.")
        try:
            sequence = int(request.POST.get(f"{prefix}sequence") or row.sequence)
        except ValueError:
            raise ValidationError(f"'{name}': sequence must be a whole number.")

        row.name = name
        row.specification = (request.POST.get(f"{prefix}specification") or "").strip()
        row.lower_limit, row.upper_limit = lower, upper
        row.uom = (request.POST.get(f"{prefix}uom") or "").strip()
        row.is_critical = request.POST.get(f"{prefix}is_critical") == "on"
        row.sequence = sequence
        row.updated_by = request.user
        row.save()
        saved += 1

    record_audit(
        user=request.user, request=request, module="Master Data",
        action=AuditAction.UPDATE, reason="Checksheet rows saved",
        new_value={"rows": saved},
    )
    return saved


# ==========================================================================
# The PDI reference photo of the major part
# ==========================================================================
@role_required(*MASTER_WRITE_ROLES)
def mb_major_image(request, code, process, node):
    product = _product(code)
    proc = _process(process)
    back = redirect("portal:mb_node", code=product.product_code, process=proc.slug, node=node)
    if request.method != "POST":
        return back

    if request.POST.get("action") == "clear":
        product.pdi_image = None
    elif request.FILES.get("pdi_image"):
        product.pdi_image = request.FILES["pdi_image"]
    else:
        messages.error(request, "Choose an image to upload.")
        return back

    product.updated_by = request.user
    product.save(update_fields=["pdi_image", "updated_by", "updated_at"])
    record_audit(
        user=request.user, request=request, obj=product, module="Master Data",
        action=AuditAction.UPDATE, reason="PDI reference photo updated",
        new_value={"product": product.product_code, "has_image": bool(product.pdi_image)},
    )
    messages.success(request, f"PDI photo updated for {product.product_code}.")
    return back
