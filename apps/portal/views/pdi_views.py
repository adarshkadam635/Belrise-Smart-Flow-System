"""PDI & Dispatch Sub Admin portal."""
from __future__ import annotations

import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.constants import (
    DispatchStatus,
    DocumentType,
    PackingStatus,
    PDIStatus,
    RoleCode,
)
from apps.core.permissions import role_required
from apps.dispatch.models import DispatchOrder, Shipment, Transporter
from apps.documents.models import Document
from apps.inventory.models import FinishedGoods
from apps.master_data.models import Customer, Product
from apps.pdi.models import PackingOrder, PackingPackage, PDIOrder
from apps.production.models import ProductionOrder
from apps.quality.models import NCR, Inspection, InspectionType, Rejection
from apps.reporting import selectors

from .shared import apply_choice_filters, crumbs, export_dispatch, paginate, search_filter, url

PDI_ROLES = (RoleCode.PDI_SUB_ADMIN, RoleCode.QUALITY_USER, RoleCode.MANAGEMENT_USER)


def pdi_required(view):
    return role_required(*PDI_ROLES)(view)


def pdi_checklist_for(product):
    """
    The PDI checklist the Master Data Admin built for this product.

    Falls back to the generic list below only while a product has no checklist
    of its own, so a new product is never left with a blank inspection screen.
    """
    from apps.core.constants import ProcessCode
    from apps.master_data.models import Process
    from apps.quality.services import checksheet_parameters

    pdi_process = Process.objects.filter(code=ProcessCode.PDI).first()
    rows = checksheet_parameters(
        product=product,
        operation=pdi_process.default_operation if pdi_process else None,
        process=pdi_process, checksheet_only=True,
    )
    built = [
        {
            "parameter": row.name,
            "specification": row.specification or row.limits_label,
            "lower_limit": row.lower_limit,
            "upper_limit": row.upper_limit,
        }
        for row in rows
    ]
    return built or [dict(item) for item in DEFAULT_PDI_CHECKLIST]


DEFAULT_PDI_CHECKLIST = [
    {"parameter": "Dimension", "specification": "As per drawing"},
    {"parameter": "Surface Finish", "specification": "Ra ≤ 3.2"},
    {"parameter": "Paint Quality", "specification": "No Defects"},
    {"parameter": "Function Test", "specification": "As per spec"},
    {"parameter": "Visual Inspection", "specification": "No Damage"},
    {"parameter": "Packaging", "specification": "As per packing standard"},
    {"parameter": "Quantity", "specification": "As per order"},
    {"parameter": "Label", "specification": "Correct & legible"},
    {"parameter": "Customer Requirement", "specification": "Met"},
]


# ==========================================================================
# Dashboard
# ==========================================================================
@pdi_required
def dashboard(request):
    data = selectors.pdi_dashboard()
    status = data["dispatch_status"]

    return render(request, "pdi/dashboard.html", {
        "kpis": [
            {"label": "Finished Goods", "value": f"{data['finished_goods']:,}",
             "icon_name": "boxes", "tone": "green"},
            {"label": "Pending PDI", "value": f"{data['pending_pdi']:,}",
             "icon_name": "clipboard-check", "tone": "blue"},
            {"label": "PDI Pass Rate", "value": f"{data['pdi_pass_rate']}%",
             "icon_name": "shield-check", "tone": "green"},
            {"label": "Pending Dispatch", "value": f"{data['pending_dispatch_qty']:,}",
             "icon_name": "truck", "tone": "amber"},
        ],
        "data": data,
        "trend_json": json.dumps({
            "labels": data["pdi_trend"]["labels"],
            "target": data["pdi_trend"]["pdi_completed"],
            "actual": data["pdi_trend"]["dispatched"],
        }),
        "status_json": json.dumps({
            "labels": ["Delivered", "In Transit", "Pending", "Delayed"],
            "values": [status["delivered"], status["in_transit"],
                       status["pending"], status["delayed"]],
            "colors": ["#16A34A", "#2563EB", "#F59E0B", "#EF4444"],
        }),
        "today": timezone.localdate(),
        "page_title": "PDI Dashboard",
        "crumbs": crumbs(("Dashboard", None)),
    })


# ==========================================================================
# Finished goods
# ==========================================================================
@pdi_required
def finished_goods(request):
    qs = FinishedGoods.objects.select_related(
        "production_order__product", "product", "batch", "location"
    )
    qs = search_filter(qs, request, [
        "production_order__production_id", "product__name", "batch__lot_number",
    ])
    qs = apply_choice_filters(qs, request, {"product": "product_id"})

    totals = qs.aggregate(
        finished=Sum("finished_quantity"), allocated=Sum("allocated_quantity"),
        dispatched=Sum("dispatched_quantity"),
    )
    finished_total = totals["finished"] or 0
    allocated = totals["allocated"] or 0
    dispatched = totals["dispatched"] or 0

    page, querystring = paginate(request, qs)
    return render(request, "pdi/finished_goods.html", {
        "page_obj": page, "querystring": querystring,
        "products": Product.objects.active(),
        "totals": {
            "finished": finished_total,
            "available": max(finished_total - allocated - dispatched, 0),
            "allocated": allocated, "in_dispatch": dispatched,
        },
        "page_title": "Finished Goods",
        "crumbs": crumbs(("Finished Goods", None), ("Inventory", None)),
    })


# ==========================================================================
# PDI orders
# ==========================================================================
@pdi_required
def pdi_orders(request):
    tab = request.GET.get("tab", "all")
    qs = PDIOrder.objects.select_related("production_order", "product", "customer")
    tab_map = {
        "pending": PDIStatus.PENDING, "inspection": PDIStatus.IN_INSPECTION,
        "approved": PDIStatus.APPROVED, "rejected": PDIStatus.REJECTED,
    }
    if tab in tab_map:
        qs = qs.filter(status=tab_map[tab])
    qs = search_filter(qs, request, ["pdi_id", "production_order__production_id", "product__name"])

    counts = {"all": PDIOrder.objects.count()}
    for key, value in tab_map.items():
        counts[key] = PDIOrder.objects.filter(status=value).count()

    page, querystring = paginate(request, qs)
    return render(request, "pdi/orders.html", {
        "page_obj": page, "querystring": querystring, "tab": tab, "counts": counts,
        "page_title": "PDI Orders",
        "crumbs": crumbs(("PDI", None), ("PDI Orders", None)),
    })


@pdi_required
def pdi_order_create(request):
    error = ""
    if request.method == "POST":
        from apps.pdi.services import create_pdi_order

        order = ProductionOrder.objects.filter(
            production_id=(request.POST.get("production_id") or "").strip().upper()
        ).first()
        if order is None:
            error = "Enter a valid Production ID."
        else:
            try:
                pdi = create_pdi_order(
                    production_order=order,
                    quantity=int(request.POST.get("quantity") or order.completed_quantity),
                    actor=request.user, request=request,
                )
                messages.success(request, f"{pdi.pdi_id} created.")
                return redirect("portal:pdi_inspection", pdi_id=pdi.pdi_id)
            except ValidationError as exc:
                error = "; ".join(exc.messages)

    return render(request, "pdi/order_create.html", {
        "error": error,
        "orders": ProductionOrder.objects.order_by("-created_at").select_related("product")[:50],
        "page_title": "Create PDI Order",
        "crumbs": crumbs(("PDI", None), ("PDI Orders", url("pdi_orders")),
                         ("Create PDI Order", None)),
    })


@pdi_required
def pdi_inspection_list(request):
    qs = PDIOrder.objects.select_related("production_order", "product", "inspection").filter(
        status__in=[PDIStatus.PENDING, PDIStatus.IN_INSPECTION]
    )
    qs = search_filter(qs, request, ["pdi_id", "production_order__production_id"])
    page, querystring = paginate(request, qs)
    return render(request, "pdi/inspection_list.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "PDI Inspection",
        "crumbs": crumbs(("PDI", None), ("PDI Inspection", None)),
    })


@pdi_required
def pdi_inspection(request, pdi_id):
    pdi = get_object_or_404(
        PDIOrder.objects.select_related("production_order", "product", "customer", "batch"),
        pdi_id=pdi_id,
    )
    inspection = getattr(pdi, "inspection", None)
    template = pdi_checklist_for(pdi.product)

    if request.method == "POST":
        from apps.pdi.services import submit_pdi_inspection

        rows = []
        for index, item in enumerate(template):
            actual = request.POST.get(f"actual_{index}")
            if actual in (None, ""):
                continue
            # Limits come from the master checklist, never from the browser.
            rows.append({
                "parameter": item["parameter"],
                "specification": item["specification"],
                "lower_limit": item.get("lower_limit"),
                "upper_limit": item.get("upper_limit"),
                "actual_value": actual,
            })
        if not rows:
            messages.error(request, "Record at least one checklist result.")
        else:
            submit_pdi_inspection(
                pdi, rows=rows, inspector=request.user,
                remarks=request.POST.get("remarks", ""), request=request,
            )
            messages.success(request, f"Inspection recorded for {pdi.pdi_id}.")
            return redirect("portal:pdi_approval", pdi_id=pdi.pdi_id)

    existing = {}
    if inspection:
        existing = {i.parameter: i for i in inspection.items.all()}

    checklist = []
    for index, item in enumerate(template):
        row = dict(item)
        row["index"] = index
        stored = existing.get(item["parameter"])
        row["actual_value"] = stored.actual_value if stored else ""
        row["result"] = stored.result if stored else ""
        checklist.append(row)

    return render(request, "pdi/inspection.html", {
        "pdi": pdi, "inspection": inspection, "checklist": checklist,
        "page_title": f"Inspection {pdi.pdi_id}",
        "crumbs": crumbs(("PDI", None), ("Inspection", url("pdi_inspection_list")),
                         (pdi.pdi_id, None)),
    })


@pdi_required
def pdi_approval_list(request):
    qs = PDIOrder.objects.select_related("production_order", "product", "inspection").filter(
        status__in=[PDIStatus.IN_INSPECTION, PDIStatus.APPROVED, PDIStatus.REJECTED]
    )
    page, querystring = paginate(request, qs)
    return render(request, "pdi/approval_list.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "PDI Approval",
        "crumbs": crumbs(("PDI", None), ("PDI Approval", None)),
    })


@pdi_required
def pdi_approval(request, pdi_id):
    pdi = get_object_or_404(
        PDIOrder.objects.select_related("production_order", "product").prefetch_related(
            "approvals__actor"
        ),
        pdi_id=pdi_id,
    )

    if request.method == "POST":
        from apps.pdi.services import approve_pdi, reject_pdi, review_pdi

        action = request.POST.get("action")
        comments = request.POST.get("comments", "")
        try:
            if action == "review":
                review_pdi(pdi, reviewer=request.user, comments=comments, request=request)
                messages.info(request, f"{pdi.pdi_id} reviewed.")
            elif action == "approve":
                approve_pdi(pdi, approver=request.user, comments=comments, request=request)
                messages.success(request, f"{pdi.pdi_id} approved - ready for packing.")
            elif action == "reject":
                reject_pdi(pdi, approver=request.user, comments=comments, request=request)
                messages.warning(request, f"{pdi.pdi_id} rejected.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("portal:pdi_approval", pdi_id=pdi.pdi_id)

    return render(request, "pdi/approval.html", {
        "pdi": pdi, "inspection": getattr(pdi, "inspection", None),
        "approvals": pdi.approvals.order_by("sequence"),
        "page_title": f"Approval {pdi.pdi_id}",
        "crumbs": crumbs(("PDI", None), ("Approval", url("pdi_approval_list")), (pdi.pdi_id, None)),
    })


# ==========================================================================
# Packing
# ==========================================================================
@pdi_required
def packing_orders(request):
    tab = request.GET.get("tab", "all")
    qs = PackingOrder.objects.select_related("production_order", "product")
    tab_map = {
        "pending": PackingStatus.PENDING, "packing": PackingStatus.IN_PACKING,
        "completed": PackingStatus.COMPLETED,
    }
    if tab in tab_map:
        qs = qs.filter(status=tab_map[tab])
    qs = search_filter(qs, request, ["packing_id", "production_order__production_id"])

    counts = {"all": PackingOrder.objects.count()}
    for key, value in tab_map.items():
        counts[key] = PackingOrder.objects.filter(status=value).count()

    page, querystring = paginate(request, qs)
    return render(request, "pdi/packing_orders.html", {
        "page_obj": page, "querystring": querystring, "tab": tab, "counts": counts,
        "page_title": "Packing Orders",
        "crumbs": crumbs(("Packing", None), ("Packing Orders", None)),
    })


@pdi_required
def packing_create(request):
    error = ""
    if request.method == "POST":
        from apps.pdi.services import create_packing_order

        order = ProductionOrder.objects.filter(
            production_id=(request.POST.get("production_id") or "").strip().upper()
        ).first()
        if order is None:
            error = "Enter a valid Production ID."
        else:
            try:
                packing = create_packing_order(
                    production_order=order,
                    quantity=int(request.POST.get("quantity") or 0),
                    package_type=request.POST.get("package_type") or "Carton Box",
                    units_per_package=int(request.POST.get("units_per_package") or 50),
                    actor=request.user, request=request,
                )
                messages.success(request, f"{packing.packing_id} created with labels generated.")
                return redirect("portal:packing_detail", packing_id=packing.packing_id)
            except ValidationError as exc:
                error = "; ".join(exc.messages)

    approved = PDIOrder.objects.filter(status=PDIStatus.APPROVED).select_related(
        "production_order__product"
    )
    return render(request, "pdi/packing_create.html", {
        "error": error, "approved": approved,
        "page_title": "Create Packing Order",
        "crumbs": crumbs(("Packing", None), ("Packing Orders", url("packing_orders")),
                         ("Create Packing Order", None)),
    })


@pdi_required
def packing_detail(request, packing_id):
    packing = get_object_or_404(
        PackingOrder.objects.select_related("production_order", "product").prefetch_related(
            "packages"
        ),
        packing_id=packing_id,
    )

    if request.method == "POST":
        from apps.pdi.services import complete_packing, generate_packages, mark_package_packed

        action = request.POST.get("action")
        try:
            if action == "generate":
                generate_packages(packing, actor=request.user)
                messages.success(request, "Labels regenerated.")
            elif action == "pack":
                package = get_object_or_404(
                    PackingPackage, pk=request.POST.get("package"), packing_order=packing
                )
                mark_package_packed(package, actor=request.user, request=request)
            elif action == "complete":
                complete_packing(packing, actor=request.user, request=request)
                messages.success(request, f"{packing.packing_id} completed.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("portal:packing_detail", packing_id=packing.packing_id)

    from apps.core.barcode import barcode_data_uri, qr_data_uri

    packages = []
    for package in packing.packages.all():
        packages.append({
            "obj": package,
            "qr": qr_data_uri(package.qr_payload or package.label_code),
            "barcode": barcode_data_uri(package.package_no.replace("-", "")),
        })

    return render(request, "pdi/packing_detail.html", {
        "packing": packing, "packages": packages,
        "page_title": packing.packing_id,
        "crumbs": crumbs(("Packing", None), ("Packing Details", None), (packing.packing_id, None)),
    })


# ==========================================================================
# Dispatch
# ==========================================================================
@pdi_required
def dispatch_orders(request):
    tab = request.GET.get("tab", "all")
    qs = DispatchOrder.objects.select_related("customer", "transporter").prefetch_related("items")
    tab_map = {
        "planned": DispatchStatus.PLANNED, "transit": DispatchStatus.IN_TRANSIT,
        "delivered": DispatchStatus.DELIVERED, "delayed": DispatchStatus.DELAYED,
    }
    if tab in tab_map:
        qs = qs.filter(status=tab_map[tab])
    qs = search_filter(qs, request, ["dispatch_id", "customer__name", "vehicle_number"])

    counts = {"all": DispatchOrder.objects.count()}
    for key, value in tab_map.items():
        counts[key] = DispatchOrder.objects.filter(status=value).count()

    page, querystring = paginate(request, qs)
    return render(request, "pdi/dispatch_orders.html", {
        "page_obj": page, "querystring": querystring, "tab": tab, "counts": counts,
        "page_title": "Dispatch Orders",
        "crumbs": crumbs(("Dispatch", None), ("Dispatch Orders", None)),
    })


@pdi_required
def dispatch_create(request):
    from apps.dispatch.services import create_dispatch_order, release_check

    error = ""
    blocking = []
    production_id = (request.GET.get("production_id") or "").strip().upper()
    candidate = ProductionOrder.objects.filter(production_id=production_id).first()
    if candidate:
        blocking = release_check(candidate)

    if request.method == "POST":
        order = ProductionOrder.objects.filter(
            production_id=(request.POST.get("production_id") or "").strip().upper()
        ).first()
        customer = Customer.objects.filter(pk=request.POST.get("customer")).first()
        if order is None or customer is None:
            error = "Select a valid Production ID and customer."
        else:
            packing = order.packing_orders.filter(status=PackingStatus.COMPLETED).first()
            try:
                dispatch = create_dispatch_order(
                    customer=customer,
                    items=[{
                        "production_order": order,
                        "quantity": int(request.POST.get("quantity") or 0),
                        "packing_order": packing,
                    }],
                    planned_date=request.POST.get("planned_date") or None,
                    vehicle_number=request.POST.get("vehicle_number", ""),
                    transporter=Transporter.objects.filter(
                        pk=request.POST.get("transporter")
                    ).first(),
                    driver_name=request.POST.get("driver_name", ""),
                    driver_contact=request.POST.get("driver_contact", ""),
                    route=request.POST.get("route", ""),
                    remarks=request.POST.get("remarks", ""),
                    actor=request.user, request=request,
                    allow_override=request.POST.get("override") == "on",
                    override_reason=request.POST.get("override_reason", ""),
                )
                messages.success(request, f"{dispatch.dispatch_id} planned.")
                return redirect("portal:dispatch_planning", dispatch_id=dispatch.dispatch_id)
            except ValidationError as exc:
                error = " ".join(exc.messages)

    return render(request, "pdi/dispatch_create.html", {
        "error": error, "blocking": blocking, "candidate": candidate,
        "customers": Customer.objects.active(),
        "transporters": Transporter.objects.filter(is_active=True),
        "ready": ProductionOrder.objects.filter(
            packing_orders__status=PackingStatus.COMPLETED
        ).distinct().select_related("product")[:50],
        "page_title": "Create Dispatch Order",
        "crumbs": crumbs(("Dispatch", None), ("Dispatch Orders", url("dispatch_orders")),
                         ("Create Dispatch Order", None)),
    })


@pdi_required
def dispatch_planning_list(request):
    qs = DispatchOrder.objects.select_related("customer", "transporter").filter(
        status__in=[DispatchStatus.PLANNED, DispatchStatus.LOADED]
    )
    page, querystring = paginate(request, qs)
    return render(request, "pdi/dispatch_planning_list.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "Dispatch Planning",
        "crumbs": crumbs(("Dispatch", None), ("Planning", None)),
    })


@pdi_required
def dispatch_planning(request, dispatch_id):
    dispatch = get_object_or_404(
        DispatchOrder.objects.select_related("customer", "transporter").prefetch_related(
            "items__production_order__product"
        ),
        dispatch_id=dispatch_id,
    )

    if request.method == "POST":
        dispatch.vehicle_number = request.POST.get("vehicle_number", "")
        dispatch.transporter = Transporter.objects.filter(
            pk=request.POST.get("transporter")
        ).first()
        dispatch.driver_name = request.POST.get("driver_name", "")
        dispatch.driver_contact = request.POST.get("driver_contact", "")
        dispatch.route = request.POST.get("route", "")
        dispatch.remarks = request.POST.get("remarks", "")
        if request.POST.get("planned_date"):
            dispatch.planned_date = request.POST["planned_date"]
        dispatch.save()

        from apps.audit.services import record_audit
        from apps.core.constants import AuditAction

        record_audit(action=AuditAction.UPDATE, module="PDI & Dispatch", obj=dispatch,
                     reason="Dispatch plan saved", user=request.user, request=request)
        messages.success(request, "Dispatch plan saved.")
        return redirect("portal:dispatch_planning", dispatch_id=dispatch.dispatch_id)

    return render(request, "pdi/dispatch_planning.html", {
        "dispatch": dispatch,
        "transporters": Transporter.objects.filter(is_active=True),
        "page_title": f"Planning {dispatch.dispatch_id}",
        "crumbs": crumbs(("Dispatch", None), ("Planning", url("dispatch_planning_list")),
                         (dispatch.dispatch_id, None)),
    })


@pdi_required
def shipment_list(request):
    qs = DispatchOrder.objects.select_related("customer", "shipment").exclude(shipment=None)
    page, querystring = paginate(request, qs)
    return render(request, "pdi/shipment_list.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "Shipment",
        "crumbs": crumbs(("Dispatch", None), ("Shipment", None)),
    })


@pdi_required
def shipment(request, dispatch_id):
    dispatch = get_object_or_404(
        DispatchOrder.objects.select_related("customer", "shipment").prefetch_related(
            "items__production_order__product", "items__packing_order"
        ),
        dispatch_id=dispatch_id,
    )
    ship, _ = Shipment.objects.get_or_create(dispatch_order=dispatch)

    if request.method == "POST":
        from apps.dispatch.services import set_dispatch_status

        new_status = request.POST.get("status")
        if new_status in dict(DispatchStatus.choices):
            set_dispatch_status(dispatch, new_status, actor=request.user, request=request,
                                note=request.POST.get("note", ""))
            messages.success(request, f"{dispatch.dispatch_id} marked {new_status.replace('_', ' ').title()}.")
        return redirect("portal:shipment", dispatch_id=dispatch.dispatch_id)

    return render(request, "pdi/shipment.html", {
        "dispatch": dispatch, "shipment": ship,
        "timeline": ship.timeline,
        "statuses": DispatchStatus.choices,
        "page_title": f"Shipment {dispatch.dispatch_id}",
        "crumbs": crumbs(("Dispatch", None), ("Shipment", url("shipment_list")),
                         (dispatch.dispatch_id, None)),
    })


@pdi_required
def dispatch_history(request):
    qs = DispatchOrder.objects.select_related("customer").order_by("-planned_date")
    qs = search_filter(qs, request, ["dispatch_id", "customer__name"])
    qs = apply_choice_filters(qs, request, {"status": "status"})

    export = export_dispatch(
        request, filename="dispatch-history", title="Dispatch History",
        headers=["Date", "Dispatch ID", "Customer", "Vehicle", "Quantity", "Status"],
        rows=[(d.planned_date or "", d.dispatch_id, d.customer.name, d.vehicle_number,
               d.total_quantity, d.get_status_display()) for d in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    return render(request, "pdi/dispatch_history.html", {
        "page_obj": page, "querystring": querystring,
        "statuses": DispatchStatus.choices,
        "page_title": "Dispatch History",
        "crumbs": crumbs(("Dispatch", None), ("Dispatch History", None)),
    })


# ==========================================================================
# Documents / quality / reports / profile
# ==========================================================================
PDI_DOC_TABS = [
    ("PDI Documents", [DocumentType.PDI_DOC]),
    ("Inspection Reports", [DocumentType.INSPECTION_REPORT]),
    ("Packing Documents", [DocumentType.PACKING_DOC, DocumentType.PACKING_STANDARD]),
    ("Dispatch Documents", [DocumentType.DISPATCH_DOC]),
    ("Certificates", [DocumentType.CERTIFICATE]),
    ("Customer Documents", [DocumentType.CUSTOMER_DOC]),
]


@pdi_required
def documents(request):
    tab = request.GET.get("tab", "PDI Documents")
    types = dict(PDI_DOC_TABS).get(tab, [DocumentType.PDI_DOC])
    qs = Document.objects.filter(document_type__in=types).select_related("approved_by")
    qs = search_filter(qs, request, ["document_id", "title"])
    page, querystring = paginate(request, qs)
    return render(request, "pdi/documents.html", {
        "page_obj": page, "querystring": querystring, "tab": tab,
        "doc_tabs": [label for label, _ in PDI_DOC_TABS],
        "page_title": "PDI & Dispatch Documents",
        "crumbs": crumbs(("Documents", None), ("PDI & Dispatch Documents", None)),
    })


@pdi_required
def quality(request):
    tab = request.GET.get("tab", "pdi")
    if tab == "rejection":
        qs = Rejection.objects.select_related("production_order", "reason")
    elif tab == "ncr":
        qs = NCR.objects.select_related("production_order", "process")
    elif tab == "complaints":
        from apps.quality.models import CustomerComplaint

        qs = CustomerComplaint.objects.select_related("customer", "production_order")
    else:
        qs = Inspection.objects.filter(
            inspection_type__in=[InspectionType.FINAL, InspectionType.PDI]
        ).select_related("production_order__product", "inspector")

    qs = search_filter(qs, request, ["production_order__production_id"])
    page, querystring = paginate(request, qs)
    return render(request, "pdi/quality.html", {
        "page_obj": page, "querystring": querystring, "tab": tab,
        "page_title": "Final Quality Inspection",
        "crumbs": crumbs(("Quality", None), ("Final Inspection", None)),
    })


@pdi_required
def reports(request):
    tab = request.GET.get("tab", "pdi")
    data = selectors.pdi_dashboard()
    status = data["dispatch_status"]

    context = {
        "tab": tab, "data": data,
        "trend_json": json.dumps({
            "labels": data["pdi_trend"]["labels"],
            "target": data["pdi_trend"]["pdi_completed"],
            "actual": data["pdi_trend"]["dispatched"],
        }),
        "status_json": json.dumps({
            "labels": ["On Time", "Delayed", "In Transit", "Pending"],
            "values": [status["delivered"], status["delayed"],
                       status["in_transit"], status["pending"]],
            "colors": ["#16A34A", "#EF4444", "#2563EB", "#F59E0B"],
        }),
        "page_title": "PDI & Dispatch Reports",
        "crumbs": crumbs(("Reports", None)),
        "report_tabs": [
            ("pdi", "PDI Report"), ("dispatch", "Dispatch Report"),
            ("pending", "Pending Dispatch"), ("ontime", "On-Time Dispatch"),
            ("customer", "Customer-wise"),
        ],
    }

    if tab == "dispatch":
        rows = DispatchOrder.objects.select_related("customer")[:80]
    elif tab == "pending":
        rows = DispatchOrder.objects.filter(
            status__in=[DispatchStatus.PLANNED, DispatchStatus.LOADED]
        ).select_related("customer")
    elif tab == "ontime":
        rows = DispatchOrder.objects.filter(status=DispatchStatus.DELIVERED).select_related("customer")
    elif tab == "customer":
        rows = Customer.objects.annotate(
            dispatches=Sum("dispatch_orders__items__quantity")
        ).order_by("-dispatches")
    else:
        rows = PDIOrder.objects.select_related("production_order", "product")[:80]

    context["rows"] = rows

    export = export_dispatch(
        request, filename="pdi-dispatch-report", title="PDI & Dispatch Report",
        headers=["Reference", "Production ID / Customer", "Quantity", "Status"],
        rows=[(getattr(r, "pdi_id", None) or getattr(r, "dispatch_id", None) or str(r),
               getattr(r, "production_id", "") or getattr(getattr(r, "customer", None), "name", ""),
               getattr(r, "quantity", None) or getattr(r, "total_quantity", 0),
               getattr(r, "get_status_display", lambda: "")()) for r in rows],
    )
    if export:
        return export

    return render(request, "pdi/reports.html", context)


@pdi_required
def profile(request):
    user = request.user
    if request.method == "POST":
        user.first_name = request.POST.get("first_name", user.first_name)
        user.last_name = request.POST.get("last_name", user.last_name)
        user.email = request.POST.get("email", user.email)
        user.phone = request.POST.get("phone", user.phone)
        user.save()
        messages.success(request, "Profile updated.")
        return redirect("portal:pdi_profile")
    return render(request, "pdi/profile.html", {
        "profile": getattr(user, "profile", None),
        "page_title": "My Profile",
        "crumbs": crumbs(("My Profile", None)),
    })
