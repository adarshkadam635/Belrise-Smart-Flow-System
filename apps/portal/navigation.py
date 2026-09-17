"""
Information architecture for every portal.

The sidebars below reproduce the BUDVE SmartFlow reference screens exactly.
Process names ("Bending Production", "Bending Quality", "Bending Reports") are
generated from the ``Process`` master record so each Sub Admin workspace keeps
its own terminology rather than a generic label.
"""
from __future__ import annotations

from django.urls import reverse

from apps.core.constants import ProcessCode, RoleCode
from apps.core.permissions import (
    has_role,
    is_operator,
    is_super_admin,
    sub_admin_processes,
)


def _item(label, url_name, icon, *, args=None, kwargs=None, children=None):
    try:
        url = reverse(f"portal:{url_name}", args=args or [], kwargs=kwargs or {})
    except Exception:  # pragma: no cover - during reverse-less contexts
        url = "#"
    return {
        "label": label, "url": url, "icon": icon, "name": url_name,
        "children": children or [],
    }


# ==========================================================================
# Super Admin
# ==========================================================================
def super_admin_nav() -> list[dict]:
    return [
        _item("Dashboard", "sa_dashboard", "layout-dashboard"),
        _item("Master Data", "md_products", "database", children=[
            _item("Products", "md_products", "package"),
            _item("Components", "md_components", "puzzle"),
            _item("Raw Materials", "md_raw_materials", "layers"),
            _item("Machines", "md_machines", "cpu"),
            _item("Processes", "md_processes", "git-branch"),
            _item("Operations", "md_operations", "settings-2"),
            _item("BOM", "md_bom", "list-tree"),
            _item("Routing", "md_routing", "route"),
            _item("Customers", "md_customers", "building-2"),
            _item("Suppliers", "md_suppliers", "truck"),
        ]),
        _item("Production", "prod_orders", "factory", children=[
            _item("Production Orders", "prod_orders", "clipboard-list"),
            _item("Enter Production ID", "prod_enter_id", "scan-line"),
            _item("Active Production", "prod_active", "activity"),
            _item("Production Queue", "prod_queue", "list-ordered"),
            _item("Production History", "prod_history", "history"),
        ]),
        _item("Quality", "q_inspections", "shield-check", children=[
            _item("Inspections", "q_inspections", "search-check"),
            _item("Defects", "q_defects", "bug"),
            _item("NCR", "q_ncr", "file-warning"),
            _item("Rework", "q_rework", "refresh-cw"),
            _item("Rejection", "q_rejection", "x-circle"),
            _item("CAPA", "q_capa", "clipboard-check"),
        ]),
        _item("Inventory", "inv_index", "boxes"),
        _item("PDI & Dispatch", "sa_pdi", "truck"),
        _item("Document Control", "doc_control", "file-text"),
        _item("Maintenance", "maint_index", "wrench"),
        _item("HR & Access", "hr_users", "users"),
        _item("Reports & Analytics", "reports_index", "bar-chart-3"),
        _item("Workflow Engine", "workflow_engine", "workflow"),
        _item("Audit & Compliance", "audit_log", "scroll-text"),
        _item("System Settings", "system_settings", "settings"),
    ]


# ==========================================================================
# Process Sub Admin (Bending / Pressing / Welding / Painting)
# ==========================================================================
def process_nav(process) -> list[dict]:
    slug = process.slug
    name = process.name
    master_children = [
        _item("Products", "ws_products", "package", kwargs={"process": slug}),
        _item("Raw Materials", "ws_materials", "layers", kwargs={"process": slug}),
    ]
    if process.tracks_consumables:
        master_children.append(
            _item("Paint / Chemicals", "ws_chemicals", "paint-bucket", kwargs={"process": slug})
        )
    master_children += [
        _item(f"{name} Machines", "ws_machines", "cpu", kwargs={"process": slug}),
        _item("Processes", "ws_processes", "git-branch", kwargs={"process": slug}),
        _item("Operations", "ws_operations", "settings-2", kwargs={"process": slug}),
        _item("BOM", "ws_bom", "list-tree", kwargs={"process": slug}),
        _item("Routing", "ws_routing", "route", kwargs={"process": slug}),
    ]

    quality_children = [
        _item(f"{name} Quality", "ws_quality", "search-check", kwargs={"process": slug}),
    ]
    if process.code == ProcessCode.WELDING:
        quality_children.append(
            _item("Weld Defects", "ws_defects", "bug", kwargs={"process": slug})
        )
    elif process.code == ProcessCode.PAINTING:
        quality_children.append(
            _item("Paint Defects", "ws_defects", "bug", kwargs={"process": slug})
        )
    else:
        quality_children.append(
            _item("Defects", "ws_defects", "bug", kwargs={"process": slug})
        )
    quality_children += [
        _item("NCR", "ws_ncr", "file-warning", kwargs={"process": slug}),
        _item("Rework / Rejection", "ws_rework", "refresh-cw", kwargs={"process": slug}),
    ]

    return [
        _item("Dashboard", "ws_dashboard", "layout-dashboard", kwargs={"process": slug}),
        _item("Master Data", "ws_products", "database", kwargs={"process": slug},
              children=master_children),
        _item(f"{name} Production", "ws_enter_id", "factory", kwargs={"process": slug}, children=[
            _item("Enter / Scan Production ID", "ws_enter_id", "scan-line", kwargs={"process": slug}),
            _item("Active Production", "ws_active", "activity", kwargs={"process": slug}),
            _item(f"{name} Queue", "ws_queue", "list-ordered", kwargs={"process": slug}),
            _item("Production Count", "ws_count", "calculator", kwargs={"process": slug}),
            _item("Production History", "ws_history", "history", kwargs={"process": slug}),
        ]),
        _item(f"{name} Quality", "ws_quality", "shield-check", kwargs={"process": slug},
              children=quality_children),
        _item("Documents", "ws_documents", "file-text", kwargs={"process": slug}),
        _item("Maintenance", "ws_maintenance", "wrench", kwargs={"process": slug}, children=[
            _item(f"{name} Machines", "ws_maintenance", "wrench", kwargs={"process": slug}),
            _item("Machine Status", "ws_machine_status", "gauge", kwargs={"process": slug}),
        ]),
        _item(f"{name} Reports", "ws_reports", "bar-chart-3", kwargs={"process": slug}),
        _item("My Profile", "ws_profile", "user", kwargs={"process": slug}),
    ]


# ==========================================================================
# PDI & Dispatch Sub Admin
# ==========================================================================
def pdi_nav() -> list[dict]:
    return [
        _item("Dashboard", "pdi_dashboard", "layout-dashboard"),
        _item("Finished Goods", "pdi_finished_goods", "boxes"),
        _item("PDI", "pdi_orders", "clipboard-check", children=[
            _item("PDI Orders", "pdi_orders", "clipboard-list"),
            _item("PDI Inspection", "pdi_inspection_list", "search-check"),
            _item("PDI Approval", "pdi_approval_list", "badge-check"),
        ]),
        _item("Packing", "packing_orders", "package", children=[
            _item("Packing Orders", "packing_orders", "package"),
            _item("Packing Details", "packing_orders", "boxes"),
        ]),
        _item("Dispatch", "dispatch_orders", "truck", children=[
            _item("Dispatch Orders", "dispatch_orders", "clipboard-list"),
            _item("Dispatch Planning", "dispatch_planning_list", "map"),
            _item("Shipment", "shipment_list", "ship"),
            _item("Dispatch History", "dispatch_history", "history"),
        ]),
        _item("Documents", "pdi_documents", "file-text"),
        _item("Quality", "pdi_quality", "shield-check"),
        _item("Reports", "pdi_reports", "bar-chart-3"),
        _item("My Profile", "pdi_profile", "user"),
    ]


# ==========================================================================
# Operator
# ==========================================================================
def operator_nav() -> list[dict]:
    """Operators never see administrative navigation."""
    return [
        _item("Home", "op_dashboard", "home"),
        _item("Drawing", "op_documents", "file-image", kwargs={"doc_type": "DRAWING"}),
        _item("PFD", "op_documents", "git-branch", kwargs={"doc_type": "PFD"}),
        _item("PFMEA", "op_documents", "alert-triangle", kwargs={"doc_type": "PFMEA"}),
        _item("Control Plan", "op_documents", "clipboard-check",
              kwargs={"doc_type": "CONTROL_PLAN"}),
        _item("Packing Standard", "op_documents", "package",
              kwargs={"doc_type": "PACKING_STANDARD"}),
    ]


# ==========================================================================
# Resolution
# ==========================================================================
def resolve_workspace(request):
    """
    Decide which portal the current request belongs to.

    Returns ``(kind, process_or_none)`` where kind is one of
    ``super_admin``, ``process``, ``pdi``, ``operator``, ``basic``.
    """
    from apps.master_data.models import Process

    user = request.user
    path = request.path

    if path.startswith("/operator/") or (is_operator(user) and not is_super_admin(user)):
        return "operator", None

    if path.startswith("/workspace/"):
        slug = path.split("/")[2] if len(path.split("/")) > 2 else ""
        process = Process.objects.filter(code=slug.upper()).first()
        if process:
            return "process", process

    if path.startswith("/pdi/"):
        return "pdi", Process.objects.filter(code=ProcessCode.PDI).first()

    if is_super_admin(user) or has_role(user, RoleCode.MASTER_DATA_ADMIN,
                                        RoleCode.MANAGEMENT_USER, RoleCode.QUALITY_USER,
                                        RoleCode.MAINTENANCE_USER):
        return "super_admin", None

    if has_role(user, RoleCode.PDI_SUB_ADMIN):
        return "pdi", Process.objects.filter(code=ProcessCode.PDI).first()

    owned = sub_admin_processes(user)
    if owned:
        process = Process.objects.filter(code__in=owned).order_by("sequence").first()
        if process:
            return "process", process

    return "basic", None


def build_navigation(request) -> list[dict]:
    kind, process = resolve_workspace(request)
    if kind == "operator":
        sections = operator_nav()
    elif kind == "pdi":
        sections = pdi_nav()
    elif kind == "process" and process is not None:
        sections = process_nav(process)
    elif kind == "super_admin":
        sections = super_admin_nav()
    else:
        sections = [_item("Dashboard", "home", "layout-dashboard")]
    return _mark_active(sections, request.path)


def _mark_active(sections: list[dict], path: str) -> list[dict]:
    """
    Flag the section that owns the current page.

    Only that section's children are expanded, which keeps the sidebar the same
    height as the reference design instead of listing every sub-item at once.
    """
    for section in sections:
        child_urls = [c["url"] for c in section["children"]]
        section["is_current"] = section["url"] == path
        section["has_current_child"] = path in child_urls
        section["expanded"] = section["is_current"] or section["has_current_child"]
        for child in section["children"]:
            child["is_current"] = child["url"] == path

    # Nothing matched exactly (a detail page, for example) - expand the section
    # whose URL prefix is the closest match so the user keeps their bearings.
    if not any(s["expanded"] for s in sections):
        best, best_len = None, 0
        for section in sections:
            for candidate in [section] + section["children"]:
                url = candidate["url"]
                if url != "#" and path.startswith(url.rstrip("/")) and len(url) > best_len:
                    best, best_len = section, len(url)
        if best is not None:
            best["expanded"] = True
            best["has_current_child"] = True
    return sections


def workspace_context(request) -> dict:
    kind, process = resolve_workspace(request)
    user = request.user
    profile = getattr(user, "profile", None)

    if kind == "process" and process is not None:
        # The reference header shows the person's title above their workspace,
        # e.g. "Bending Supervisor" / "Sub Admin - Bending".
        sidebar_title = process.workspace_title
        role_label = process.workspace_title
        footer_tagline = process.footer_tagline
    elif kind == "pdi":
        sidebar_title = "Sub Admin - PDI"
        role_label = "Sub Admin - PDI"
        footer_tagline = (process.footer_tagline if process
                          else "Delivering Quality. Driving Tomorrow.")
    elif kind == "operator":
        sidebar_title = "BUDVE SmartFlow"
        role_label = "Operator"
        footer_tagline = ""
    else:
        sidebar_title = ""
        designation = getattr(profile, "designation", "") if profile else ""
        role_label = designation or (user.role_label if user.is_authenticated else "")
        footer_tagline = "From Process to Progress"

    return {
        "workspace_kind": kind,
        "workspace_process": process,
        "workspace_sidebar_title": sidebar_title,
        "workspace_role_label": role_label,
        "workspace_footer_tagline": footer_tagline,
        "user_profile": profile,
        "current_path": request.path,
    }
