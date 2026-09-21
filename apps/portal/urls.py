"""Portal URLs: Super Admin, process Sub Admin workspaces, PDI, Operator."""
from django.urls import path

from .views import auth_views, common, operator, pdi_views
from .views import superadmin as sa
from .views import workspace as ws

app_name = "portal"

urlpatterns = [
    # ---- auth --------------------------------------------------------
    path("", auth_views.home, name="home"),
    path("login/", auth_views.login_view, name="login"),
    path("logout/", auth_views.logout_view, name="logout"),
    path("operator/login/", auth_views.operator_login, name="op_login"),

    # ---- cross-portal ------------------------------------------------
    path("search/", common.global_search, name="global_search"),
    path("notifications/", common.notifications, name="notifications"),
    path("healthz/", common.healthz, name="healthz"),

    # ---- Super Admin: dashboard --------------------------------------
    path("admin-portal/", sa.dashboard, name="sa_dashboard"),

    # ---- Super Admin: master data ------------------------------------
    path("admin-portal/master-data/products/", sa.md_products, name="md_products"),
    path("admin-portal/master-data/products/add/", sa.md_product_form, name="md_product_add"),
    path("admin-portal/master-data/products/<str:code>/", sa.md_product_detail,
         name="md_product_detail"),
    path("admin-portal/master-data/products/<str:code>/edit/", sa.md_product_form,
         name="md_product_edit"),
    path("admin-portal/master-data/products/<str:code>/documents/add/", sa.md_document_add,
         name="md_product_document_add"),
    path("admin-portal/master-data/products/<str:code>/sub-parts/add/", sa.md_sub_part_form,
         name="md_sub_part_add"),
    path("admin-portal/master-data/products/<str:code>/sub-parts/<int:pk>/",
         sa.md_sub_part_detail, name="md_sub_part_detail"),
    path("admin-portal/master-data/products/<str:code>/sub-parts/<int:pk>/edit/",
         sa.md_sub_part_form, name="md_sub_part_edit"),
    path("admin-portal/master-data/products/<str:code>/sub-parts/<int:pk>/checksheet/add/",
         sa.md_checksheet_add, name="md_checksheet_add"),
    path("admin-portal/master-data/products/<str:code>/sub-parts/<int:pk>/documents/add/",
         sa.md_document_add, name="md_sub_part_document_add"),
    path("admin-portal/master-data/components/", sa.md_components, name="md_components"),
    path("admin-portal/master-data/raw-materials/", sa.md_raw_materials, name="md_raw_materials"),
    path("admin-portal/master-data/machines/", sa.md_machines, name="md_machines"),
    path("admin-portal/master-data/processes/", sa.md_processes, name="md_processes"),
    path("admin-portal/master-data/operations/", sa.md_operations, name="md_operations"),
    path("admin-portal/master-data/bom/", sa.md_bom, name="md_bom"),
    path("admin-portal/master-data/routing/", sa.md_routing, name="md_routing"),
    path("admin-portal/master-data/customers/", sa.md_customers, name="md_customers"),
    path("admin-portal/master-data/suppliers/", sa.md_suppliers, name="md_suppliers"),

    # ---- Super Admin: production -------------------------------------
    path("admin-portal/production/orders/", sa.prod_orders, name="prod_orders"),
    path("admin-portal/production/create/", sa.prod_create, name="prod_create"),
    path("admin-portal/production/enter-id/", sa.prod_enter_id, name="prod_enter_id"),
    path("admin-portal/production/active/", sa.prod_active, name="prod_active"),
    path("admin-portal/production/queue/", sa.prod_queue, name="prod_queue"),
    path("admin-portal/production/history/", sa.prod_history, name="prod_history"),
    path("admin-portal/production/<str:production_id>/", sa.prod_order_detail,
         name="prod_order_detail"),

    # ---- Super Admin: quality ----------------------------------------
    path("admin-portal/quality/inspections/", sa.q_inspections, name="q_inspections"),
    path("admin-portal/quality/defects/", sa.q_defects, name="q_defects"),
    path("admin-portal/quality/ncr/", sa.q_ncr, name="q_ncr"),
    path("admin-portal/quality/ncr/new/", sa.q_ncr_create, name="q_ncr_create"),
    path("admin-portal/quality/ncr/<str:ncr_number>/", sa.q_ncr_detail, name="q_ncr_detail"),
    path("admin-portal/quality/rework/", sa.q_rework, name="q_rework"),
    path("admin-portal/quality/rejection/", sa.q_rejection, name="q_rejection"),
    path("admin-portal/quality/capa/", sa.q_capa, name="q_capa"),

    # ---- Super Admin: other modules ----------------------------------
    path("admin-portal/inventory/", sa.inv_index, name="inv_index"),
    path("admin-portal/pdi-dispatch/", sa.sa_pdi, name="sa_pdi"),
    path("admin-portal/documents/", sa.doc_control, name="doc_control"),
    path("admin-portal/documents/upload/", sa.doc_upload, name="doc_upload"),
    path("admin-portal/documents/<str:document_id>/", sa.doc_detail, name="doc_detail"),
    path("admin-portal/maintenance/", sa.maint_index, name="maint_index"),
    path("admin-portal/hr-access/", sa.hr_users, name="hr_users"),
    path("admin-portal/hr-access/new/", sa.hr_user_form, name="hr_user_create"),
    path("admin-portal/hr-access/<str:employee_id>/", sa.hr_user_form, name="hr_user_edit"),
    path("admin-portal/reports/", sa.reports_index, name="reports_index"),
    path("admin-portal/workflow/", sa.workflow_engine, name="workflow_engine"),
    path("admin-portal/audit/", sa.audit_log, name="audit_log"),
    path("admin-portal/settings/", sa.system_settings, name="system_settings"),

    # ---- Process Sub Admin workspaces --------------------------------
    path("workspace/<str:process>/", ws.dashboard, name="ws_dashboard"),
    path("workspace/<str:process>/products/", ws.products, name="ws_products"),
    path("workspace/<str:process>/materials/", ws.materials, name="ws_materials"),
    path("workspace/<str:process>/chemicals/", ws.chemicals, name="ws_chemicals"),
    path("workspace/<str:process>/machines/", ws.machines, name="ws_machines"),
    path("workspace/<str:process>/processes/", ws.processes, name="ws_processes"),
    path("workspace/<str:process>/operations/", ws.operations, name="ws_operations"),
    path("workspace/<str:process>/bom/", ws.bom, name="ws_bom"),
    path("workspace/<str:process>/routing/", ws.routing, name="ws_routing"),
    path("workspace/<str:process>/enter-id/", ws.enter_id, name="ws_enter_id"),
    path("workspace/<str:process>/active/", ws.active, name="ws_active"),
    path("workspace/<str:process>/queue/", ws.queue, name="ws_queue"),
    path("workspace/<str:process>/count/", ws.count, name="ws_count"),
    path("workspace/<str:process>/history/", ws.history, name="ws_history"),
    path("workspace/<str:process>/quality/", ws.quality, name="ws_quality"),
    path("workspace/<str:process>/defects/", ws.defects, name="ws_defects"),
    path("workspace/<str:process>/ncr/", ws.ncr, name="ws_ncr"),
    path("workspace/<str:process>/rework/", ws.rework, name="ws_rework"),
    path("workspace/<str:process>/documents/", ws.documents, name="ws_documents"),
    path("workspace/<str:process>/maintenance/", ws.maintenance, name="ws_maintenance"),
    path("workspace/<str:process>/machine-status/", ws.machine_status, name="ws_machine_status"),
    path("workspace/<str:process>/reports/", ws.reports, name="ws_reports"),
    path("workspace/<str:process>/profile/", ws.profile, name="ws_profile"),

    # ---- PDI & Dispatch Sub Admin ------------------------------------
    path("pdi/", pdi_views.dashboard, name="pdi_dashboard"),
    path("pdi/finished-goods/", pdi_views.finished_goods, name="pdi_finished_goods"),
    path("pdi/orders/", pdi_views.pdi_orders, name="pdi_orders"),
    path("pdi/orders/new/", pdi_views.pdi_order_create, name="pdi_order_create"),
    path("pdi/inspection/", pdi_views.pdi_inspection_list, name="pdi_inspection_list"),
    path("pdi/inspection/<str:pdi_id>/", pdi_views.pdi_inspection, name="pdi_inspection"),
    path("pdi/approval/", pdi_views.pdi_approval_list, name="pdi_approval_list"),
    path("pdi/approval/<str:pdi_id>/", pdi_views.pdi_approval, name="pdi_approval"),
    path("pdi/packing/", pdi_views.packing_orders, name="packing_orders"),
    path("pdi/packing/new/", pdi_views.packing_create, name="packing_create"),
    path("pdi/packing/<str:packing_id>/", pdi_views.packing_detail, name="packing_detail"),
    path("pdi/dispatch/", pdi_views.dispatch_orders, name="dispatch_orders"),
    path("pdi/dispatch/new/", pdi_views.dispatch_create, name="dispatch_create"),
    path("pdi/dispatch/planning/", pdi_views.dispatch_planning_list, name="dispatch_planning_list"),
    path("pdi/dispatch/planning/<str:dispatch_id>/", pdi_views.dispatch_planning,
         name="dispatch_planning"),
    path("pdi/shipment/", pdi_views.shipment_list, name="shipment_list"),
    path("pdi/shipment/<str:dispatch_id>/", pdi_views.shipment, name="shipment"),
    path("pdi/dispatch-history/", pdi_views.dispatch_history, name="dispatch_history"),
    path("pdi/documents/", pdi_views.documents, name="pdi_documents"),
    path("pdi/quality/", pdi_views.quality, name="pdi_quality"),
    path("pdi/reports/", pdi_views.reports, name="pdi_reports"),
    path("pdi/profile/", pdi_views.profile, name="pdi_profile"),

    # ---- Operator ----------------------------------------------------
    path("operator/", operator.dashboard, name="op_dashboard"),
    path("operator/documents/<str:doc_type>/", operator.documents, name="op_documents"),
    path("operator/<str:production_id>/", operator.product, name="op_product"),
    path("operator/<str:production_id>/components/", operator.components, name="op_components"),
    path("operator/<str:production_id>/<str:part_number>/", operator.component_operations,
         name="op_operations"),
    path("operator/<str:production_id>/<str:part_number>/<str:process>/",
         operator.operation_detail, name="op_operation"),
    path("operator/<str:production_id>/<str:part_number>/<str:process>/checksheet/",
         operator.checksheet, name="op_checksheet"),
    path("operator/<str:production_id>/<str:part_number>/<str:process>/counter/",
         operator.counter, name="op_counter"),
    path("operator/<str:production_id>/<str:part_number>/<str:process>/success/",
         operator.success, name="op_success"),
]
