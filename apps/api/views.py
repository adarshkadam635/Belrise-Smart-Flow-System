"""REST API viewsets - every endpoint is paginated, filtered and permissioned."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import AuditLog
from apps.core.permissions import accessible_processes
from apps.dispatch.models import DispatchOrder
from apps.documents.models import Document
from apps.inventory.models import BatchLot, FinishedGoods, StockMovement
from apps.maintenance.models import MaintenanceRequest
from apps.master_data.models import (
    BOM,
    ComponentOperation,
    Customer,
    DefectType,
    Machine,
    Operation,
    Process,
    Product,
    ProductComponent,
    QualityParameter,
    RawMaterial,
    Routing,
    Supplier,
)
from apps.organizations.models import Department, Plant, Shift
from apps.pdi.models import PackingOrder, PDIOrder
from apps.production.models import ProductionCount, ProductionOrder, ProductionProcess
from apps.quality.models import NCR, Defect, Inspection, Rejection, Rework

from . import serializers as S
from .permissions import BlocksOperators, IsMasterDataMaintainer, IsSuperAdmin, ProcessScoped

User = get_user_model()


class BaseViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, BlocksOperators]


# ==========================================================================
# Auth
# ==========================================================================
class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        from django.contrib.auth import authenticate, login
        from rest_framework_simplejwt.tokens import RefreshToken

        employee_id = (request.data.get("employee_id") or request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        user = authenticate(request, username=employee_id, password=password)
        if user is None:
            return Response(
                {"success": False,
                 "error": {"code": "invalid_credentials",
                           "detail": "Invalid User ID or password."}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        login(request, user)
        refresh = RefreshToken.for_user(user)
        return Response({
            "success": True,
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": S.UserSerializer(user).data,
        })


class LogoutView(APIView):
    def post(self, request):
        from django.contrib.auth import logout

        logout(request)
        return Response({"success": True})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(S.UserSerializer(request.user).data)


# ==========================================================================
# Accounts & organisation
# ==========================================================================
class UserViewSet(BaseViewSet):
    queryset = User.objects.all().prefetch_related("role_assignments__role").select_related("profile")
    permission_classes = [IsAuthenticated, IsSuperAdmin]
    search_fields = ["employee_id", "first_name", "last_name", "email"]
    filterset_fields = ["is_active"]
    ordering_fields = ["employee_id", "date_joined"]

    def get_serializer_class(self):
        if self.action in {"create", "update", "partial_update"}:
            return S.UserWriteSerializer
        return S.UserSerializer

    @action(detail=True, methods=["post"])
    def disable(self, request, pk=None):
        from apps.accounts.services import set_user_active

        user = self.get_object()
        set_user_active(user, False, actor=request.user, request=request,
                        reason=request.data.get("reason", ""))
        return Response({"success": True})

    @action(detail=True, methods=["post"])
    def enable(self, request, pk=None):
        from apps.accounts.services import set_user_active

        set_user_active(self.get_object(), True, actor=request.user, request=request)
        return Response({"success": True})

    @action(detail=True, methods=["post"], url_path="reset-password")
    def reset_password(self, request, pk=None):
        from apps.accounts.services import reset_password

        password = request.data.get("password")
        if not password or len(password) < 8:
            return Response(
                {"success": False,
                 "error": {"code": "weak_password",
                           "detail": "Password must be at least 8 characters."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reset_password(self.get_object(), password, actor=request.user, request=request)
        return Response({"success": True})


class PlantViewSet(BaseViewSet):
    queryset = Plant.objects.all()
    serializer_class = S.PlantSerializer
    search_fields = ["code", "name"]


class DepartmentViewSet(BaseViewSet):
    queryset = Department.objects.select_related("plant")
    serializer_class = S.DepartmentSerializer
    search_fields = ["code", "name"]


class ShiftViewSet(BaseViewSet):
    queryset = Shift.objects.select_related("plant")
    serializer_class = S.ShiftSerializer


# ==========================================================================
# Master data
# ==========================================================================
class MasterDataViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsMasterDataMaintainer, BlocksOperators]


class CustomerViewSet(MasterDataViewSet):
    queryset = Customer.objects.all()
    serializer_class = S.CustomerSerializer
    search_fields = ["code", "name", "city"]
    filterset_fields = ["is_active"]


class SupplierViewSet(MasterDataViewSet):
    queryset = Supplier.objects.all()
    serializer_class = S.SupplierSerializer
    search_fields = ["code", "name"]


class ProcessViewSet(MasterDataViewSet):
    queryset = Process.objects.all()
    serializer_class = S.ProcessSerializer


class MachineViewSet(MasterDataViewSet):
    queryset = Machine.objects.select_related("process", "plant")
    serializer_class = S.MachineSerializer
    search_fields = ["machine_id", "name", "machine_type", "location"]
    filterset_fields = ["process", "status", "is_active"]
    ordering_fields = ["machine_id", "status"]

    def get_queryset(self):
        qs = super().get_queryset()
        allowed = accessible_processes(self.request.user)
        if allowed is not None:
            qs = qs.filter(process__code__in=allowed)
        return qs


class OperationViewSet(MasterDataViewSet):
    queryset = Operation.objects.select_related("process")
    serializer_class = S.OperationSerializer
    search_fields = ["code", "name"]
    filterset_fields = ["process", "is_active"]


class RawMaterialViewSet(MasterDataViewSet):
    queryset = RawMaterial.objects.select_related("supplier")
    serializer_class = S.RawMaterialSerializer
    search_fields = ["material_code", "name"]
    filterset_fields = ["material_type", "is_active"]


class ProductViewSet(MasterDataViewSet):
    queryset = Product.objects.select_related("customer").prefetch_related("components")
    serializer_class = S.ProductSerializer
    search_fields = ["product_code", "part_number", "name", "category"]
    filterset_fields = ["category", "customer", "is_active"]
    ordering_fields = ["product_code", "name"]

    @action(detail=True, methods=["get"])
    def components(self, request, pk=None):
        product = self.get_object()
        data = S.ProductComponentSerializer(
            product.components.filter(is_active=True), many=True
        ).data
        return Response(data)

    @action(detail=True, methods=["get"])
    def bom(self, request, pk=None):
        product = self.get_object()
        bom = product.active_bom
        if bom is None:
            return Response({"detail": "No active BOM for this product."},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(S.BOMSerializer(bom).data)

    @action(detail=True, methods=["get"])
    def routing(self, request, pk=None):
        product = self.get_object()
        routing = product.active_routing
        if routing is None:
            return Response({"detail": "No active routing for this product."},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(S.RoutingSerializer(routing).data)

    @action(detail=True, methods=["get"], url_path="quality-parameters")
    def quality_parameters(self, request, pk=None):
        qs = QualityParameter.objects.filter(product=self.get_object(), is_active=True)
        return Response(S.QualityParameterSerializer(qs, many=True).data)


class ProductComponentViewSet(MasterDataViewSet):
    queryset = ProductComponent.objects.select_related("product", "primary_process")
    serializer_class = S.ProductComponentSerializer
    search_fields = ["part_number", "name"]
    filterset_fields = ["product", "primary_process", "is_active"]


class ComponentOperationViewSet(MasterDataViewSet):
    queryset = ComponentOperation.objects.select_related(
        "component", "process", "operation", "machine"
    ).prefetch_related("instructions")
    serializer_class = S.ComponentOperationSerializer
    filterset_fields = ["component", "process", "operation"]


class BOMViewSet(MasterDataViewSet):
    queryset = BOM.objects.select_related("product").prefetch_related("items__material")
    serializer_class = S.BOMSerializer
    filterset_fields = ["product", "is_active"]


class RoutingViewSet(MasterDataViewSet):
    queryset = Routing.objects.select_related("product").prefetch_related("steps__process")
    serializer_class = S.RoutingSerializer
    filterset_fields = ["product", "is_active"]


class QualityParameterViewSet(MasterDataViewSet):
    queryset = QualityParameter.objects.all()
    serializer_class = S.QualityParameterSerializer
    filterset_fields = ["process", "product", "component", "operation", "is_checksheet"]


class DefectTypeViewSet(MasterDataViewSet):
    queryset = DefectType.objects.select_related("process")
    serializer_class = S.DefectTypeSerializer
    search_fields = ["code", "name"]
    filterset_fields = ["process", "severity", "is_active"]


# ==========================================================================
# Production
# ==========================================================================
class ProductionOrderViewSet(BaseViewSet):
    queryset = ProductionOrder.objects.select_related(
        "product", "customer", "current_process"
    ).prefetch_related("processes__process", "components__component")
    serializer_class = S.ProductionOrderSerializer
    permission_classes = [IsAuthenticated, BlocksOperators, ProcessScoped]
    lookup_field = "production_id"
    lookup_value_regex = "[^/]+"
    search_fields = ["production_id", "product__name", "product__product_code",
                     "customer__name"]
    filterset_fields = ["status", "priority", "product", "customer"]
    ordering_fields = ["created_at", "due_date", "production_id"]

    def get_queryset(self):
        qs = super().get_queryset()
        allowed = accessible_processes(self.request.user)
        if allowed is not None:
            qs = qs.filter(processes__process__code__in=allowed).distinct()
        return qs

    def get_serializer_class(self):
        if self.action == "create":
            return S.ProductionOrderCreateSerializer
        return S.ProductionOrderSerializer

    def create(self, request, *args, **kwargs):
        serializer = S.ProductionOrderCreateSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        order = serializer.save()
        return Response(
            S.ProductionOrderSerializer(order).data, status=status.HTTP_201_CREATED
        )

    def _process_for(self, order, request):
        code = request.data.get("process")
        if code:
            pp = order.processes.filter(process__code=code.upper()).first()
        else:
            pp = order.processes.filter(process=order.current_process).first()
        if pp is None:
            raise DjangoValidationError("No matching routing step for this Production ID.")
        return pp

    @action(detail=True, methods=["post"])
    def start(self, request, production_id=None):
        from apps.production.services import start_process

        order = self.get_object()
        pp = self._process_for(order, request)
        machine = Machine.objects.filter(pk=request.data.get("machine")).first()
        start_process(pp, actor=request.user, machine=machine, request=request)
        return Response(S.ProductionProcessSerializer(pp).data)

    @action(detail=True, methods=["post"])
    def count(self, request, production_id=None):
        from apps.production.services import submit_production_count

        order = self.get_object()
        pp = self._process_for(order, request)
        payload = request.data
        count = submit_production_count(
            production_process=pp,
            input_quantity=int(payload.get("input_quantity", 0)),
            good_quantity=int(payload.get("good_quantity", 0)),
            rework_quantity=int(payload.get("rework_quantity", 0)),
            reject_quantity=int(payload.get("reject_quantity", 0)),
            pending_quantity=int(payload.get("pending_quantity", 0)),
            machine=Machine.objects.filter(pk=payload.get("machine")).first(),
            operator=User.objects.filter(pk=payload.get("operator")).first() or request.user,
            shift=Shift.objects.filter(pk=payload.get("shift")).first(),
            component=ProductComponent.objects.filter(pk=payload.get("component")).first(),
            operation=Operation.objects.filter(pk=payload.get("operation")).first(),
            paint_batch=payload.get("paint_batch", ""),
            consumables=payload.get("consumables") or {},
            remarks=payload.get("remarks", ""),
            actor=request.user,
            request=request,
        )
        return Response(S.ProductionCountSerializer(count).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def complete(self, request, production_id=None):
        from apps.production.services import complete_process

        order = self.get_object()
        pp = self._process_for(order, request)
        complete_process(
            pp, actor=request.user, request=request,
            override_reason=request.data.get("override_reason", ""),
        )
        return Response(S.ProductionProcessSerializer(pp).data)

    @action(detail=True, methods=["get"], url_path="quality-gate")
    def quality_gate(self, request, production_id=None):
        from apps.production.services import quality_gate

        order = self.get_object()
        pp = self._process_for(order, request)
        gate = quality_gate(pp)
        return Response({"allowed": gate.allowed, "reasons": gate.reasons})

    @action(detail=True, methods=["get"])
    def genealogy(self, request, production_id=None):
        from apps.production.services import genealogy

        order = self.get_object()
        data = genealogy(order)
        return Response({
            "production_id": order.production_id,
            "product": S.ProductSerializer(data["product"]).data,
            "processes": S.ProductionProcessSerializer(data["processes"], many=True).data,
            "counts": S.ProductionCountSerializer(data["counts"], many=True).data,
            "inspections": S.InspectionSerializer(data["inspections"], many=True).data,
            "ncrs": S.NCRSerializer(data["ncrs"], many=True).data,
            "pdi_orders": S.PDIOrderSerializer(data["pdi_orders"], many=True).data,
            "packing_orders": S.PackingOrderSerializer(data["packing_orders"], many=True).data,
            "dispatch_orders": S.DispatchOrderSerializer(data["dispatch_orders"], many=True).data,
        })


class ProductionProcessViewSet(BaseViewSet):
    queryset = ProductionProcess.objects.select_related(
        "production_order__product", "process", "machine", "operator"
    )
    serializer_class = S.ProductionProcessSerializer
    permission_classes = [IsAuthenticated, BlocksOperators, ProcessScoped]
    filterset_fields = ["process", "status"]
    ordering_fields = ["queue_sequence", "sequence"]

    def get_queryset(self):
        qs = super().get_queryset()
        allowed = accessible_processes(self.request.user)
        if allowed is not None:
            qs = qs.filter(process__code__in=allowed)
        return qs


class ProductionCountViewSet(BaseViewSet):
    queryset = ProductionCount.objects.select_related(
        "production_order", "production_process__process", "machine", "operator", "shift"
    )
    serializer_class = S.ProductionCountSerializer
    filterset_fields = ["production_order", "production_process", "count_date"]
    search_fields = ["production_order__production_id"]
    ordering_fields = ["count_date", "created_at"]


# ==========================================================================
# Quality
# ==========================================================================
class InspectionViewSet(BaseViewSet):
    queryset = Inspection.objects.select_related(
        "production_order", "process", "inspector"
    ).prefetch_related("results")
    serializer_class = S.InspectionSerializer
    filterset_fields = ["status", "process", "inspection_type", "production_order"]
    search_fields = ["inspection_no", "production_order__production_id"]

    def create(self, request, *args, **kwargs):
        serializer = S.InspectionCreateSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        inspection = serializer.save()
        return Response(S.InspectionSerializer(inspection).data,
                        status=status.HTTP_201_CREATED)


class NCRViewSet(BaseViewSet):
    queryset = NCR.objects.select_related("production_order", "process", "owner")
    serializer_class = S.NCRSerializer
    filterset_fields = ["status", "process", "severity"]
    search_fields = ["ncr_number", "issue", "production_order__production_id"]

    def perform_create(self, serializer):
        from apps.core.utils import next_sequence

        serializer.save(
            ncr_number=next_sequence(NCR, "ncr_number", "NCR"),
            created_by=self.request.user,
        )

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        from apps.quality.services import close_ncr

        close_ncr(
            self.get_object(),
            corrective_action=request.data.get("corrective_action", ""),
            preventive_action=request.data.get("preventive_action", ""),
            actor=request.user, request=request,
        )
        return Response({"success": True})


class DefectViewSet(BaseViewSet):
    queryset = Defect.objects.select_related("defect_type", "production_order")
    serializer_class = S.DefectSerializer
    filterset_fields = ["status", "severity", "defect_type"]


class ReworkViewSet(BaseViewSet):
    queryset = Rework.objects.select_related("production_order", "process")
    serializer_class = S.ReworkSerializer
    filterset_fields = ["status", "process"]
    search_fields = ["reference_no", "reason"]


class RejectionViewSet(BaseViewSet):
    queryset = Rejection.objects.select_related("production_order", "process", "reason")
    serializer_class = S.RejectionSerializer
    filterset_fields = ["status", "process"]


# ==========================================================================
# Inventory / documents / maintenance
# ==========================================================================
class FinishedGoodsViewSet(BaseViewSet):
    queryset = FinishedGoods.objects.select_related("production_order", "product", "batch")
    serializer_class = S.FinishedGoodsSerializer
    search_fields = ["production_order__production_id", "product__name"]


class BatchLotViewSet(BaseViewSet):
    queryset = BatchLot.objects.all()
    serializer_class = S.BatchLotSerializer
    search_fields = ["lot_number"]


class StockMovementViewSet(BaseViewSet):
    queryset = StockMovement.objects.select_related("material", "product")
    serializer_class = S.StockMovementSerializer
    filterset_fields = ["movement_type", "material", "product"]


class DocumentViewSet(BaseViewSet):
    queryset = Document.objects.select_related("product", "process", "approved_by")
    serializer_class = S.DocumentSerializer
    filterset_fields = ["document_type", "approval_status", "process", "product", "is_active"]
    search_fields = ["document_id", "title"]

    def get_queryset(self):
        qs = super().get_queryset()
        from apps.core.permissions import is_operator, is_super_admin

        if is_operator(self.request.user) and not is_super_admin(self.request.user):
            qs = qs.visible_to_operators()
        return qs

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        from apps.documents.services import approve_document

        approve_document(self.get_object(), approver=request.user,
                         comments=request.data.get("comments", ""), request=request)
        return Response({"success": True})

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        from apps.documents.services import reject_document

        reject_document(self.get_object(), approver=request.user,
                        comments=request.data.get("comments", ""), request=request)
        return Response({"success": True})


class MaintenanceRequestViewSet(BaseViewSet):
    queryset = MaintenanceRequest.objects.select_related("machine", "assigned_technician")
    serializer_class = S.MaintenanceRequestSerializer
    filterset_fields = ["status", "request_type", "machine", "priority"]
    search_fields = ["request_no", "issue"]


# ==========================================================================
# PDI / Dispatch
# ==========================================================================
class PDIOrderViewSet(BaseViewSet):
    queryset = PDIOrder.objects.select_related(
        "production_order", "product", "customer"
    ).prefetch_related("approvals")
    serializer_class = S.PDIOrderSerializer
    filterset_fields = ["status", "inspection_status", "customer"]
    search_fields = ["pdi_id", "production_order__production_id"]

    def create(self, request, *args, **kwargs):
        from apps.pdi.services import create_pdi_order

        order = get_object_or_404(
            ProductionOrder, pk=request.data.get("production_order")
        )
        pdi = create_pdi_order(
            production_order=order, quantity=int(request.data.get("quantity", 0)),
            actor=request.user, request=request,
        )
        return Response(S.PDIOrderSerializer(pdi).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def inspect(self, request, pk=None):
        from apps.pdi.services import submit_pdi_inspection

        inspection = submit_pdi_inspection(
            self.get_object(), rows=request.data.get("rows", []),
            inspector=request.user, remarks=request.data.get("remarks", ""),
            request=request,
        )
        return Response(S.PDIInspectionSerializer(inspection).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        from apps.pdi.services import approve_pdi

        pdi = approve_pdi(self.get_object(), approver=request.user,
                          comments=request.data.get("comments", ""), request=request)
        return Response(S.PDIOrderSerializer(pdi).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        from apps.pdi.services import reject_pdi

        pdi = reject_pdi(self.get_object(), approver=request.user,
                         comments=request.data.get("comments", ""), request=request)
        return Response(S.PDIOrderSerializer(pdi).data)


class PackingOrderViewSet(BaseViewSet):
    queryset = PackingOrder.objects.select_related(
        "production_order", "product"
    ).prefetch_related("packages")
    serializer_class = S.PackingOrderSerializer
    filterset_fields = ["status"]
    search_fields = ["packing_id", "production_order__production_id"]

    @action(detail=True, methods=["post"], url_path="generate-labels")
    def generate_labels(self, request, pk=None):
        from apps.pdi.services import generate_packages

        packing = self.get_object()
        generate_packages(packing, actor=request.user)
        return Response(S.PackingOrderSerializer(packing).data)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        from apps.pdi.services import complete_packing

        packing = complete_packing(self.get_object(), actor=request.user, request=request)
        return Response(S.PackingOrderSerializer(packing).data)


class DispatchOrderViewSet(BaseViewSet):
    queryset = DispatchOrder.objects.select_related("customer", "transporter").prefetch_related(
        "items__production_order", "shipment"
    )
    serializer_class = S.DispatchOrderSerializer
    filterset_fields = ["status", "customer"]
    search_fields = ["dispatch_id", "vehicle_number", "customer__name"]

    @action(detail=True, methods=["post"], url_path="set-status")
    def set_status(self, request, pk=None):
        from apps.dispatch.services import set_dispatch_status

        order = set_dispatch_status(
            self.get_object(), request.data.get("status"), actor=request.user,
            request=request, note=request.data.get("note", ""),
        )
        return Response(S.DispatchOrderSerializer(order).data)

    @action(detail=False, methods=["get"], url_path="release-check")
    def release_check(self, request):
        from apps.dispatch.services import release_check

        order = get_object_or_404(
            ProductionOrder, production_id=request.query_params.get("production_id", "")
        )
        reasons = release_check(order)
        return Response({"production_id": order.production_id,
                         "releasable": not reasons, "reasons": reasons})


# ==========================================================================
# Audit & reports
# ==========================================================================
class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user")
    serializer_class = S.AuditLogSerializer
    permission_classes = [IsAuthenticated, IsSuperAdmin]
    filterset_fields = ["action", "module", "user", "production_id"]
    search_fields = ["object_label", "production_id", "reason"]
    ordering_fields = ["timestamp"]


class ReportsView(APIView):
    """Aggregated dashboard/report payloads, all computed from the database."""

    permission_classes = [IsAuthenticated, BlocksOperators]

    def get(self, request):
        from apps.reporting import selectors

        report = request.query_params.get("report", "super_admin")
        process_code = request.query_params.get("process")
        process = Process.objects.filter(code=(process_code or "").upper()).first()

        if report == "process" and process:
            data = selectors.process_dashboard(process)
            data.pop("process", None)
            data["recent_activities"] = [a.headline for a in data.get("recent_activities", [])]
            data["machine_utilisation"] = [
                {k: v for k, v in row.items() if k != "machine"}
                for row in data.get("machine_utilisation", [])
            ]
            return Response(data)
        if report == "pdi":
            return Response(_strip(selectors.pdi_dashboard()))
        if report == "oee":
            return Response(selectors.oee(process))
        if report == "trend":
            return Response(selectors.production_trend(process))
        if report == "quality":
            return Response(selectors.quality_analysis(process))
        if report == "inventory":
            return Response(selectors.inventory_levels())
        if report == "paint":
            return Response(selectors.paint_consumption())
        return Response(_strip(selectors.super_admin_dashboard()))


def _strip(data: dict) -> dict:
    out = {}
    for key, value in data.items():
        if key == "recent_activities":
            out[key] = [a.headline for a in value]
        elif hasattr(value, "_meta"):
            out[key] = str(value)
        else:
            out[key] = value
    return out


class ScanView(APIView):
    """Resolve a scanned barcode / QR payload to its production context."""

    def post(self, request):
        from apps.core.barcode import parse_payload

        parsed = parse_payload(request.data.get("payload", ""))
        production_id = parsed.get("production_id")
        if not production_id:
            return Response({"success": False, "parsed": parsed,
                             "error": {"code": "unresolved",
                                       "detail": "Scan did not resolve to a Production ID."}},
                            status=status.HTTP_400_BAD_REQUEST)
        order = ProductionOrder.objects.filter(production_id=production_id).first()
        if order is None:
            return Response({"success": False, "parsed": parsed,
                             "error": {"code": "not_found",
                                       "detail": f"{production_id} not found."}},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({"success": True, "parsed": parsed,
                         "order": S.ProductionOrderSerializer(order).data})
