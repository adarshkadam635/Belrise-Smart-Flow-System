"""
Machine User / Operator workflow.

Login -> Dashboard -> Scan Production ID -> Product/Assembly -> Components ->
Operation -> Process Details -> Checksheet -> Production Counter -> Success.

Operators only ever see: their assigned work, approved document revisions, and
the five document tabs (Drawing, PFD, PFMEA, Control Plan, Packing Standard).
"""
from __future__ import annotations

from hmac import compare_digest

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.barcode import build_production_payload, parse_payload, qr_data_uri
from apps.core.constants import (
    OPERATOR_DOCUMENT_TYPES,
    DocumentType,
    ProcessCode,
    ProcessStatus,
)
from apps.core.permissions import is_operator, is_super_admin
from apps.documents.services import operator_documents
from apps.master_data.models import (
    ComponentOperation,
    OperationStage,
    Process,
    ProductComponent,
    StageAssembly,
)
from apps.production.models import ProductionOrder
from apps.production.services import sync_order_components
from apps.quality.services import checksheet_parameters
from apps.reporting import selectors


def operator_only(view):
    """Operators (and Super Admin, for support) may use these screens."""
    from functools import wraps

    @wraps(view)
    @login_required(login_url="portal:op_login")
    def _wrapped(request, *args, **kwargs):
        if not (is_operator(request.user) or is_super_admin(request.user)):
            raise PermissionDenied("The operator workspace is for shop-floor users.")
        return view(request, *args, **kwargs)

    return _wrapped


def _op_context(request, **extra):
    profile = getattr(request.user, "profile", None)
    ctx = {
        "op_profile": profile,
        "op_nav": [
            ("Home", "op_dashboard", "home", {}),
            ("Drawing", "op_documents", "file-image", {"doc_type": "DRAWING"}),
            ("PFD", "op_documents", "git-branch", {"doc_type": "PFD"}),
            ("PFMEA", "op_documents", "alert-triangle", {"doc_type": "PFMEA"}),
            ("Control Plan", "op_documents", "clipboard-check", {"doc_type": "CONTROL_PLAN"}),
            ("Packing Standard", "op_documents", "package", {"doc_type": "PACKING_STANDARD"}),
        ],
        "now": timezone.localtime(),
    }
    ctx.update(extra)
    return ctx


# ==========================================================================
# Dashboard
# ==========================================================================
@operator_only
def dashboard(request):
    error = ""
    if request.method == "POST":
        raw = (request.POST.get("production_id") or "").strip()
        parsed = parse_payload(raw)
        pid = parsed.get("production_id") or raw.upper()
        if ProductionOrder.objects.filter(production_id=pid).exists():
            return redirect("portal:op_product", production_id=pid)
        error = f"Production ID '{raw}' was not found."

    orders = selectors.operator_assigned_orders(request.user, limit=10)
    return render(request, "operator/dashboard.html", _op_context(
        request, error=error, orders=orders,
        greeting=_greeting(), page_title="Operator Dashboard",
    ))


def _greeting() -> str:
    hour = timezone.localtime().hour
    if hour < 12:
        return "Good Morning"
    if hour < 17:
        return "Good Afternoon"
    return "Good Evening"


# ==========================================================================
# Product / assembly
# ==========================================================================
def _order(production_id) -> ProductionOrder:
    return get_object_or_404(
        ProductionOrder.objects.select_related("product", "customer"),
        production_id=production_id,
    )


@operator_only
def product(request, production_id):
    order = _order(production_id)
    return render(request, "operator/product.html", _op_context(
        request, order=order, product=order.product,
        qr=qr_data_uri(build_production_payload(order)),
        page_title=order.product.name,
    ))


@operator_only
def components(request, production_id):
    order = _order(production_id)
    sync_order_components(order)
    rows = order.components.select_related(
        "component__primary_process", "component__primary_operation"
    ).order_by("component__sequence")
    return render(request, "operator/components.html", _op_context(
        request, order=order, rows=rows, page_title="Components / Sub Parts",
    ))


def _assigned_process(request):
    """The single process a shop-floor operator is assigned to, set on
    their profile in master data (User Management). Super Admins carry no
    restriction, since they use these screens only for support."""
    if is_super_admin(request.user):
        return None
    profile = getattr(request.user, "profile", None)
    return profile.process if profile else None


def _check_process_access(request, proc):
    """Block an operator from opening a process other than the one
    assigned to them in master data."""
    assigned = _assigned_process(request)
    if assigned and assigned.pk != proc.pk:
        raise PermissionDenied(
            f"You are assigned to {assigned.name}. Ask your Master Data "
            f"Admin to reassign you before working on {proc.name}."
        )


class MajorPart:
    """
    The finished assembly, presented to the operator exactly like a sub-part.

    Painting, PDI and Dispatch work on the product itself rather than on its
    sub-parts, so those screens need something to open.  This stands in for a
    ``ProductComponent`` wherever the operator templates only read a part
    number, a name and an image.
    """

    is_major = True
    pk = None

    def __init__(self, product):
        self.product = product
        self.part_number = product.part_number or product.product_code
        self.name = product.name
        self.image = product.inspection_image
        self.material = ""
        self.dimensions = ""
        self.quantity_per_assembly = 1

    def __str__(self) -> str:
        return f"{self.part_number} - {self.name}"


def _work_item(order, part_number):
    """
    Resolve what the operator opened: a sub-part, or the major part itself.

    Returns ``(display_item, component)`` where ``component`` is ``None`` for
    the major part - services take a real ``ProductComponent`` or nothing.
    """
    component = ProductComponent.objects.filter(
        product=order.product, part_number=part_number
    ).first()
    if component is not None:
        return component, component

    product = order.product
    if part_number in {product.part_number, product.product_code}:
        return MajorPart(product), None

    raise Http404(f"{part_number} is not part of {order.production_id}.")


def _part_progress(order, pp, component):
    """
    Required / completed / pending for one part at one process of an order.

    Counts are shared by the order, not by the operator, so every operator of
    the process sees the same balance.  Only Good pieces count as done - rework,
    reject and pending pieces are still owed.  ``component`` is ``None`` for
    the major part.
    """
    from django.db.models import Sum

    if component is None:
        required = order.target_quantity
    else:
        pc = order.components.filter(component=component).first()
        required = (pc.required_quantity if pc
                    else component.quantity_per_assembly * order.target_quantity)

    completed = 0
    if pp is not None:
        counts = pp.counts.filter(component=component) if component else pp.counts.filter(
            component__isnull=True)
        completed = counts.aggregate(g=Sum("good_quantity"))["g"] or 0

    return {
        "required_quantity": required,
        "completed_quantity": completed,
        "pending_quantity": max(required - completed, 0),
    }


def _major_part_applies(order, proc) -> bool:
    """Does the major part flow into this process for this order?"""
    if not proc.builds_major_part:
        return False
    if proc.code != ProcessCode.PAINTING:
        return True
    # Painting only claims it for the coating lines picked at registration.
    return order.product.painting_operations.filter(process=proc).exists()


def _components_for_process(order, proc):
    """Components of this order that have work at the given process, either
    through a master-data operation set for that process, or as their
    primary process."""
    op_ids = ComponentOperation.objects.filter(
        component__product=order.product, process=proc, is_active=True,
    ).values_list("component_id", flat=True)
    primary_ids = ProductComponent.objects.filter(
        product=order.product, primary_process=proc,
    ).values_list("pk", flat=True)
    ids = set(op_ids) | set(primary_ids)
    return ProductComponent.objects.filter(pk__in=ids).select_related(
        "primary_process", "primary_operation"
    ).order_by("sequence")


@operator_only
def process_list(request, production_id):
    """Process picker: Bending / Pressing / Welding / Painting / PDI & Dispatch."""
    order = _order(production_id)
    sync_order_components(order)
    assigned = _assigned_process(request)
    ordered_processes = order.ordered_processes
    if assigned:
        ordered_processes = [pp for pp in ordered_processes if pp.process_id == assigned.pk]
    processes = [
        {"process": pp.process, "status": pp.status,
         "count": (_components_for_process(order, pp.process).count()
                   + (1 if _major_part_applies(order, pp.process) else 0)),
         "major": _major_part_applies(order, pp.process)}
        for pp in ordered_processes
    ]
    return render(request, "operator/processes.html", _op_context(
        request, order=order, processes=processes, page_title="Select Process",
    ))


@operator_only
def process_components(request, production_id, process):
    """Sub parts assigned to one process, for one order."""
    order = _order(production_id)
    sync_order_components(order)
    proc = get_object_or_404(Process, code=process.upper())
    _check_process_access(request, proc)
    components = _components_for_process(order, proc)
    tracked = order.components.filter(component__in=components).select_related(
        "component__primary_process", "component__primary_operation"
    ).order_by("component__sequence")

    pp = order.processes.filter(process=proc).first()
    rows = []
    if _major_part_applies(order, proc):
        # The major part leads, because this process works on the assembly.
        rows.append({"item": MajorPart(order.product), "is_major": True,
                     **_part_progress(order, pp, None)})
    rows += [
        {"item": pc.component, "is_major": False,
         **_part_progress(order, pp, pc.component)}
        for pc in tracked
    ]

    return render(request, "operator/process_components.html", _op_context(
        request, order=order, process=proc, rows=rows,
        stage_groups=_stage_groups(order, proc, rows),
        page_title=f"{proc.name} - Components",
    ))


def _stage_groups(order, proc, rows):
    """
    For a stage-wise process, the parts welded together at each stage, with the
    photo of what they should look like once joined.
    """
    if not proc.requires_stages:
        return []

    by_component = {r["item"].pk: r for r in rows if not r["is_major"]}
    assemblies = {
        a.stage_id: a
        for a in StageAssembly.objects.filter(product=order.product).select_related("stage")
    }

    groups = []
    for stage in proc.stage_list:
        booked = ComponentOperation.objects.filter(
            component__product=order.product, process=proc, stage=stage, is_active=True,
        ).select_related("component").order_by("sequence", "id")
        parts = [by_component[co.component_id] for co in booked if co.component_id in by_component]
        if not parts:
            continue
        groups.append({"stage": stage, "assembly": assemblies.get(stage.pk), "parts": parts})
    return groups


@operator_only
def component_operations(request, production_id, part_number):
    """Operation picker for one component."""
    order = _order(production_id)
    sync_order_components(order)
    component = get_object_or_404(
        ProductComponent, product=order.product, part_number=part_number
    )
    production_component = order.components.filter(component=component).first()

    # The picker follows the order's routing, and enriches each step with the
    # component-specific operation when master data defines one.
    component_ops = {
        co.process_id: co
        for co in component.component_operations.select_related(
            "process", "operation", "machine"
        ).filter(is_active=True)
    }
    # The Primary Process / Operation set on the component in master data.
    primary_op = component.primary_operation
    primary_process = component.primary_process or (primary_op.process if primary_op else None)

    operations = []
    seen = set()
    for pp in order.ordered_processes:
        co = component_ops.get(pp.process_id)
        if co:
            operation = co.operation
        elif primary_op and primary_process and pp.process_id == primary_process.pk:
            operation = primary_op
        else:
            operation = pp.routing_step.operation if pp.routing_step else None
        operations.append({
            "co": co, "process": pp.process,
            "operation": operation,
            "status": pp.status, "available": True,
        })
        seen.add(pp.process_id)

    # Component operations configured outside the order's routing stay visible.
    for process_id, co in component_ops.items():
        if process_id in seen:
            continue
        operations.append({
            "co": co, "process": co.process, "operation": co.operation,
            "status": ProcessStatus.NOT_STARTED, "available": False,
        })

    if primary_process and primary_process.pk not in seen and primary_process.pk not in component_ops:
        operations.append({
            "co": None, "process": primary_process, "operation": primary_op,
            "status": ProcessStatus.NOT_STARTED, "available": False,
        })

    return render(request, "operator/operations.html", _op_context(
        request, order=order, component=component,
        production_component=production_component, operations=operations,
        page_title=component.part_number,
    ))


@operator_only
def operation_detail(request, production_id, part_number, process):
    """Process Details: material, dimensions, machine, fixture, instructions, drawing."""
    order = _order(production_id)
    item, component = _work_item(order, part_number)
    proc = get_object_or_404(Process, code=process.upper())
    _check_process_access(request, proc)
    co = ComponentOperation.objects.filter(
        component=component, process=proc
    ).select_related("operation", "machine", "drawing").prefetch_related(
        "instructions"
    ).first() if component else None
    pp = order.processes.filter(process=proc).first()

    drawings = operator_documents(
        product=order.product, component=component, process=proc,
        operation=co.operation if co else None,
        doc_types=[DocumentType.DRAWING],
    )
    doc_pk = request.GET.get("doc")
    selected_drawing = (
        drawings.filter(pk=doc_pk).first() if doc_pk and doc_pk.isdigit() else None
    ) or drawings.first()

    return render(request, "operator/operation_detail.html", _op_context(
        request, order=order, component=item, process=proc, co=co, pp=pp,
        machine=(co.machine if co and co.machine else None) or (pp.machine if pp else None),
        instructions=co.instructions.all() if co else [],
        spec_values=co.spec_values if co else [],
        drawings=drawings, drawing=selected_drawing,
        show_drawing=selected_drawing is not None and bool(request.GET.get("doc")),
        page_title=f"{item.part_number} - {proc.name}",
    ))


# ==========================================================================
# Checksheet
# ==========================================================================
@operator_only
def checksheet(request, production_id, part_number, process):
    order = _order(production_id)
    item, component = _work_item(order, part_number)
    proc = get_object_or_404(Process, code=process.upper())
    _check_process_access(request, proc)
    pp = order.processes.filter(process=proc).first()
    co = ComponentOperation.objects.filter(
        component=component, process=proc
    ).first() if component else None
    # The major part has no component operation, so it falls back to the
    # process's own operation - which is what the master checklist is built on.
    operation = (co.operation if co else None) or proc.default_operation

    parameters = list(checksheet_parameters(
        component=component, operation=operation,
        product=order.product, process=proc, checksheet_only=True,
    ))
    if not parameters:
        parameters = list(checksheet_parameters(
            component=component, operation=operation,
            product=order.product, process=proc,
        ))

    if request.method == "POST":
        from apps.quality.models import InspectionType
        from apps.quality.services import submit_inspection

        rows = []
        for param in parameters:
            actual = request.POST.get(f"actual_{param.pk}")
            if actual in (None, ""):
                continue
            rows.append({
                "parameter_id": param.pk, "parameter_name": param.name,
                "specification": param.specification,
                "lower_limit": param.lower_limit, "upper_limit": param.upper_limit,
                "actual_value": actual, "sequence": param.sequence,
            })
        if not rows:
            messages.error(request, "Enter at least one actual value.")
        else:
            inspection = submit_inspection(
                production_order=order, production_process=pp, process=proc,
                component=component, operation=co.operation if co else None,
                rows=rows, inspector=request.user,
                inspection_type=InspectionType.CHECKSHEET,
                remarks=request.POST.get("remark", ""), request=request,
            )
            if inspection.status == "FAIL":
                messages.error(
                    request,
                    "Checksheet recorded as FAIL. Inform your supervisor - "
                    "this operation is on QC hold.",
                )
                return redirect("portal:op_checksheet", production_id=order.production_id,
                                part_number=item.part_number, process=proc.slug)
            return redirect("portal:op_counter", production_id=order.production_id,
                            part_number=item.part_number, process=proc.slug)

    return render(request, "operator/checksheet.html", _op_context(
        request, order=order, component=item, process=proc,
        parameters=parameters, page_title=f"{proc.name} Checksheet",
    ))


@operator_only
def stage_checksheet(request, production_id, process, sequence):
    """
    One checksheet for a whole welding stage.

    A stage is signed off as an assembly, so the parts joined at it carry no
    checksheet of their own - there is a single sheet per stage, per product.
    """
    order = _order(production_id)
    proc = get_object_or_404(Process, code=process.upper())
    _check_process_access(request, proc)
    if not proc.requires_stages:
        raise Http404(f"{proc.name} is not run stage-wise.")

    stage = get_object_or_404(
        OperationStage, process=proc, operation__isnull=True, sequence=sequence
    )
    pp = order.processes.filter(process=proc).first()
    operation = proc.default_operation

    parameters = list(checksheet_parameters(
        product=order.product, operation=operation, stage=stage,
        process=proc, checksheet_only=True,
    ))

    if request.method == "POST":
        from apps.quality.models import InspectionType
        from apps.quality.services import submit_inspection

        rows = []
        for param in parameters:
            actual = request.POST.get(f"actual_{param.pk}")
            if actual in (None, ""):
                continue
            rows.append({
                "parameter_id": param.pk, "parameter_name": param.name,
                "specification": param.specification,
                "lower_limit": param.lower_limit, "upper_limit": param.upper_limit,
                "actual_value": actual, "sequence": param.sequence,
            })
        if not rows:
            messages.error(request, "Enter at least one actual value.")
        else:
            inspection = submit_inspection(
                production_order=order, production_process=pp, process=proc,
                component=None, operation=operation, stage=stage,
                rows=rows, inspector=request.user,
                inspection_type=InspectionType.CHECKSHEET,
                remarks=request.POST.get("remark", ""), request=request,
            )
            if inspection.status == "FAIL":
                messages.error(
                    request,
                    f"{stage.name} checksheet recorded as FAIL. Inform your "
                    f"supervisor - this stage is on QC hold.",
                )
            else:
                messages.success(request, f"{stage.name} checksheet recorded.")
            return redirect("portal:op_process_components",
                            production_id=order.production_id, process=proc.slug)

    assembly = StageAssembly.objects.filter(product=order.product, stage=stage).first()
    parts = ProductComponent.objects.filter(
        component_operations__process=proc,
        component_operations__stage=stage,
        component_operations__is_active=True,
        product=order.product,
    ).distinct().order_by("sequence")

    return render(request, "operator/stage_checksheet.html", _op_context(
        request, order=order, process=proc, stage=stage, parameters=parameters,
        assembly=assembly, parts=parts,
        page_title=f"{stage.name} Checksheet",
    ))


# ==========================================================================
# Production counter
# ==========================================================================
@operator_only
def counter(request, production_id, part_number, process):
    order = _order(production_id)
    item, component = _work_item(order, part_number)
    proc = get_object_or_404(Process, code=process.upper())
    _check_process_access(request, proc)
    pp = order.processes.filter(process=proc).first()
    co = ComponentOperation.objects.filter(
        component=component, process=proc
    ).first() if component else None

    if pp is None:
        messages.error(request, f"{order.production_id} is not routed through {proc.name}.")
        return redirect("portal:op_components", production_id=order.production_id)

    progress = _part_progress(order, pp, component)

    if request.method == "POST":
        from apps.production.services import submit_production_count

        profile = getattr(request.user, "profile", None)
        try:
            input_quantity = int(request.POST.get("input_quantity") or 0)
            # Work picks up from what is still pending for this part here.
            if input_quantity > progress["pending_quantity"]:
                raise ValidationError(
                    f"Input ({input_quantity}) is more than the {progress['pending_quantity']} "
                    f"still pending for {item.part_number} at {proc.name}."
                )
            count = submit_production_count(
                production_process=pp,
                input_quantity=input_quantity,
                good_quantity=int(request.POST.get("good_quantity") or 0),
                rework_quantity=int(request.POST.get("rework_quantity") or 0),
                reject_quantity=int(request.POST.get("reject_quantity") or 0),
                pending_quantity=int(request.POST.get("pending_quantity") or 0),
                component=component,
                operation=co.operation if co else None,
                machine=(profile.machine if profile else None) or pp.machine,
                operator=request.user,
                shift=profile.shift if profile else None,
                remarks=request.POST.get("remarks", ""),
                actor=request.user, request=request,
            )
            return redirect(
                f"/operator/{order.production_id}/{item.part_number}/"
                f"{proc.slug}/success/?count={count.pk}"
            )
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    return render(request, "operator/counter.html", _op_context(
        request, order=order, component=item, process=proc, pp=pp, progress=progress,
        page_title="Production Counter",
    ))


@operator_only
def success(request, production_id, part_number, process):
    from apps.production.models import ProductionCount

    order = _order(production_id)
    item, _component = _work_item(order, part_number)
    proc = get_object_or_404(Process, code=process.upper())
    count = ProductionCount.objects.filter(pk=request.GET.get("count")).first()
    pp = order.processes.filter(process=proc).first()

    return render(request, "operator/success.html", _op_context(
        request, order=order, component=item, process=proc, count=count,
        progress=_part_progress(order, pp, _component),
        page_title="Production Updated",
    ))


# ==========================================================================
# Kiosk lock
# ==========================================================================
@operator_only
def unlock(request):
    """
    Release an operator from the Production Counter screen.

    The code is checked here rather than in the browser, so it never appears
    in the page source.  Every attempt is audited - a wrong code on the shop
    floor is worth seeing.
    """
    from django.conf import settings
    from django.http import JsonResponse

    from apps.audit.services import record_audit
    from apps.core.constants import AuditAction

    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "POST required."}, status=405)

    supplied = (request.POST.get("code") or "").strip()
    expected = str(settings.OPERATOR_EXIT_CODE)
    ok = compare_digest(supplied, expected)

    record_audit(
        user=request.user, request=request, module="Operator",
        action=AuditAction.OVERRIDE if ok else AuditAction.UPDATE,
        reason="Counter screen unlocked" if ok else "Wrong unlock code entered",
        object_label=request.POST.get("context", "Production Counter"),
        new_value={"granted": ok},
    )
    if not ok:
        return JsonResponse({"ok": False, "error": "Incorrect code."}, status=403)
    return JsonResponse({"ok": True})


# ==========================================================================
# Documents
# ==========================================================================
@operator_only
def documents(request, doc_type):
    """Operators only ever see approved, effective revisions."""
    doc_type = doc_type.upper()
    if doc_type not in {str(t) for t in OPERATOR_DOCUMENT_TYPES}:
        raise PermissionDenied("That document category is not available to operators.")

    production_id = (request.GET.get("pid") or "").strip().upper()
    order = ProductionOrder.objects.filter(production_id=production_id).first()
    part_number = request.GET.get("part")
    component = None
    if order and part_number:
        component = ProductComponent.objects.filter(
            product=order.product, part_number=part_number
        ).first()

    docs = operator_documents(
        product=order.product if order else None,
        component=component,
        doc_types=[doc_type],
    )
    selected = docs.filter(pk=request.GET.get("doc")).first() or docs.first()

    label = dict(DocumentType.choices).get(doc_type, doc_type.title())
    return render(request, "operator/documents.html", _op_context(
        request, docs=docs, selected=selected, doc_type=doc_type, doc_label=label,
        order=order, component=component,
        assigned=selectors.operator_assigned_orders(request.user, limit=8),
        page_title=label,
    ))
