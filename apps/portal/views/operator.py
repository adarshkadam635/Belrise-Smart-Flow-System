"""
Machine User / Operator workflow.

Login -> Dashboard -> Scan Production ID -> Product/Assembly -> Components ->
Operation -> Process Details -> Checksheet -> Production Counter -> Success.

Operators only ever see: their assigned work, approved document revisions, and
the five document tabs (Drawing, PFD, PFMEA, Control Plan, Packing Standard).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.barcode import build_production_payload, parse_payload, qr_data_uri
from apps.core.constants import OPERATOR_DOCUMENT_TYPES, DocumentType, ProcessStatus
from apps.core.permissions import is_operator, is_super_admin
from apps.documents.services import operator_documents
from apps.master_data.models import ComponentOperation, Process, ProductComponent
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
    component = get_object_or_404(
        ProductComponent, product=order.product, part_number=part_number
    )
    proc = get_object_or_404(Process, code=process.upper())
    co = ComponentOperation.objects.filter(
        component=component, process=proc
    ).select_related("operation", "machine", "drawing").prefetch_related("instructions").first()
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
        request, order=order, component=component, process=proc, co=co, pp=pp,
        machine=(co.machine if co and co.machine else None) or (pp.machine if pp else None),
        instructions=co.instructions.all() if co else [],
        spec_values=co.spec_values if co else [],
        drawings=drawings, drawing=selected_drawing,
        show_drawing=selected_drawing is not None and bool(request.GET.get("doc")),
        page_title=f"{component.part_number} - {proc.name}",
    ))


# ==========================================================================
# Checksheet
# ==========================================================================
@operator_only
def checksheet(request, production_id, part_number, process):
    order = _order(production_id)
    component = get_object_or_404(
        ProductComponent, product=order.product, part_number=part_number
    )
    proc = get_object_or_404(Process, code=process.upper())
    pp = order.processes.filter(process=proc).first()
    co = ComponentOperation.objects.filter(component=component, process=proc).first()

    parameters = list(checksheet_parameters(
        component=component, operation=co.operation if co else None,
        product=order.product, process=proc, checksheet_only=True,
    ))
    if not parameters:
        parameters = list(checksheet_parameters(
            component=component, operation=co.operation if co else None,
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
                                part_number=component.part_number, process=proc.slug)
            return redirect("portal:op_counter", production_id=order.production_id,
                            part_number=component.part_number, process=proc.slug)

    return render(request, "operator/checksheet.html", _op_context(
        request, order=order, component=component, process=proc,
        parameters=parameters, page_title=f"{proc.name} Checksheet",
    ))


# ==========================================================================
# Production counter
# ==========================================================================
@operator_only
def counter(request, production_id, part_number, process):
    order = _order(production_id)
    component = get_object_or_404(
        ProductComponent, product=order.product, part_number=part_number
    )
    proc = get_object_or_404(Process, code=process.upper())
    pp = order.processes.filter(process=proc).first()
    co = ComponentOperation.objects.filter(component=component, process=proc).first()

    if pp is None:
        messages.error(request, f"{order.production_id} is not routed through {proc.name}.")
        return redirect("portal:op_components", production_id=order.production_id)

    if request.method == "POST":
        from apps.production.services import submit_production_count

        profile = getattr(request.user, "profile", None)
        try:
            count = submit_production_count(
                production_process=pp,
                input_quantity=int(request.POST.get("input_quantity") or 0),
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
                f"/operator/{order.production_id}/{component.part_number}/"
                f"{proc.slug}/success/?count={count.pk}"
            )
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    return render(request, "operator/counter.html", _op_context(
        request, order=order, component=component, process=proc, pp=pp,
        page_title="Production Counter",
    ))


@operator_only
def success(request, production_id, part_number, process):
    from apps.production.models import ProductionCount

    order = _order(production_id)
    component = get_object_or_404(
        ProductComponent, product=order.product, part_number=part_number
    )
    proc = get_object_or_404(Process, code=process.upper())
    count = ProductionCount.objects.filter(pk=request.GET.get("count")).first()

    return render(request, "operator/success.html", _op_context(
        request, order=order, component=component, process=proc, count=count,
        page_title="Production Updated",
    ))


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
