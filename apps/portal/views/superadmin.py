"""Super Admin portal - the full BUDVE SmartFlow information architecture."""
from __future__ import annotations

import json
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import Count, Max, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.constants import (
    ApprovalStatus,
    AuditAction,
    DocumentType,
    InspectionStatus,
    MachineStatus,
    NCRStatus,
    Priority,
    ProcessCode,
    ProcessStatus,
    ProductionOrderStatus,
    RoleCode,
    Severity,
)
from apps.core.permissions import is_super_admin, role_required
from apps.dispatch.models import DispatchOrder
from apps.documents.models import Document
from apps.inventory.models import BatchLot, FinishedGoods, StockMovement
from apps.maintenance.models import MaintenanceHistory, MaintenanceRequest
from apps.master_data.models import (
    Customer,
    DefectType,
    Machine,
    Operation,
    Process,
    Product,
    ProductComponent,
    RawMaterial,
    Routing,
    RoutingStep,
    Supplier,
)
from apps.master_data.services import sync_painting_routing
from apps.pdi.models import PackingOrder, PDIOrder
from apps.production.models import ProductionCount, ProductionOrder, ProductionProcess
from apps.quality.models import CAPA, NCR, Defect, Inspection, Rejection, Rework
from apps.reporting import selectors
from apps.workflow.models import GateOverride, StateTransition, Workflow

from .shared import apply_choice_filters, crumbs, export_dispatch, paginate, search_filter, url

User = get_user_model()

ADMIN_ROLES = (
    RoleCode.SUPER_ADMIN, RoleCode.MASTER_DATA_ADMIN, RoleCode.QUALITY_USER,
    RoleCode.MANAGEMENT_USER, RoleCode.MAINTENANCE_USER,
)


def admin_required(view):
    return role_required(*ADMIN_ROLES)(view)


# ==========================================================================
# Dashboard
# ==========================================================================
@admin_required
def dashboard(request):
    data = selectors.super_admin_dashboard()
    quality = data["quality"]
    trend = data["trend"]

    return render(request, "superadmin/dashboard.html", {
        "kpis": [
            {"label": "Production Orders", "value": data["production_orders"],
             "icon_name": "clipboard-list", "tone": "blue"},
            {"label": "Quality Pass Rate", "value": f"{quality['pass_rate']}%",
             "icon_name": "shield-check", "tone": "green"},
            {"label": "Pending Approvals", "value": data["pending_approvals"],
             "icon_name": "clock", "tone": "amber"},
            {"label": "On-Time Dispatch", "value": f"{data['on_time_dispatch']}%",
             "icon_name": "truck", "tone": "teal"},
            {"label": "Active Machines", "value": data["active_machines"],
             "icon_name": "cpu", "tone": "blue"},
            {"label": "Open NCRs", "value": data["open_ncrs"],
             "icon_name": "file-warning", "tone": "red"},
        ],
        "trend_json": json.dumps({
            "labels": trend["labels"], "target": trend["planned"], "actual": trend["actual"],
        }),
        "quality": quality,
        "quality_json": json.dumps({
            "labels": ["Accepted", "Rework", "Rejected", "Under Inspection"],
            "values": [quality["accepted"], quality["rework"], quality["rejected"],
                       quality["under_inspection"]],
            "colors": ["#16A34A", "#F59E0B", "#EF4444", "#2563EB"],
        }),
        "system_status": data["system_status"],
        "recent_activities": data["recent_activities"],
        "today": timezone.localdate(),
    })


# ==========================================================================
# Master data
# ==========================================================================
MASTER_TABS = [
    ("Process Builder", "mb_home"),
    ("Products", "md_products"), ("Components", "md_components"),
    ("Raw Materials", "md_raw_materials"), ("Machines", "md_machines"),
    ("Processes", "md_processes"), ("Operations", "md_operations"),
    ("BOM", "md_bom"), ("Routing", "md_routing"),
    ("Customers", "md_customers"), ("Suppliers", "md_suppliers"),
]


def _master_context(active: str, title: str, extra: dict) -> dict:
    ctx = {
        "master_tabs": [
            {"label": label, "url": url(name), "active": name == active}
            for label, name in MASTER_TABS
        ],
        "page_title": title,
        "crumbs": crumbs(("Master Data", url("md_products")), (title, None)),
    }
    ctx.update(extra)
    return ctx


def _can_manage_documents(user) -> bool:
    """Product documents are controlled by the Master Data Admin role only."""
    from apps.core.permissions import has_role
    return has_role(user, RoleCode.MASTER_DATA_ADMIN)


def _can_edit_master(user) -> bool:
    from apps.core.permissions import has_role
    return is_super_admin(user) or has_role(user, RoleCode.MASTER_DATA_ADMIN)


@admin_required
def md_products(request):
    qs = Product.objects.select_related("customer").order_by("product_code")
    qs = search_filter(qs, request, ["product_code", "part_number", "name", "category"])
    qs = apply_choice_filters(qs, request, {"category": "category", "customer": "customer_id"})

    export = export_dispatch(
        request, filename="products", title="Product Master",
        headers=["Product Code", "Part Number", "Product Name", "Category", "Customer",
                 "Drawing No.", "Status"],
        rows=[(p.product_code, p.part_number, p.name, p.category,
               p.customer.name if p.customer else "", p.drawing_number, p.status_label)
              for p in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_products.html", _master_context(
        "md_products", "Products", {
            "page_obj": page, "querystring": querystring,
            "categories": Product.objects.exclude(category="")
                .values_list("category", flat=True).distinct().order_by("category"),
            "customers": Customer.objects.active(),
            "can_edit_master": _can_edit_master(request.user),
        },
    ))


@admin_required
def md_product_detail(request, code):
    product = get_object_or_404(
        Product.objects.select_related("customer").prefetch_related(
            "components__primary_process", "documents"
        ),
        product_code=code,
    )
    return render(request, "superadmin/md_product_detail.html", {
        "product": product,
        "bom": product.active_bom,
        "routing": product.active_routing,
        "documents": product.documents.filter(is_active=True).order_by("document_type", "document_id"),
        "orders": product.production_orders.order_by("-created_at")[:10],
        "page_title": product.name,
        "can_edit_master": _can_edit_master(request.user),
        "doc_types": [(t.value, t.label) for t in PRODUCT_DOC_TYPES],
        "can_manage_docs": _can_manage_documents(request.user),
        "delete_blockers": _delete_blockers(product),
        "delete_cascade": _product_cascade(product),
        "crumbs": crumbs(("Master Data", url("md_products")),
                         ("Products", url("md_products")), (product.product_code, None)),
    })


MASTER_WRITE_ROLES = (RoleCode.SUPER_ADMIN, RoleCode.MASTER_DATA_ADMIN)


@role_required(*MASTER_WRITE_ROLES)
def md_product_form(request, code=None):
    """Create or edit a product (Super Admin and Master Data Admin only)."""
    from apps.audit.services import record_audit
    from apps.core.constants import UOM

    instance = get_object_or_404(Product, product_code=code) if code else None
    error = ""
    data = request.POST if request.method == "POST" else None

    if data is not None:
        product_code = (data.get("product_code") or "").strip().upper()
        name = (data.get("name") or "").strip()
        try:
            if not name:
                raise ValidationError("Product name is required.")
            if instance is None:
                if not product_code:
                    raise ValidationError("Product code is required.")
                if Product.objects.filter(product_code__iexact=product_code).exists():
                    raise ValidationError(f"Product code {product_code} already exists.")
            try:
                target = int(data.get("standard_target_qty") or 0)
            except ValueError:
                raise ValidationError("Standard target quantity must be a whole number.")
            if target < 0:
                raise ValidationError("Standard target quantity cannot be negative.")

            product = instance or Product(product_code=product_code, created_by=request.user)
            product.name = name
            product.part_number = (data.get("part_number") or "").strip()
            product.category = (data.get("category") or "").strip()
            product.customer = Customer.objects.filter(pk=data.get("customer") or None).first()
            product.drawing_number = (data.get("drawing_number") or "").strip()
            product.revision_number = (data.get("revision_number") or "").strip()
            product.revision_date = data.get("revision_date") or None
            product.uom = data.get("uom") or UOM.NOS
            product.description = data.get("description", "")
            product.standard_target_qty = target
            if instance:
                product.is_active = data.get("is_active") == "on"
            product.updated_by = request.user
            if request.FILES.get("image"):
                product.image = request.FILES["image"]
            if request.FILES.get("pdi_image"):
                product.pdi_image = request.FILES["pdi_image"]
            product.full_clean(exclude=["created_by", "updated_by"])
            product.save()
            # The painting line is chosen at registration, which is what makes
            # the major part show up under Painting in the process builder.
            product.painting_operations.set(
                Operation.objects.filter(
                    pk__in=data.getlist("painting_operations"),
                    process__code=ProcessCode.PAINTING,
                    is_process_step=True,
                )
            )
            # Ticking a coating line is the whole instruction: the Painting
            # step is routed automatically so it reaches the machine user.
            sync_painting_routing(product, actor=request.user, request=request)
            record_audit(
                user=request.user, request=request, obj=product, module="Master Data",
                action=AuditAction.UPDATE if instance else AuditAction.CREATE,
                new_value={"product_code": product.product_code, "name": product.name},
                reason="Product updated" if instance else "Product created",
            )
            if instance:
                messages.success(request, f"Product {product.product_code} updated.")
                return redirect("portal:md_product_detail", code=product.product_code)
            # A newly registered major product goes straight into its own
            # process list, which is where its sub-parts are added.
            messages.success(
                request,
                f"Product {product.product_code} created. "
                f"Now pick a process and add its sub-parts.",
            )
            return redirect("portal:mb_processes", code=product.product_code)
        except ValidationError as exc:
            error = "; ".join(exc.messages)

    title = f"Edit {instance.product_code}" if instance else "Add Product"
    chosen_painting = (
        [str(pk) for pk in instance.painting_operations.values_list("pk", flat=True)]
        if instance else (data.getlist("painting_operations") if data else [])
    )
    return render(request, "superadmin/md_product_form.html", {
        "instance": instance, "error": error,
        "form": defaultdict(str, data.items() if data else []),
        # Only the coating lines the builder shows as tiles, never Painting's
        # other routable operations (surface prep, curing, ...).
        "painting_operations": Operation.objects.filter(
            process__code=ProcessCode.PAINTING, is_active=True, is_process_step=True
        ).order_by("sequence", "code"),
        "chosen_painting": chosen_painting,
        "customers": Customer.objects.active(), "uoms": UOM.choices,
        "page_title": title,
        "crumbs": crumbs(("Master Data", url("md_products")),
                         ("Products", url("md_products")), (title, None)),
    })


def _delete_blockers(product) -> list[str]:
    """
    Records that keep a product alive.

    These are the PROTECT relations - manufacturing history that a QMS is not
    allowed to lose.  A product carrying any of them is deactivated, not
    deleted.
    """
    from apps.dispatch.models import DispatchItem
    from apps.inventory.models import FinishedGoods
    from apps.pdi.models import PackingOrder, PDIOrder

    checks = [
        ("production order", ProductionOrder.objects.filter(product=product).count()),
        ("PDI order", PDIOrder.objects.filter(product=product).count()),
        ("packing order", PackingOrder.objects.filter(product=product).count()),
        ("finished goods record", FinishedGoods.objects.filter(product=product).count()),
        ("dispatch item", DispatchItem.objects.filter(product=product).count()),
    ]
    return [
        f"{count} {label}{'' if count == 1 else 's'}"
        for label, count in checks if count
    ]


def _product_cascade(product) -> list[str]:
    """What a delete would take with it, so the confirmation is informed."""
    counts = [
        ("sub-part", product.components.count()),
        ("BOM", product.boms.count()),
        ("routing", product.routings.count()),
        ("checksheet row", product.quality_parameters.count()),
        ("document", product.documents.count()),
        ("revision", product.revisions.count()),
    ]
    return [
        f"{count} {label}{'' if count == 1 else 's'}"
        for label, count in counts if count
    ]


@role_required(*MASTER_WRITE_ROLES)
def md_product_delete(request, code):
    """
    Delete a product, or explain why it cannot be deleted.

    The product code has to be typed back to confirm - these screens are used
    on a shop floor and a mis-click must not erase a part master.
    """
    from apps.audit.services import record_audit

    product = get_object_or_404(Product, product_code=code)
    detail = redirect("portal:md_product_detail", code=product.product_code)
    if request.method != "POST":
        return detail

    blockers = _delete_blockers(product)
    if blockers:
        messages.error(
            request,
            f"{product.product_code} cannot be deleted - it still has "
            f"{', '.join(blockers)}. Deactivate it instead to take it out of use "
            f"while keeping its manufacturing history.",
        )
        return detail

    typed = (request.POST.get("confirm") or "").strip()
    if typed.upper() != product.product_code.upper():
        messages.error(
            request,
            f"Type {product.product_code} exactly to confirm the deletion.",
        )
        return detail

    label, cascade = product.product_code, _product_cascade(product)
    record_audit(
        user=request.user, request=request, obj=product, module="Master Data",
        action=AuditAction.DELETE, reason="Product deleted",
        object_label=f"{product.product_code} - {product.name}",
        old_value={"product_code": product.product_code, "name": product.name,
                   "removed_with_it": cascade},
    )
    product.delete()
    messages.success(
        request,
        f"Product {label} deleted"
        + (f", along with its {', '.join(cascade)}." if cascade else "."),
    )
    return redirect("portal:md_products")


@role_required(*MASTER_WRITE_ROLES)
def md_product_deactivate(request, code):
    """Take a product out of use without touching its history."""
    from apps.audit.services import record_audit

    product = get_object_or_404(Product, product_code=code)
    detail = redirect("portal:md_product_detail", code=product.product_code)
    if request.method != "POST":
        return detail

    product.is_active = not product.is_active
    product.updated_by = request.user
    product.save(update_fields=["is_active", "updated_by", "updated_at"])
    record_audit(
        user=request.user, request=request, obj=product, module="Master Data",
        action=AuditAction.UPDATE,
        reason="Product reactivated" if product.is_active else "Product deactivated",
        new_value={"is_active": product.is_active},
    )
    messages.success(
        request,
        f"{product.product_code} "
        f"{'reactivated' if product.is_active else 'deactivated'}.",
    )
    return detail


PRODUCT_DOC_TYPES = [
    DocumentType.DRAWING, DocumentType.PFMEA, DocumentType.PFD,
    DocumentType.PACKING_STANDARD, DocumentType.CONTROL_PLAN,
]


@role_required(RoleCode.MASTER_DATA_ADMIN, allow_super_admin=False)
def md_product_document(request, code):
    """Master data admin attaches or removes a product's controlled documents."""
    from apps.audit.services import record_audit
    from apps.core.utils import next_sequence
    from apps.documents.validators import validate_upload

    product = get_object_or_404(Product, product_code=code)
    back = redirect("portal:md_product_detail", code=product.product_code)
    if request.method != "POST":
        return back

    if request.POST.get("action") == "remove":
        document = get_object_or_404(Document, pk=request.POST.get("document"), product=product)
        document.is_active = False
        document.save(update_fields=["is_active"])
        record_audit(action=AuditAction.UPDATE, module="Master Data", obj=document,
                     user=request.user, request=request, reason="Document removed")
        messages.success(request, f"{document.document_id} removed.")
        return back

    doc_type = request.POST.get("document_type")
    upload = request.FILES.get("file")
    if doc_type not in PRODUCT_DOC_TYPES or not upload:
        messages.error(request, "Choose a document type and a file.")
        return back
    try:
        validate_upload(upload)
        label = DocumentType(doc_type).label
        today = timezone.localdate()
        document = Document.objects.create(
            document_id=next_sequence(Document, "document_id", "DOC"),
            title=(request.POST.get("title") or "").strip() or f"{product.name} - {label}",
            document_type=doc_type,
            revision=(request.POST.get("revision") or "01").strip(),
            product=product, file=upload, created_by=request.user,
            approval_status=ApprovalStatus.APPROVED, approved_by=request.user,
            approved_at=timezone.now(), effective_date=today,
        )
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return back
    record_audit(action=AuditAction.CREATE, module="Master Data", obj=document,
                 user=request.user, request=request, reason=f"{label} added to product")
    messages.success(request, f"{label} added to {product.product_code}.")
    return back


# Drawing, PFMEA, PFD, Packing Standard and Control Plan are product-level only
# (see PRODUCT_DOC_TYPES); sub-parts never carry them.
COMPONENT_DOC_TYPES = [
    DocumentType.WORK_INSTRUCTION,
    DocumentType.FORM,
    DocumentType.SPECIFICATION,
]


@admin_required
def md_component_detail(request, pk):
    """Detail page for a single ProductComponent (sub-part)."""
    component = get_object_or_404(
        ProductComponent.objects.select_related(
            "product", "primary_process", "primary_operation"
        ).prefetch_related("component_operations__operation", "documents"),
        pk=pk,
    )
    return render(request, "superadmin/md_component_detail.html", {
        "component": component,
        "documents": component.documents.filter(is_active=True).order_by("document_type", "document_id"),
        "component_ops": component.component_operations.select_related(
            "process", "operation", "machine"
        ).order_by("sequence"),
        "checksheet": component.quality_parameters.filter(is_checksheet=True)
            .select_related("operation").order_by("sequence", "id"),
        "doc_types": [(t.value, t.label) for t in COMPONENT_DOC_TYPES],
        "can_manage_docs": _can_manage_documents(request.user),
        "can_edit_master": _can_edit_master(request.user),
        # Product-level documents apply to every sub-part of the product.
        "product_documents": component.product.documents.filter(
            is_active=True, component__isnull=True
        ).order_by("document_type", "document_id"),
        "page_title": component.name,
        "crumbs": crumbs(
            ("Master Data", url("md_products")),
            ("Components", url("md_components")),
            (component.part_number, None),
        ),
    })


@role_required(*MASTER_WRITE_ROLES)
def md_component_form(request, pk=None):
    """Create or edit a ProductComponent (sub-part)."""
    from apps.audit.services import record_audit

    instance = get_object_or_404(ProductComponent, pk=pk) if pk else None
    error = ""
    data = request.POST if request.method == "POST" else None

    if data is not None:
        product_id = data.get("product") or None
        part_number = (data.get("part_number") or "").strip()
        name = (data.get("name") or "").strip()
        try:
            if not name:
                raise ValidationError("Component name is required.")
            if not part_number:
                raise ValidationError("Part number is required.")
            product = Product.objects.filter(pk=product_id).first() if product_id else None
            if not product:
                raise ValidationError("A parent product must be selected.")

            # Duplicate check (only on create)
            if instance is None and ProductComponent.objects.filter(
                product=product, part_number__iexact=part_number
            ).exists():
                raise ValidationError(
                    f"Part number {part_number} already exists under {product.product_code}."
                )

            try:
                qty = int(data.get("quantity_per_assembly") or 1)
                seq = int(data.get("sequence") or 1)
            except ValueError:
                raise ValidationError("Quantity and sequence must be whole numbers.")
            if qty < 1:
                raise ValidationError("Quantity per assembly must be at least 1.")

            component = instance or ProductComponent(created_by=request.user)
            component.product = product
            component.part_number = part_number
            component.name = name
            component.quantity_per_assembly = qty
            component.sequence = seq
            component.dimensions = (data.get("dimensions") or "").strip()
            component.material = (data.get("material") or "").strip()
            component.primary_process = Process.objects.filter(
                pk=data.get("primary_process") or None
            ).first()
            component.primary_operation = Operation.objects.filter(
                pk=data.get("primary_operation") or None
            ).first()
            if instance:
                component.is_active = data.get("is_active") == "on"
            component.updated_by = request.user
            if request.FILES.get("image"):
                component.image = request.FILES["image"]
            component.full_clean(exclude=["created_by", "updated_by"])
            component.save()
            record_audit(
                user=request.user, request=request, obj=component, module="Master Data",
                action=AuditAction.UPDATE if instance else AuditAction.CREATE,
                new_value={"part_number": component.part_number, "name": component.name},
                reason="Component updated" if instance else "Component created",
            )
            messages.success(
                request,
                f"Component {component.part_number} {'updated' if instance else 'created'}.",
            )
            return redirect("portal:md_component_detail", pk=component.pk)
        except ValidationError as exc:
            error = "; ".join(exc.messages)

    title = f"Edit {instance.part_number}" if instance else "Add Component"
    preselect_product = request.GET.get("product")  # pre-fill product from product detail page
    return render(request, "superadmin/md_component_form.html", {
        "instance": instance,
        "error": error,
        "form": defaultdict(str, data.items() if data else []),
        "products": Product.objects.active().order_by("product_code"),
        "processes": Process.objects.active(),
        "operations": Operation.objects.select_related("process").order_by("process__sequence", "code"),
        "preselect_product": preselect_product,
        "page_title": title,
        "crumbs": crumbs(
            ("Master Data", url("md_products")),
            ("Components", url("md_components")),
            (title, None),
        ),
    })


@role_required(RoleCode.MASTER_DATA_ADMIN, allow_super_admin=False)
def md_component_document(request, pk):
    """Master data admin attaches or removes a component's controlled documents."""
    from apps.audit.services import record_audit
    from apps.core.utils import next_sequence
    from apps.documents.validators import validate_upload

    component = get_object_or_404(ProductComponent, pk=pk)
    back = redirect("portal:md_component_detail", pk=component.pk)
    if request.method != "POST":
        return back

    if request.POST.get("action") == "remove":
        document = get_object_or_404(Document, pk=request.POST.get("document"), component=component)
        document.is_active = False
        document.save(update_fields=["is_active"])
        record_audit(action=AuditAction.UPDATE, module="Master Data", obj=document,
                     user=request.user, request=request, reason="Component document removed")
        messages.success(request, f"{document.document_id} removed.")
        return back

    doc_type = request.POST.get("document_type")
    upload = request.FILES.get("file")
    if doc_type not in [t.value for t in COMPONENT_DOC_TYPES] or not upload:
        messages.error(request, "Choose a document type and a file.")
        return back
    try:
        validate_upload(upload)
        label = DocumentType(doc_type).label
        today = timezone.localdate()
        document = Document.objects.create(
            document_id=next_sequence(Document, "document_id", "DOC"),
            title=(request.POST.get("title") or "").strip() or f"{component.name} – {label}",
            document_type=doc_type,
            revision=(request.POST.get("revision") or "01").strip(),
            product=component.product,
            component=component,
            file=upload,
            created_by=request.user,
            approval_status=ApprovalStatus.APPROVED,
            approved_by=request.user,
            approved_at=timezone.now(),
            effective_date=today,
        )
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return back
    record_audit(action=AuditAction.CREATE, module="Master Data", obj=document,
                 user=request.user, request=request, reason=f"{label} added to component")
    messages.success(request, f"{label} added to {component.part_number}.")
    return back


@role_required(*MASTER_WRITE_ROLES)
def md_checksheet_add(request, pk):
    """Add a checksheet row (quality parameter) to a component / sub-part."""
    from apps.audit.services import record_audit
    from apps.portal.forms import ChecksheetForm

    component = get_object_or_404(ProductComponent.objects.select_related("product"), pk=pk)
    back = url("md_component_detail", pk)
    form = ChecksheetForm(request.POST or None)
    title = f"Add Checksheet Row to {component.part_number}"
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        row.component, row.product, row.is_checksheet = component, component.product, True
        row.process = component.primary_process
        row.save()
        record_audit(action=AuditAction.CREATE, module="Master Data", obj=row,
                     user=request.user, request=request, reason="Checksheet row added")
        messages.success(request, f"Checksheet row added to {component.part_number}.")
        return redirect(back)
    return render(request, "superadmin/md_form.html", {
        "form": form, "back": back, "page_title": title,
        "crumbs": crumbs(("Master Data", url("md_products")),
                         ("Components", url("md_components")),
                         (component.part_number, back), (title, None)),
    })


@admin_required
def md_components(request):
    qs = ProductComponent.objects.select_related("product", "primary_process", "primary_operation")
    qs = search_filter(qs, request, ["part_number", "name", "product__name"])
    qs = apply_choice_filters(qs, request, {"product": "product_id", "process": "primary_process__code"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_components.html", _master_context(
        "md_components", "Components", {
            "page_obj": page, "querystring": querystring,
            "products": Product.objects.active(), "processes": Process.objects.active(),
            "can_edit_master": _can_edit_master(request.user),
        },
    ))


@admin_required
def md_raw_materials(request):
    qs = RawMaterial.objects.select_related("supplier").order_by("material_code")
    qs = search_filter(qs, request, ["material_code", "name"])
    qs = apply_choice_filters(qs, request, {"type": "material_type"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_raw_materials.html", _master_context(
        "md_raw_materials", "Raw Materials", {
            "page_obj": page, "querystring": querystring,
            "levels": selectors.inventory_levels(),
        },
    ))


@admin_required
def md_machines(request):
    qs = Machine.objects.select_related("process", "plant").order_by("machine_id")
    qs = search_filter(qs, request, ["machine_id", "name", "machine_type", "location"])
    qs = apply_choice_filters(qs, request, {"process": "process__code", "status": "status"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_machines.html", _master_context(
        "md_machines", "Machines", {
            "page_obj": page, "querystring": querystring,
            "processes": Process.objects.active(),
            "statuses": MachineStatus.choices,
            "summary": selectors.machine_status_summary(),
        },
    ))


@admin_required
def md_processes(request):
    qs = Process.objects.annotate(
        machine_count=Count("machines", distinct=True),
        operation_count=Count("operations", distinct=True),
    ).order_by("sequence")
    return render(request, "superadmin/md_processes.html", _master_context(
        "md_processes", "Processes", {"processes": qs},
    ))


@admin_required
def md_operations(request):
    qs = Operation.objects.select_related("process").order_by("process__sequence", "code")
    qs = search_filter(qs, request, ["code", "name"])
    qs = apply_choice_filters(qs, request, {"process": "process__code"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_operations.html", _master_context(
        "md_operations", "Operations", {
            "page_obj": page, "querystring": querystring,
            "processes": Process.objects.active(),
        },
    ))


@admin_required
def md_bom(request):
    product = _selected_product(request)
    bom = product.active_bom if product else None
    return render(request, "superadmin/md_bom.html", _master_context(
        "md_bom", "BOM", {
            "products": Product.objects.active().order_by("product_code"),
            "product": product, "bom": bom,
            "items": bom.items.select_related("material", "alternative_material") if bom else [],
            "revisions": product.boms.order_by("-effective_date") if product else [],
        },
    ))


@admin_required
def md_routing(request):
    product = _selected_product(request)
    routing = product.active_routing if product else None
    next_revision = f"{(product.routings.count() + 1):02d}" if product else "01"
    return render(request, "superadmin/md_routing.html", _master_context(
        "md_routing", "Routing", {
            "products": Product.objects.active().order_by("product_code"),
            "product": product, "routing": routing, "next_revision": next_revision,
            "steps": routing.steps.select_related("process", "operation", "machine") if routing else [],
            "processes": Process.objects.active(),
            "operations": Operation.objects.select_related("process").order_by("process__sequence", "code"),
            "machines": Machine.objects.active().select_related("process").order_by("machine_id"),
            "can_edit_master": _can_edit_master(request.user),
        },
    ))


@role_required(*MASTER_WRITE_ROLES)
def md_routing_action(request):
    """Master Data Admin defines how a product's process flow is routed:
    create a routing revision, then add/reorder/remove its steps."""
    from decimal import Decimal, InvalidOperation

    from apps.audit.services import record_audit

    if request.method != "POST":
        return redirect("portal:md_routing")

    product = Product.objects.filter(pk=request.POST.get("product")).first()
    back = redirect(f"{url('md_routing')}?product={product.product_code}" if product else "portal:md_routing")
    action = request.POST.get("action")

    try:
        if action == "new_revision":
            if not product:
                raise ValidationError("Select a product first.")
            revision = (request.POST.get("revision") or "").strip()
            if not revision:
                raise ValidationError("Revision is required.")
            if Routing.objects.filter(product=product, revision=revision).exists():
                raise ValidationError(f"Revision {revision} already exists for {product.product_code}.")
            Routing.objects.filter(product=product, is_active=True).update(is_active=False)
            routing = Routing.objects.create(
                product=product, revision=revision,
                effective_date=request.POST.get("effective_date") or timezone.localdate(),
                remarks=(request.POST.get("remarks") or "").strip(),
                created_by=request.user,
            )
            record_audit(
                user=request.user, request=request, obj=routing, module="Master Data",
                action=AuditAction.CREATE, reason="Routing revision created",
                new_value={"product": product.product_code, "revision": revision},
            )
            messages.success(request, f"Routing revision {revision} created for {product.product_code}.")

        elif action == "add_step":
            if not product:
                raise ValidationError("Select a product first.")
            # The first step of a product that has never been routed opens
            # revision 01 by itself, so a new product needs no setup step.
            routing = product.active_routing
            if not routing:
                routing = Routing.objects.create(
                    product=product, revision="01", created_by=request.user,
                    remarks="Opened with the first routing step.",
                )
                messages.success(request, f"Routing revision 01 started for {product.product_code}.")
            process = Process.objects.filter(pk=request.POST.get("process")).first()
            if not process:
                raise ValidationError("Select which process this step routes through.")
            try:
                std_time = Decimal(request.POST.get("standard_time_min") or "0")
            except InvalidOperation:
                raise ValidationError("Standard time must be a number.")
            next_step = (routing.steps.aggregate(Max("step_no"))["step_no__max"] or 0) + 1
            step = RoutingStep.objects.create(
                routing=routing, step_no=next_step, process=process,
                operation=Operation.objects.filter(pk=request.POST.get("operation") or None).first(),
                machine=Machine.objects.filter(pk=request.POST.get("machine") or None).first(),
                standard_time_min=std_time,
                is_required=request.POST.get("is_required") == "on",
                skip_allowed=request.POST.get("skip_allowed") == "on",
                quality_gate=request.POST.get("quality_gate") == "on",
            )
            record_audit(
                user=request.user, request=request, obj=step, module="Master Data",
                action=AuditAction.CREATE, reason="Routing step added",
                new_value={"routing": str(routing), "step_no": next_step, "process": process.code},
            )
            messages.success(request, f"Step {next_step} &middot; {process.name} added to the routing.")

        elif action == "delete_step":
            step = get_object_or_404(RoutingStep, pk=request.POST.get("step_id"))
            routing = step.routing
            product = product or routing.product
            back = redirect(f"{url('md_routing')}?product={routing.product.product_code}")
            label = f"Step {step.step_no} &middot; {step.process.name}"
            step.delete()
            for i, s in enumerate(routing.steps.order_by("step_no"), start=1):
                if s.step_no != i:
                    RoutingStep.objects.filter(pk=s.pk).update(step_no=i)
            record_audit(
                user=request.user, request=request, obj=routing, module="Master Data",
                action=AuditAction.DELETE, reason="Routing step removed",
                new_value={"removed": label},
            )
            messages.success(request, f"{label} removed from the routing.")

        elif action == "move_step":
            step = get_object_or_404(RoutingStep, pk=request.POST.get("step_id"))
            routing = step.routing
            back = redirect(f"{url('md_routing')}?product={routing.product.product_code}")
            direction = request.POST.get("direction")
            if direction == "up":
                sibling = routing.steps.filter(step_no__lt=step.step_no).order_by("-step_no").first()
            else:
                sibling = routing.steps.filter(step_no__gt=step.step_no).order_by("step_no").first()
            if sibling:
                this_no, other_no = step.step_no, sibling.step_no
                RoutingStep.objects.filter(pk=step.pk).update(step_no=999999)
                RoutingStep.objects.filter(pk=sibling.pk).update(step_no=this_no)
                RoutingStep.objects.filter(pk=step.pk).update(step_no=other_no)

        else:
            raise ValidationError("Unknown routing action.")

    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))

    return back


def _selected_product(request):
    code = request.GET.get("product")
    if code:
        return Product.objects.filter(product_code=code).first()
    return Product.objects.active().order_by("product_code").first()


@admin_required
def md_customers(request):
    qs = search_filter(Customer.objects.all(), request, ["code", "name", "city"])
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_customers.html", _master_context(
        "md_customers", "Customers", {"page_obj": page, "querystring": querystring},
    ))


@admin_required
def md_suppliers(request):
    qs = search_filter(Supplier.objects.all(), request, ["code", "name"])
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/md_suppliers.html", _master_context(
        "md_suppliers", "Suppliers", {"page_obj": page, "querystring": querystring},
    ))


# ==========================================================================
# Production
# ==========================================================================
@admin_required
def prod_orders(request):
    qs = ProductionOrder.objects.select_related("product", "customer", "current_process")
    qs = search_filter(qs, request, ["production_id", "product__name", "customer__name"])
    qs = apply_choice_filters(qs, request, {"status": "status", "priority": "priority"})

    export = export_dispatch(
        request, filename="production-orders", title="Production Orders",
        headers=["Production ID", "Product", "Customer", "Target", "Completed", "Pending",
                 "Status", "Current Process", "Due Date"],
        rows=[(o.production_id, o.product.name, o.customer.name if o.customer else "",
               o.target_quantity, o.completed_quantity, o.pending_quantity,
               o.get_status_display(), o.current_process.name if o.current_process else "",
               o.due_date or "") for o in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/prod_orders.html", {
        "page_obj": page, "querystring": querystring,
        "statuses": ProductionOrderStatus.choices, "priorities": Priority.choices,
        "page_title": "Production Orders",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Production Orders", None)),
    })


@admin_required
def prod_enter_id(request):
    """Enter / Scan Production ID -> the Production ID dashboard."""
    error = ""
    if request.method == "POST":
        from apps.core.barcode import parse_payload

        raw = (request.POST.get("production_id") or "").strip()
        parsed = parse_payload(raw)
        pid = parsed.get("production_id") or raw.upper()
        if ProductionOrder.objects.filter(production_id=pid).exists():
            return redirect("portal:prod_order_detail", production_id=pid)
        error = f"Production ID '{raw}' was not found."

    return render(request, "superadmin/prod_enter_id.html", {
        "error": error,
        "page_title": "Enter Production ID",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Enter Production ID", None)),
        "recent": ProductionOrder.objects.active().order_by("-created_at")[:6],
    })


@admin_required
def prod_order_detail(request, production_id):
    order = get_object_or_404(
        ProductionOrder.objects.select_related("product", "customer", "current_process"),
        production_id=production_id,
    )
    from apps.core.barcode import build_production_payload, qr_data_uri
    from apps.production.services import genealogy, quality_gate

    tab = request.GET.get("tab", "flow")
    processes = list(order.ordered_processes)
    gates = {p.pk: quality_gate(p) for p in processes}

    return render(request, "superadmin/prod_order_detail.html", {
        "order": order, "processes": processes, "gates": gates, "tab": tab,
        "counts": order.counts.select_related(
            "production_process__process", "operator", "machine", "shift"
        )[:50],
        "history": order.history.select_related("actor", "process")[:50],
        "documents": order.documents.all(),
        "genealogy": genealogy(order) if tab == "history" else None,
        "qr": qr_data_uri(build_production_payload(order)),
        "can_edit_master": _can_edit_master(request.user),
        "delete_cascade": _order_cascade(order),
        "page_title": order.production_id,
        "crumbs": crumbs(("Production", url("prod_orders")),
                         ("Production Orders", url("prod_orders")), (order.production_id, None)),
    })


def _order_cascade(order) -> list[str]:
    """Everything a Production ID takes with it - counts, inspections, PDI."""
    from apps.pdi.models import PackingOrder, PDIOrder
    from apps.quality.models import Defect, Inspection

    counts = [
        ("production count", order.counts.count()),
        ("process row", order.processes.count()),
        ("inspection", Inspection.objects.filter(production_order=order).count()),
        ("defect", Defect.objects.filter(production_order=order).count()),
        ("PDI order", PDIOrder.objects.filter(production_order=order).count()),
        ("packing order", PackingOrder.objects.filter(production_order=order).count()),
        ("history entry", order.history.count()),
    ]
    return [
        f"{count} {label}{'' if count == 1 else 's'}"
        for label, count in counts if count
    ]


@role_required(*MASTER_WRITE_ROLES)
def prod_order_delete(request, production_id):
    """
    Delete a Production ID and everything recorded against it.

    A dispatched order is protected at the database level - once goods have
    left the plant the record stays.  Anything else can go, but the Production
    ID has to be typed back first and the cascade is written to the audit log,
    because the quality record goes with it.
    """
    from django.db.models import ProtectedError

    from apps.audit.services import record_audit

    order = get_object_or_404(ProductionOrder, production_id=production_id)
    detail = redirect("portal:prod_order_detail", production_id=order.production_id)
    if request.method != "POST":
        return detail

    typed = (request.POST.get("confirm") or "").strip()
    if typed.upper() != order.production_id.upper():
        messages.error(
            request, f"Type {order.production_id} exactly to confirm the deletion."
        )
        return detail

    label, cascade = order.production_id, _order_cascade(order)
    record_audit(
        user=request.user, request=request, obj=order, module="Production",
        action=AuditAction.DELETE, reason="Production order deleted",
        object_label=order.production_id, production_id=order.production_id,
        old_value={"product": order.product.product_code,
                   "status": order.status, "target": order.target_quantity,
                   "removed_with_it": cascade},
    )
    try:
        order.delete()
    except ProtectedError:
        messages.error(
            request,
            f"{order.production_id} has been dispatched, so its record is kept. "
            f"Close the order instead.",
        )
        return detail

    messages.success(
        request,
        f"Production ID {label} deleted"
        + (f", along with its {', '.join(cascade)}." if cascade else "."),
    )
    return redirect("portal:prod_orders")


@admin_required
def prod_active(request):
    qs = ProductionOrder.objects.active().select_related("product", "current_process")
    qs = search_filter(qs, request, ["production_id", "product__name"])
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/prod_active.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "Active Production",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Active Production", None)),
    })


@admin_required
def prod_queue(request):
    status_map = {
        "waiting": [ProcessStatus.WAITING, ProcessStatus.NOT_STARTED],
        "in_progress": [ProcessStatus.IN_PROGRESS, ProcessStatus.PAUSED],
        "completed": [ProcessStatus.COMPLETED],
    }
    tab = request.GET.get("tab", "waiting")
    qs = ProductionProcess.objects.select_related(
        "production_order__product", "process", "machine"
    ).filter(status__in=status_map.get(tab, status_map["waiting"])).order_by(
        "queue_sequence", "production_order__due_date"
    )
    page, querystring = paginate(request, qs)
    counts = {
        key: ProductionProcess.objects.filter(status__in=val).count()
        for key, val in status_map.items()
    }
    return render(request, "superadmin/prod_queue.html", {
        "page_obj": page, "querystring": querystring, "tab": tab, "counts": counts,
        "page_title": "Production Queue",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Production Queue", None)),
    })


@admin_required
def prod_history(request):
    qs = ProductionCount.objects.select_related(
        "production_order__product", "production_process__process", "operator", "machine", "shift"
    )
    qs = search_filter(qs, request, ["production_order__production_id", "production_order__product__name"])
    qs = apply_choice_filters(qs, request, {"process": "production_process__process__code"})
    date_from = request.GET.get("from")
    date_to = request.GET.get("to")
    if date_from:
        qs = qs.filter(count_date__gte=date_from)
    if date_to:
        qs = qs.filter(count_date__lte=date_to)

    export = export_dispatch(
        request, filename="production-history", title="Production History",
        headers=["Date", "Production ID", "Product", "Process", "Input", "Good",
                 "Rejected", "Rework", "Pending", "Operator", "Machine", "Shift"],
        rows=[(c.count_date, c.production_id, c.production_order.product.name,
               c.production_process.process.name, c.input_quantity, c.good_quantity,
               c.reject_quantity, c.rework_quantity, c.pending_quantity,
               c.operator.full_name if c.operator else "",
               c.machine.machine_id if c.machine else "",
               c.shift.name if c.shift else "") for c in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/prod_history.html", {
        "page_obj": page, "querystring": querystring,
        "processes": Process.objects.active(),
        "page_title": "Production History",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Production History", None)),
    })


def _product_defaults() -> dict:
    """
    Everything master data already knows about each product, keyed by pk.

    The Create Production screen fills itself in from this the moment a product
    is picked, so nothing that was entered once has to be typed again.
    """
    products = Product.objects.active().select_related("customer").prefetch_related(
        "painting_operations",
        models.Prefetch(
            "routings",
            queryset=Routing.objects.filter(is_active=True)
            .order_by("-effective_date")
            .prefetch_related("steps__process", "steps__machine"),
            to_attr="active_routings",
        ),
    ).order_by("product_code")

    defaults = {}
    for product in products:
        routing = product.active_routings[0] if product.active_routings else None
        steps = sorted(routing.steps.all(), key=lambda s: s.step_no) if routing else []
        defaults[str(product.pk)] = {
            "code": product.product_code,
            "name": product.name,
            "part_number": product.part_number,
            "drawing_number": product.drawing_number,
            "revision": product.revision_label,
            "uom": product.get_uom_display(),
            "customer": str(product.customer_id) if product.customer_id else "",
            "customer_name": product.customer.name if product.customer else "",
            "target": product.standard_target_qty or "",
            "painting": product.painting_label,
            "subparts": product.components.filter(is_active=True).count(),
            "image": product.image.url if product.image else "",
            "routing": (
                f"Rev {routing.revision}" if routing else ""
            ),
            "steps": [
                {"no": s.step_no, "process": s.process.name,
                 "machine": s.machine.machine_id if s.machine else ""}
                for s in steps
            ],
        }
    return defaults


@admin_required
def prod_create(request):
    """Quick action: Create Production."""
    error = ""
    if request.method == "POST":
        from apps.production.services import create_production_order

        product = Product.objects.filter(pk=request.POST.get("product") or None).first()
        raw_quantity = (request.POST.get("target_quantity") or "").strip()
        try:
            # Left blank, the product's standard target quantity stands in.
            quantity = int(raw_quantity) if raw_quantity else (
                product.standard_target_qty if product else 0
            )
        except ValueError:
            quantity = 0
        if product is None or quantity <= 0:
            error = "Select a product and enter a target quantity greater than zero."
        else:
            order = create_production_order(
                product=product, target_quantity=quantity,
                customer=Customer.objects.filter(pk=request.POST.get("customer") or None).first(),
                due_date=request.POST.get("due_date") or None,
                priority=request.POST.get("priority") or Priority.MEDIUM,
                batch_lot=request.POST.get("batch_lot", ""),
                remarks=request.POST.get("remarks", ""),
                actor=request.user, request=request,
            )
            messages.success(request, f"Production order {order.production_id} created.")
            return redirect("portal:prod_order_detail", production_id=order.production_id)

    return render(request, "superadmin/prod_create.html", {
        "error": error,
        "products": Product.objects.active().order_by("product_code"),
        "customers": Customer.objects.active(),
        "priorities": Priority.choices,
        # Passed as a dict: json_script does the encoding, so encoding it here
        # too would hand the browser a string instead of an object.
        "product_defaults": _product_defaults(),
        "page_title": "Create Production",
        "crumbs": crumbs(("Production", url("prod_orders")), ("Create Production", None)),
    })


# ==========================================================================
# Quality
# ==========================================================================
@admin_required
def q_inspections(request):
    qs = Inspection.objects.select_related(
        "production_order__product", "process", "inspector"
    ).prefetch_related("results")
    qs = search_filter(qs, request, ["inspection_no", "production_order__production_id"])
    qs = apply_choice_filters(qs, request, {"status": "status", "process": "process__code"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_inspections.html", {
        "page_obj": page, "querystring": querystring,
        "statuses": InspectionStatus.choices, "processes": Process.objects.active(),
        "page_title": "Inspections",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("Inspections", None)),
    })


@admin_required
def q_defects(request):
    qs = Defect.objects.select_related("defect_type__process", "production_order")
    qs = search_filter(qs, request, ["defect_type__name", "defect_type__code"])
    qs = apply_choice_filters(qs, request, {
        "status": "status", "severity": "severity", "process": "defect_type__process__code",
    })
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_defects.html", {
        "page_obj": page, "querystring": querystring,
        "defect_types": DefectType.objects.select_related("process").order_by("process__sequence", "code"),
        "processes": Process.objects.active(), "severities": Severity.choices,
        "page_title": "Defects",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("Defects", None)),
    })


@admin_required
def q_ncr(request):
    qs = NCR.objects.select_related("production_order", "process", "owner", "defect_type")
    qs = search_filter(qs, request, ["ncr_number", "issue", "production_order__production_id"])
    qs = apply_choice_filters(qs, request, {
        "status": "status", "process": "process__code", "severity": "severity",
    })

    export = export_dispatch(
        request, filename="ncr-report", title="NCR Report",
        headers=["NCR No.", "Production ID", "Process", "Issue", "Qty", "Severity",
                 "Owner", "Due Date", "Status"],
        rows=[(n.ncr_number, n.production_id, n.process.name if n.process else "",
               n.issue, n.quantity, n.get_severity_display(),
               n.owner.full_name if n.owner else "", n.due_date or "",
               n.get_status_display()) for n in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_ncr.html", {
        "page_obj": page, "querystring": querystring,
        "statuses": NCRStatus.choices, "processes": Process.objects.active(),
        "page_title": "NCR",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("NCR", None)),
    })


@admin_required
def q_ncr_detail(request, ncr_number):
    ncr = get_object_or_404(
        NCR.objects.select_related("production_order", "process", "machine", "owner"),
        ncr_number=ncr_number,
    )
    if request.method == "POST" and request.POST.get("action") == "close":
        from apps.quality.services import close_ncr

        try:
            close_ncr(
                ncr, corrective_action=request.POST.get("corrective_action", ""),
                preventive_action=request.POST.get("preventive_action", ""),
                actor=request.user, request=request,
            )
            messages.success(request, f"{ncr.ncr_number} closed.")
            return redirect("portal:q_ncr_detail", ncr_number=ncr.ncr_number)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))

    return render(request, "superadmin/q_ncr_detail.html", {
        "ncr": ncr,
        "page_title": ncr.ncr_number,
        "crumbs": crumbs(("Quality", url("q_inspections")), ("NCR", url("q_ncr")),
                         (ncr.ncr_number, None)),
    })


@admin_required
def q_ncr_create(request):
    error = ""
    if request.method == "POST":
        from apps.quality.services import create_ncr

        order = ProductionOrder.objects.filter(
            production_id=(request.POST.get("production_id") or "").strip().upper()
        ).first()
        issue = (request.POST.get("issue") or "").strip()
        if not issue:
            error = "Describe the issue."
        else:
            ncr = create_ncr(
                issue=issue,
                quantity=int(request.POST.get("quantity") or 0),
                production_order=order,
                process=Process.objects.filter(pk=request.POST.get("process")).first(),
                machine=Machine.objects.filter(pk=request.POST.get("machine")).first(),
                defect_type=DefectType.objects.filter(pk=request.POST.get("defect_type")).first(),
                severity=request.POST.get("severity") or Severity.MAJOR,
                owner=User.objects.filter(pk=request.POST.get("owner")).first(),
                due_date=request.POST.get("due_date") or None,
                root_cause=request.POST.get("root_cause", ""),
                containment_action=request.POST.get("containment_action", ""),
                actor=request.user, request=request,
            )
            messages.success(request, f"{ncr.ncr_number} raised.")
            return redirect("portal:q_ncr_detail", ncr_number=ncr.ncr_number)

    return render(request, "superadmin/q_ncr_create.html", {
        "error": error,
        "processes": Process.objects.active(),
        "machines": Machine.objects.active().select_related("process"),
        "defect_types": DefectType.objects.active().select_related("process"),
        "severities": Severity.choices,
        "owners": User.objects.filter(is_active=True).order_by("employee_id"),
        "page_title": "New NCR",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("NCR", url("q_ncr")), ("New NCR", None)),
    })


@admin_required
def q_rework(request):
    qs = Rework.objects.select_related("production_order", "process", "operator")
    qs = search_filter(qs, request, ["reference_no", "reason", "production_order__production_id"])
    qs = apply_choice_filters(qs, request, {"status": "status", "process": "process__code"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_rework.html", {
        "page_obj": page, "querystring": querystring,
        "processes": Process.objects.active(),
        "page_title": "Rework",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("Rework", None)),
    })


@admin_required
def q_rejection(request):
    qs = Rejection.objects.select_related("production_order", "process", "reason")
    qs = search_filter(qs, request, ["reference_no", "production_order__production_id"])
    qs = apply_choice_filters(qs, request, {"status": "status", "process": "process__code"})
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_rejection.html", {
        "page_obj": page, "querystring": querystring,
        "processes": Process.objects.active(),
        "page_title": "Rejection",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("Rejection", None)),
    })


@admin_required
def q_capa(request):
    qs = CAPA.objects.select_related("ncr", "owner")
    qs = search_filter(qs, request, ["capa_number", "title"])
    page, querystring = paginate(request, qs)
    return render(request, "superadmin/q_capa.html", {
        "page_obj": page, "querystring": querystring,
        "page_title": "CAPA",
        "crumbs": crumbs(("Quality", url("q_inspections")), ("CAPA", None)),
    })


# ==========================================================================
# Inventory
# ==========================================================================
@admin_required
def inv_index(request):
    tab = request.GET.get("tab", "raw")
    context = {
        "tab": tab, "page_title": "Inventory",
        "crumbs": crumbs(("Inventory", None)),
        "levels": selectors.inventory_levels(),
    }

    if tab == "wip":
        qs = selectors.wip_summary()
    elif tab == "fg":
        qs = FinishedGoods.objects.select_related("production_order", "product", "batch", "location")
    elif tab == "movements":
        qs = StockMovement.objects.select_related("material", "product", "production_order")
    elif tab == "batches":
        qs = BatchLot.objects.select_related("material", "product", "supplier")
    else:
        qs = RawMaterial.objects.select_related("supplier").order_by("material_code")
        qs = search_filter(qs, request, ["material_code", "name"])

    page, querystring = paginate(request, qs)
    context.update({"page_obj": page, "querystring": querystring})
    return render(request, "superadmin/inventory.html", context)


# ==========================================================================
# PDI & Dispatch (Super Admin view)
# ==========================================================================
@admin_required
def sa_pdi(request):
    tab = request.GET.get("tab", "orders")
    if tab == "inspection":
        qs = PDIOrder.objects.select_related("production_order", "product").filter(
            inspection__isnull=False
        )
    elif tab == "planning":
        qs = DispatchOrder.objects.select_related("customer", "transporter")
    elif tab == "packing":
        qs = PackingOrder.objects.select_related("production_order", "product")
    elif tab == "shipment":
        qs = DispatchOrder.objects.select_related("customer").filter(shipment__isnull=False)
    elif tab == "documents":
        qs = Document.objects.filter(document_type__in=[
            DocumentType.PDI_DOC, DocumentType.PACKING_DOC, DocumentType.DISPATCH_DOC,
            DocumentType.CERTIFICATE, DocumentType.CUSTOMER_DOC,
        ])
    else:
        qs = PDIOrder.objects.select_related("production_order", "product", "customer")

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/pdi.html", {
        "tab": tab, "page_obj": page, "querystring": querystring,
        "page_title": "PDI & Dispatch",
        "crumbs": crumbs(("PDI & Dispatch", None)),
    })


# ==========================================================================
# Document control
# ==========================================================================
@admin_required
def doc_control(request):
    tab = request.GET.get("tab", "all")
    type_map = {
        "sops": [DocumentType.SOP],
        "wi": [DocumentType.WORK_INSTRUCTION],
        "drawings": [DocumentType.DRAWING],
        "quality": [DocumentType.QUALITY_STANDARD, DocumentType.CONTROL_PLAN,
                    DocumentType.PFMEA, DocumentType.PFD],
    }
    qs = Document.objects.select_related("product", "process", "approved_by", "production_order")
    if tab in type_map:
        qs = qs.filter(document_type__in=type_map[tab])
    elif tab == "revisions":
        qs = qs.filter(revision_history__isnull=False).distinct()

    qs = search_filter(qs, request, ["document_id", "title"])
    qs = apply_choice_filters(request=request, queryset=qs, mapping={
        "status": "approval_status", "type": "document_type",
        "production_id": "production_order__production_id",
    })

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/documents.html", {
        "tab": tab, "page_obj": page, "querystring": querystring,
        "doc_types": DocumentType.choices, "statuses": ApprovalStatus.choices,
        "production_orders": ProductionOrder.objects.order_by("-created_at")[:50],
        "page_title": "Document Control",
        "crumbs": crumbs(("Document Control", None)),
    })


@admin_required
def doc_detail(request, document_id):
    document = get_object_or_404(
        Document.objects.select_related("product", "process", "approved_by"),
        document_id=document_id,
    )
    if request.method == "POST":
        from apps.documents.services import approve_document, reject_document, submit_for_approval

        if not is_super_admin(request.user) and not request.user.has_role(RoleCode.QUALITY_USER):
            raise PermissionDenied("Only authorised users may approve documents.")
        action = request.POST.get("action")
        comments = request.POST.get("comments", "")
        if action == "approve":
            approve_document(document, approver=request.user, comments=comments, request=request)
            messages.success(request, f"{document.document_id} approved.")
        elif action == "reject":
            reject_document(document, approver=request.user, comments=comments, request=request)
            messages.warning(request, f"{document.document_id} rejected.")
        elif action == "submit":
            submit_for_approval(document, actor=request.user, request=request, comments=comments)
            messages.info(request, f"{document.document_id} submitted for approval.")
        return redirect("portal:doc_detail", document_id=document.document_id)

    return render(request, "superadmin/document_detail.html", {
        "document": document,
        "revisions": document.revision_history.all(),
        "approvals": document.approvals.select_related("approver"),
        "page_title": document.title,
        "crumbs": crumbs(("Document Control", url("doc_control")), (document.document_id, None)),
    })


@admin_required
def doc_upload(request):
    from apps.core.utils import next_sequence
    from apps.documents.validators import validate_upload

    error = ""
    if request.method == "POST":
        upload = request.FILES.get("file")
        title = (request.POST.get("title") or "").strip()
        doc_type = request.POST.get("document_type")
        if not title or not doc_type:
            error = "Title and document type are required."
        else:
            try:
                if upload:
                    validate_upload(upload)
                document = Document.objects.create(
                    document_id=(request.POST.get("document_id") or "").strip()
                    or next_sequence(Document, "document_id", "DOC"),
                    title=title,
                    document_type=doc_type,
                    revision=request.POST.get("revision") or "01",
                    description=request.POST.get("description", ""),
                    product=Product.objects.filter(pk=request.POST.get("product")).first(),
                    process=Process.objects.filter(pk=request.POST.get("process")).first(),
                    component=ProductComponent.objects.filter(
                        pk=request.POST.get("component")
                    ).first(),
                    production_order=ProductionOrder.objects.filter(
                        pk=request.POST.get("production_order")
                    ).first(),
                    file=upload,
                    created_by=request.user,
                )
                from apps.audit.services import record_audit

                record_audit(action=AuditAction.CREATE, module="Document Control",
                             obj=document, user=request.user, request=request)
                messages.success(request, f"{document.document_id} uploaded as a draft.")
                return redirect("portal:doc_detail", document_id=document.document_id)
            except ValidationError as exc:
                error = "; ".join(exc.messages)

    return render(request, "superadmin/document_upload.html", {
        "error": error, "doc_types": DocumentType.choices,
        "products": Product.objects.active(), "processes": Process.objects.active(),
        "page_title": "Add Document",
        "crumbs": crumbs(("Document Control", url("doc_control")), ("Add Document", None)),
    })


# ==========================================================================
# Maintenance
# ==========================================================================
@admin_required
def maint_index(request):
    tab = request.GET.get("tab", "requests")
    if tab == "history":
        qs = MaintenanceHistory.objects.select_related("machine", "performed_by")
    elif tab == "machines":
        qs = Machine.objects.select_related("process").order_by("next_maintenance")
    else:
        qs = MaintenanceRequest.objects.select_related("machine", "assigned_technician")
        qs = apply_choice_filters(qs, request, {"status": "status", "type": "request_type"})

    page, querystring = paginate(request, qs)
    return render(request, "superadmin/maintenance.html", {
        "tab": tab, "page_obj": page, "querystring": querystring,
        "summary": selectors.machine_status_summary(),
        "page_title": "Maintenance",
        "crumbs": crumbs(("Maintenance", None)),
    })


# ==========================================================================
# HR & Access
# ==========================================================================
@role_required(RoleCode.SUPER_ADMIN)
def hr_users(request):
    qs = User.objects.prefetch_related("role_assignments__role").select_related(
        "profile__department", "profile__process", "profile__machine", "profile__plant"
    )
    qs = search_filter(qs, request, ["employee_id", "first_name", "last_name", "email"])
    role = request.GET.get("role")
    if role:
        qs = qs.filter(role_assignments__role__code=role)
    active = request.GET.get("active")
    if active in {"1", "0"}:
        qs = qs.filter(is_active=active == "1")

    page, querystring = paginate(request, qs.distinct())
    from apps.accounts.models import Role

    return render(request, "superadmin/hr_users.html", {
        "page_obj": page, "querystring": querystring,
        "roles": Role.objects.all(),
        "page_title": "HR & Access",
        "crumbs": crumbs(("HR & Access", None)),
    })


def _pick(model, pk):
    """Return the instance for a submitted select value, or None when left blank."""
    pk = (pk or "").strip()
    return model.objects.filter(pk=pk).first() if pk.isdigit() else None


@role_required(RoleCode.SUPER_ADMIN)
def hr_user_form(request, employee_id=None):
    from apps.accounts.models import Role, UserProfile
    from apps.accounts.services import assign_roles, create_user, reset_password, set_user_active
    from apps.organizations.models import Department, Organization, Plant, Shift

    instance = get_object_or_404(User, employee_id=employee_id) if employee_id else None
    error = ""

    if request.method == "POST":
        data = request.POST
        roles = data.getlist("roles")
        try:
            if instance is None:
                password = data.get("password") or ""
                if len(password) < 8:
                    raise ValidationError("Password must be at least 8 characters.")
                instance = create_user(
                    employee_id=(data.get("employee_id") or "").strip(),
                    password=password,
                    first_name=data.get("first_name", ""),
                    last_name=data.get("last_name", ""),
                    email=data.get("email", ""),
                    phone=data.get("phone", ""),
                    roles=roles,
                    organization=Organization.objects.first(),
                    plant=_pick(Plant, data.get("plant")),
                    department=_pick(Department, data.get("department")),
                    process=_pick(Process, data.get("process")),
                    machine=_pick(Machine, data.get("machine")),
                    shift=_pick(Shift, data.get("shift")),
                    designation=data.get("designation", ""),
                    actor=request.user, request=request,
                )
                messages.success(request, f"User {instance.employee_id} created.")
            else:
                instance.first_name = data.get("first_name", "")
                instance.last_name = data.get("last_name", "")
                instance.email = data.get("email", "")
                instance.phone = data.get("phone", "")
                instance.save()
                assign_roles(instance, roles, actor=request.user, request=request)
                profile, _ = UserProfile.objects.get_or_create(user=instance)
                profile.plant = _pick(Plant, data.get("plant"))
                profile.department = _pick(Department, data.get("department"))
                profile.process = _pick(Process, data.get("process"))
                profile.machine = _pick(Machine, data.get("machine"))
                profile.shift = _pick(Shift, data.get("shift"))
                profile.designation = data.get("designation", "")
                profile.save()
                if data.get("password"):
                    reset_password(instance, data["password"], actor=request.user, request=request)
                set_user_active(instance, data.get("is_active") == "on",
                                actor=request.user, request=request)
                messages.success(request, f"User {instance.employee_id} updated.")
            return redirect("portal:hr_users")
        except ValidationError as exc:
            error = "; ".join(exc.messages)
        except Exception as exc:  # pragma: no cover - surfaced to the admin
            error = str(exc)

    return render(request, "superadmin/hr_user_form.html", {
        "instance": instance, "error": error,
        "roles": Role.objects.all(),
        "plants": Plant.objects.active(), "departments": Department.objects.active(),
        "processes": Process.objects.active(), "machines": Machine.objects.active(),
        "shifts": Shift.objects.active(),
        "assigned_roles": instance.role_codes if instance else [],
        "page_title": "Edit User" if instance else "Create User",
        "crumbs": crumbs(("HR & Access", url("hr_users")),
                         ("Edit User" if instance else "Create User", None)),
    })


# ==========================================================================
# Reports & analytics
# ==========================================================================
REPORT_TABS = [
    ("production", "Production"), ("quality", "Quality"), ("inventory", "Inventory"),
    ("dispatch", "Dispatch"), ("oee", "OEE"), ("cost", "Cost"),
]


@admin_required
def reports_index(request):
    tab = request.GET.get("tab", "production")
    process = Process.objects.filter(code=(request.GET.get("process") or "").upper()).first()

    context = {
        "tab": tab, "report_tabs": REPORT_TABS,
        "processes": Process.objects.active(),
        "selected_process": process,
        "page_title": "Reports & Analytics",
        "crumbs": crumbs(("Reports & Analytics", None)),
    }

    if tab == "quality":
        quality = selectors.quality_analysis(process)
        context["quality"] = quality
        context["quality_json"] = json.dumps({
            "labels": ["Accepted", "Rework", "Rejected", "Under Inspection"],
            "values": [quality["accepted"], quality["rework"], quality["rejected"],
                       quality["under_inspection"]],
            "colors": ["#16A34A", "#F59E0B", "#EF4444", "#2563EB"],
        })
        context["rows"] = Inspection.objects.select_related(
            "production_order", "process", "inspector"
        )[:40]
    elif tab == "inventory":
        context["levels"] = selectors.inventory_levels()
        context["rows"] = RawMaterial.objects.order_by("material_code")[:80]
    elif tab == "dispatch":
        pdi = selectors.pdi_dashboard()
        context["pdi"] = pdi
        context["trend_json"] = json.dumps({
            "labels": pdi["pdi_trend"]["labels"],
            "target": pdi["pdi_trend"]["pdi_completed"],
            "actual": pdi["pdi_trend"]["dispatched"],
        })
        context["rows"] = DispatchOrder.objects.select_related("customer")[:40]
    elif tab == "oee":
        context["oee"] = selectors.oee(process)
        context["machines"] = selectors.machine_utilisation(process, days=30)
    elif tab == "cost":
        context["rows"] = (
            ProductionOrder.objects.select_related("product")
            .annotate(reject_total=Sum("counts__reject_quantity"),
                      rework_total=Sum("counts__rework_quantity"))
            .order_by("-created_at")[:40]
        )
    else:
        trend = selectors.production_trend(process, months=6)
        context["trend_json"] = json.dumps({
            "labels": trend["labels"], "target": trend["target"], "actual": trend["actual"],
        })
        context["rows"] = ProductionOrder.objects.select_related(
            "product", "current_process"
        ).order_by("-created_at")[:40]

    export = None
    if tab == "production":
        export = export_dispatch(
            request, filename="production-report", title="Production Report",
            headers=["Production ID", "Product", "Target", "Completed", "Status"],
            rows=[(o.production_id, o.product.name, o.target_quantity,
                   o.completed_quantity, o.get_status_display()) for o in context["rows"]],
        )
    if export:
        return export

    return render(request, "superadmin/reports.html", context)


# ==========================================================================
# Workflow engine / audit / settings
# ==========================================================================
@role_required(RoleCode.SUPER_ADMIN)
def workflow_engine(request):
    return render(request, "superadmin/workflow.html", {
        "workflows": Workflow.objects.prefetch_related("steps__approver_role"),
        "transitions": StateTransition.objects.select_related("requires_role"),
        "overrides": GateOverride.objects.select_related(
            "production_order", "overridden_by", "production_process__process"
        )[:30],
        "statuses": ProductionOrderStatus.choices,
        "page_title": "Workflow Engine",
        "crumbs": crumbs(("Workflow Engine", None)),
    })


@role_required(RoleCode.SUPER_ADMIN)
def audit_log(request):
    qs = AuditLog.objects.select_related("user")
    qs = search_filter(qs, request, ["object_label", "production_id", "reason", "module"])
    qs = apply_choice_filters(qs, request, {
        "action": "action", "module": "module", "user": "user_id",
    })
    date_from = request.GET.get("from")
    date_to = request.GET.get("to")
    if date_from:
        qs = qs.filter(timestamp__date__gte=date_from)
    if date_to:
        qs = qs.filter(timestamp__date__lte=date_to)

    export = export_dispatch(
        request, filename="audit-trail", title="Audit Trail",
        headers=["Timestamp", "User", "Role", "IP", "Action", "Module", "Object",
                 "Production ID", "Reason"],
        rows=[(a.timestamp.strftime("%Y-%m-%d %H:%M:%S"), a.user_display, a.role,
               a.ip_address or "", a.get_action_display(), a.module, a.object_label,
               a.production_id, a.reason) for a in qs[:5000]],
    )
    if export:
        return export

    page, querystring = paginate(request, qs, per_page=50)
    return render(request, "superadmin/audit.html", {
        "page_obj": page, "querystring": querystring,
        "actions": AuditAction.choices,
        "modules": AuditLog.objects.values_list("module", flat=True).distinct().order_by("module"),
        "page_title": "Audit & Compliance",
        "crumbs": crumbs(("Audit & Compliance", None)),
    })


@role_required(RoleCode.SUPER_ADMIN)
def system_settings(request):
    from django.conf import settings as dj_settings

    from apps.accounts.models import Role
    from apps.organizations.models import Organization, Plant, Shift

    return render(request, "superadmin/settings.html", {
        "organization": Organization.objects.first(),
        "plants": Plant.objects.select_related("organization"),
        "shifts": Shift.objects.select_related("plant"),
        "roles": Role.objects.prefetch_related("permissions"),
        "processes": Process.objects.all(),
        "system_status": selectors.system_status(),
        "config": {
            "Time zone": dj_settings.TIME_ZONE,
            "Session timeout": f"{dj_settings.SESSION_COOKIE_AGE // 60} minutes",
            "Max upload size": f"{dj_settings.MAX_UPLOAD_SIZE_MB} MB",
            "Allowed upload types": ", ".join(dj_settings.ALLOWED_UPLOAD_EXTENSIONS),
            "File storage": dj_settings.STORAGES["default"]["BACKEND"].rsplit(".", 1)[-1],
            "Database": dj_settings.DATABASES["default"]["ENGINE"].rsplit(".", 1)[-1],
        },
        "page_title": "System Settings",
        "crumbs": crumbs(("System Settings", None)),
    })
