"""REST API routes (see docs/API.md)."""
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from . import views

app_name = "api"

router = DefaultRouter()
router.register("users", views.UserViewSet, basename="user")
router.register("plants", views.PlantViewSet, basename="plant")
router.register("departments", views.DepartmentViewSet, basename="department")
router.register("shifts", views.ShiftViewSet, basename="shift")

router.register("customers", views.CustomerViewSet, basename="customer")
router.register("suppliers", views.SupplierViewSet, basename="supplier")
router.register("processes", views.ProcessViewSet, basename="process")
router.register("machines", views.MachineViewSet, basename="machine")
router.register("operations", views.OperationViewSet, basename="operation")
router.register("raw-materials", views.RawMaterialViewSet, basename="rawmaterial")
router.register("products", views.ProductViewSet, basename="product")
router.register("components", views.ProductComponentViewSet, basename="component")
router.register("component-operations", views.ComponentOperationViewSet,
                basename="componentoperation")
router.register("bom", views.BOMViewSet, basename="bom")
router.register("routing", views.RoutingViewSet, basename="routing")
router.register("quality-parameters", views.QualityParameterViewSet, basename="qualityparameter")
router.register("defect-types", views.DefectTypeViewSet, basename="defecttype")

router.register("production-orders", views.ProductionOrderViewSet, basename="productionorder")
router.register("production-processes", views.ProductionProcessViewSet,
                basename="productionprocess")
router.register("production-counts", views.ProductionCountViewSet, basename="productioncount")

router.register("inspections", views.InspectionViewSet, basename="inspection")
router.register("ncr", views.NCRViewSet, basename="ncr")
router.register("defects", views.DefectViewSet, basename="defect")
router.register("rework", views.ReworkViewSet, basename="rework")
router.register("rejection", views.RejectionViewSet, basename="rejection")

router.register("finished-goods", views.FinishedGoodsViewSet, basename="finishedgoods")
router.register("batches", views.BatchLotViewSet, basename="batchlot")
router.register("stock-movements", views.StockMovementViewSet, basename="stockmovement")
router.register("documents", views.DocumentViewSet, basename="document")
router.register("maintenance", views.MaintenanceRequestViewSet, basename="maintenancerequest")

router.register("pdi", views.PDIOrderViewSet, basename="pdiorder")
router.register("packing", views.PackingOrderViewSet, basename="packingorder")
router.register("dispatch", views.DispatchOrderViewSet, basename="dispatchorder")

router.register("audit", views.AuditLogViewSet, basename="auditlog")

urlpatterns = [
    path("auth/login/", views.LoginView.as_view(), name="login"),
    path("auth/logout/", views.LogoutView.as_view(), name="logout"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/me/", views.me, name="me"),
    path("reports/", views.ReportsView.as_view(), name="reports"),
    path("scan/", views.ScanView.as_view(), name="scan"),
    path("", include(router.urls)),
]
