"""REST serializers for BUDVE SmartFlow."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.dispatch.models import DispatchItem, DispatchOrder, Shipment
from apps.documents.models import Document
from apps.inventory.models import BatchLot, FinishedGoods, StockMovement
from apps.maintenance.models import MaintenanceRequest
from apps.master_data.models import (
    BOM,
    BOMItem,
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
    RoutingStep,
    Supplier,
)
from apps.organizations.models import Department, Plant, Shift
from apps.pdi.models import PackingOrder, PackingPackage, PDIApproval, PDIInspection, PDIOrder
from apps.production.models import (
    ProductionComponent,
    ProductionCount,
    ProductionOrder,
    ProductionProcess,
    ProductionStage,
)
from apps.quality.models import NCR, Defect, Inspection, InspectionResult, Rejection, Rework

User = get_user_model()


# ==========================================================================
# Accounts & organisation
# ==========================================================================
class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ["id", "code", "name", "description", "is_active"]


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    roles = serializers.SerializerMethodField()
    role_label = serializers.CharField(read_only=True)
    department = serializers.SerializerMethodField()
    process = serializers.SerializerMethodField()
    machine = serializers.SerializerMethodField()
    shift = serializers.SerializerMethodField()
    plant = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "employee_id", "first_name", "last_name", "full_name", "email",
            "phone", "is_active", "roles", "role_label", "department", "process",
            "machine", "shift", "plant", "date_joined",
        ]
        read_only_fields = ["id", "date_joined"]

    def get_roles(self, obj):
        return obj.role_codes

    def _profile_attr(self, obj, attr, field="name"):
        profile = getattr(obj, "profile", None)
        value = getattr(profile, attr, None) if profile else None
        return getattr(value, field, None) if value else None

    def get_department(self, obj):
        return self._profile_attr(obj, "department")

    def get_process(self, obj):
        return self._profile_attr(obj, "process")

    def get_machine(self, obj):
        return self._profile_attr(obj, "machine", "machine_id")

    def get_shift(self, obj):
        return self._profile_attr(obj, "shift")

    def get_plant(self, obj):
        return self._profile_attr(obj, "plant")


class UserWriteSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, min_length=8)
    roles = serializers.ListField(child=serializers.CharField(), required=False)

    class Meta:
        model = User
        fields = [
            "employee_id", "first_name", "last_name", "email", "phone",
            "is_active", "password", "roles",
        ]

    def create(self, validated_data):
        from apps.accounts.services import create_user

        roles = validated_data.pop("roles", [])
        password = validated_data.pop("password", None) or User.objects.make_random_password()
        request = self.context.get("request")
        return create_user(
            password=password, roles=roles, actor=getattr(request, "user", None),
            request=request, **validated_data,
        )

    def update(self, instance, validated_data):
        from apps.accounts.services import assign_roles, reset_password

        roles = validated_data.pop("roles", None)
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        request = self.context.get("request")
        if roles is not None:
            assign_roles(instance, roles, actor=getattr(request, "user", None), request=request)
        if password:
            reset_password(instance, password, actor=getattr(request, "user", None),
                           request=request)
        return instance


class PlantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Plant
        fields = ["id", "code", "name", "location", "organization", "is_active"]


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "code", "name", "plant", "head", "is_active"]


class ShiftSerializer(serializers.ModelSerializer):
    window = serializers.CharField(read_only=True)

    class Meta:
        model = Shift
        fields = ["id", "code", "name", "start_time", "end_time", "window", "plant"]


# ==========================================================================
# Master data
# ==========================================================================
class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ["id", "code", "name", "contact_person", "email", "phone", "city", "is_active"]


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ["id", "code", "name", "contact_person", "email", "phone", "is_active"]


class ProcessSerializer(serializers.ModelSerializer):
    slug = serializers.CharField(read_only=True)

    class Meta:
        model = Process
        fields = [
            "id", "code", "slug", "name", "sequence", "supervisor_title",
            "requires_stages", "tracks_consumables", "accent_color", "is_active",
        ]


class MachineSerializer(serializers.ModelSerializer):
    process_name = serializers.CharField(source="process.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Machine
        fields = [
            "id", "machine_id", "name", "machine_type", "process", "process_name",
            "location", "capacity", "status", "status_display", "manufacturer",
            "model_number", "serial_number", "last_maintenance", "next_maintenance",
            "maintenance_interval_days", "is_active",
        ]


class OperationSerializer(serializers.ModelSerializer):
    process_name = serializers.CharField(source="process.name", read_only=True)

    class Meta:
        model = Operation
        fields = [
            "id", "code", "name", "process", "process_name",
            "standard_time_min", "sequence", "is_active",
        ]


class RawMaterialSerializer(serializers.ModelSerializer):
    stock_status = serializers.CharField(read_only=True)
    stock_status_label = serializers.CharField(read_only=True)

    class Meta:
        model = RawMaterial
        fields = [
            "id", "material_code", "name", "material_type", "uom", "current_stock",
            "minimum_stock", "supplier", "stock_status", "stock_status_label", "is_active",
        ]


class ProductComponentSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ProductComponent
        fields = [
            "id", "uid", "part_number", "name", "quantity_per_assembly", "sequence",
            "dimensions", "material", "primary_process", "primary_operation",
            "image_url", "is_active",
        ]

    def get_image_url(self, obj):
        return obj.image.url if obj.image else None


class ProductSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    components = ProductComponentSerializer(many=True, read_only=True)
    revision_label = serializers.CharField(read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id", "uid", "product_code", "part_number", "name", "category",
            "customer", "customer_name", "drawing_number", "revision_number",
            "revision_date", "revision_label", "uom", "description",
            "standard_target_qty", "image_url", "components", "is_active",
        ]

    def get_image_url(self, obj):
        return obj.image.url if obj.image else None


class ComponentOperationSerializer(serializers.ModelSerializer):
    instructions = serializers.SerializerMethodField()
    machine_id = serializers.CharField(source="machine.machine_id", read_only=True)
    operation_name = serializers.CharField(source="operation.name", read_only=True)
    process_code = serializers.CharField(source="process.code", read_only=True)

    class Meta:
        model = ComponentOperation
        fields = [
            "id", "component", "process", "process_code", "operation", "operation_name",
            "sequence", "machine", "machine_id", "fixture_die", "spec_values",
            "expected_result", "instructions",
        ]

    def get_instructions(self, obj):
        return [{"sequence": i.sequence, "text": i.text} for i in obj.instructions.all()]


class BOMItemSerializer(serializers.ModelSerializer):
    material_code = serializers.CharField(source="material.material_code", read_only=True)
    material_name = serializers.CharField(source="material.name", read_only=True)
    uom = serializers.CharField(read_only=True)

    class Meta:
        model = BOMItem
        fields = [
            "id", "material", "material_code", "material_name", "uom",
            "quantity_per_unit", "scrap_percent", "alternative_material", "sequence",
        ]


class BOMSerializer(serializers.ModelSerializer):
    items = BOMItemSerializer(many=True, read_only=True)

    class Meta:
        model = BOM
        fields = ["id", "product", "revision", "effective_date", "remarks", "items", "is_active"]


class RoutingStepSerializer(serializers.ModelSerializer):
    process_name = serializers.CharField(source="process.name", read_only=True)
    operation_name = serializers.CharField(source="operation.name", read_only=True)
    machine_id = serializers.CharField(source="machine.machine_id", read_only=True)

    class Meta:
        model = RoutingStep
        fields = [
            "id", "step_no", "process", "process_name", "operation", "operation_name",
            "machine", "machine_id", "standard_time_min", "is_required",
            "skip_allowed", "quality_gate",
        ]


class RoutingSerializer(serializers.ModelSerializer):
    steps = RoutingStepSerializer(many=True, read_only=True)

    class Meta:
        model = Routing
        fields = ["id", "product", "revision", "effective_date", "steps", "is_active"]


class QualityParameterSerializer(serializers.ModelSerializer):
    class Meta:
        model = QualityParameter
        fields = [
            "id", "name", "process", "product", "component", "operation",
            "specification", "lower_limit", "upper_limit", "uom", "sequence",
            "is_critical", "is_checksheet", "is_active",
        ]


class DefectTypeSerializer(serializers.ModelSerializer):
    process_name = serializers.CharField(source="process.name", read_only=True)

    class Meta:
        model = DefectType
        fields = ["id", "code", "name", "process", "process_name", "category",
                  "severity", "default_status", "is_active"]


# ==========================================================================
# Production
# ==========================================================================
class ProductionProcessSerializer(serializers.ModelSerializer):
    process_code = serializers.CharField(source="process.code", read_only=True)
    process_name = serializers.CharField(source="process.name", read_only=True)
    machine_id = serializers.CharField(source="machine.machine_id", read_only=True)
    operator_name = serializers.CharField(source="operator.full_name", read_only=True)
    production_id = serializers.CharField(read_only=True)

    class Meta:
        model = ProductionProcess
        fields = [
            "id", "production_id", "process", "process_code", "process_name", "sequence",
            "queue_sequence", "status", "machine", "machine_id", "operator",
            "operator_name", "input_quantity", "good_quantity", "rework_quantity",
            "reject_quantity", "pending_quantity", "started_at", "completed_at",
        ]


class ProductionComponentSerializer(serializers.ModelSerializer):
    part_number = serializers.CharField(source="component.part_number", read_only=True)
    name = serializers.CharField(source="component.name", read_only=True)
    pending_quantity = serializers.IntegerField(read_only=True)

    class Meta:
        model = ProductionComponent
        fields = [
            "id", "component", "part_number", "name",
            "required_quantity", "completed_quantity", "pending_quantity",
        ]


class ProductionOrderSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    current_process_name = serializers.CharField(source="current_process.name", read_only=True)
    pending_quantity = serializers.IntegerField(read_only=True)
    completion_percent = serializers.FloatField(read_only=True)
    processes = ProductionProcessSerializer(many=True, read_only=True)
    components = ProductionComponentSerializer(many=True, read_only=True)

    class Meta:
        model = ProductionOrder
        fields = [
            "id", "uid", "production_id", "product", "product_code", "product_name",
            "customer", "customer_name", "plant", "target_quantity",
            "completed_quantity", "pending_quantity", "completion_percent",
            "priority", "status", "current_process", "current_process_name",
            "batch_lot", "start_date", "due_date", "completed_date", "remarks",
            "processes", "components", "created_at",
        ]
        read_only_fields = ["production_id", "completed_quantity", "uid"]


class ProductionOrderCreateSerializer(serializers.Serializer):
    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects.all())
    target_quantity = serializers.IntegerField(min_value=1)
    customer = serializers.PrimaryKeyRelatedField(
        queryset=Customer.objects.all(), required=False, allow_null=True
    )
    due_date = serializers.DateField(required=False, allow_null=True)
    priority = serializers.CharField(required=False, default="MEDIUM")
    batch_lot = serializers.CharField(required=False, allow_blank=True, default="")
    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    def create(self, validated_data):
        from apps.production.services import create_production_order

        request = self.context.get("request")
        return create_production_order(
            actor=getattr(request, "user", None), request=request, **validated_data
        )


class ProductionCountSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    process_name = serializers.CharField(
        source="production_process.process.name", read_only=True
    )
    operator_name = serializers.CharField(source="operator.full_name", read_only=True)
    machine_id = serializers.CharField(source="machine.machine_id", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)

    class Meta:
        model = ProductionCount
        fields = [
            "id", "uid", "production_id", "production_process", "process_name",
            "component", "operation", "machine", "machine_id", "operator",
            "operator_name", "shift", "shift_name", "count_date", "start_time",
            "end_time", "input_quantity", "good_quantity", "rework_quantity",
            "reject_quantity", "pending_quantity", "paint_batch", "consumables",
            "remarks", "created_at",
        ]
        read_only_fields = ["uid", "created_at"]

    def validate(self, attrs):
        total = (
            attrs.get("good_quantity", 0) + attrs.get("rework_quantity", 0)
            + attrs.get("reject_quantity", 0) + attrs.get("pending_quantity", 0)
        )
        if attrs.get("input_quantity", 0) != total:
            raise serializers.ValidationError({
                "input_quantity": (
                    "Input must equal Good + Rework + Reject + Pending "
                    f"(got {attrs.get('input_quantity', 0)} vs {total})."
                )
            })
        return attrs


class ProductionStageSerializer(serializers.ModelSerializer):
    stage_name = serializers.CharField(source="stage.name", read_only=True)

    class Meta:
        model = ProductionStage
        fields = [
            "id", "production_process", "stage", "stage_name", "sequence",
            "status", "machine", "operator", "started_at", "completed_at",
        ]


# ==========================================================================
# Quality
# ==========================================================================
class InspectionResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = InspectionResult
        fields = [
            "id", "sequence", "parameter", "parameter_name", "specification",
            "lower_limit", "upper_limit", "actual_value", "result",
        ]
        read_only_fields = ["result"]


class InspectionSerializer(serializers.ModelSerializer):
    results = InspectionResultSerializer(many=True, read_only=True)
    production_id = serializers.CharField(read_only=True)
    inspector_name = serializers.CharField(source="inspector.full_name", read_only=True)

    class Meta:
        model = Inspection
        fields = [
            "id", "uid", "inspection_no", "inspection_type", "production_order",
            "production_id", "production_process", "process", "component", "operation",
            "inspection_date", "inspector", "inspector_name", "sample_size",
            "accepted_quantity", "rejected_quantity", "status", "remarks", "results",
        ]
        read_only_fields = ["inspection_no", "status", "uid"]


class InspectionCreateSerializer(serializers.Serializer):
    production_order = serializers.PrimaryKeyRelatedField(
        queryset=ProductionOrder.objects.all()
    )
    production_process = serializers.PrimaryKeyRelatedField(
        queryset=ProductionProcess.objects.all(), required=False, allow_null=True
    )
    inspection_type = serializers.CharField(required=False, default="IN_PROCESS")
    sample_size = serializers.IntegerField(required=False, default=0)
    accepted_quantity = serializers.IntegerField(required=False, default=0)
    rejected_quantity = serializers.IntegerField(required=False, default=0)
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    rows = serializers.ListField(child=serializers.DictField(), allow_empty=False)

    def create(self, validated_data):
        from apps.quality.services import submit_inspection

        request = self.context.get("request")
        return submit_inspection(
            inspector=getattr(request, "user", None), request=request, **validated_data
        )


class NCRSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    process_name = serializers.CharField(source="process.name", read_only=True)

    class Meta:
        model = NCR
        fields = [
            "id", "uid", "ncr_number", "production_order", "production_id", "product",
            "process", "process_name", "machine", "operator", "defect_type", "issue",
            "quantity", "severity", "root_cause", "containment_action",
            "corrective_action", "preventive_action", "owner", "due_date", "status",
            "created_at",
        ]
        read_only_fields = ["ncr_number", "uid"]


class DefectSerializer(serializers.ModelSerializer):
    code = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)

    class Meta:
        model = Defect
        fields = [
            "id", "defect_type", "code", "name", "production_order",
            "production_process", "quantity", "severity", "status",
            "detected_on", "description",
        ]


class ReworkSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)

    class Meta:
        model = Rework
        fields = [
            "id", "reference_no", "production_order", "production_id", "process",
            "quantity", "reason", "operator", "rework_date", "status", "remarks",
        ]
        read_only_fields = ["reference_no"]


class RejectionSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    reason_name = serializers.CharField(source="reason.name", read_only=True)

    class Meta:
        model = Rejection
        fields = [
            "id", "reference_no", "production_order", "production_id", "process",
            "quantity", "reason", "reason_name", "reason_note", "operator",
            "rejection_date", "status",
        ]
        read_only_fields = ["reference_no"]


# ==========================================================================
# Inventory / documents / maintenance
# ==========================================================================
class FinishedGoodsSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    available_quantity = serializers.IntegerField(read_only=True)
    batch_label = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)

    class Meta:
        model = FinishedGoods
        fields = [
            "id", "production_order", "production_id", "product", "product_name",
            "batch", "batch_label", "location", "finished_quantity",
            "allocated_quantity", "dispatched_quantity", "available_quantity", "status",
        ]


class BatchLotSerializer(serializers.ModelSerializer):
    class Meta:
        model = BatchLot
        fields = [
            "id", "lot_number", "material", "product", "production_order",
            "supplier", "quantity", "receipt_date", "expiry_date",
        ]


class StockMovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockMovement
        fields = [
            "id", "material", "product", "movement_type", "quantity", "batch",
            "production_order", "movement_date", "reference", "note",
        ]


class DocumentSerializer(serializers.ModelSerializer):
    approved_by_name = serializers.CharField(source="approved_by.full_name", read_only=True)
    file_url = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = [
            "id", "uid", "document_id", "title", "document_type", "revision",
            "effective_date", "approval_status", "approved_by", "approved_by_name",
            "approved_at", "product", "component", "process", "operation",
            "production_order", "file_url", "file_name", "mime_type", "file_size",
            "description", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["approval_status", "approved_by", "approved_at", "uid"]

    def get_file_url(self, obj):
        return obj.file.url if obj.file else None


class MaintenanceRequestSerializer(serializers.ModelSerializer):
    machine_name = serializers.CharField(source="machine.name", read_only=True)
    downtime_label = serializers.CharField(read_only=True)

    class Meta:
        model = MaintenanceRequest
        fields = [
            "id", "request_no", "machine", "machine_name", "request_type", "priority",
            "issue", "description", "requested_by", "assigned_technician",
            "start_time", "end_time", "downtime_minutes", "downtime_label",
            "resolution", "status",
        ]
        read_only_fields = ["request_no"]


# ==========================================================================
# PDI / Dispatch
# ==========================================================================
class PDIApprovalSerializer(serializers.ModelSerializer):
    step_label = serializers.CharField(source="get_step_display", read_only=True)
    actor_label = serializers.CharField(read_only=True)

    class Meta:
        model = PDIApproval
        fields = ["id", "step", "step_label", "sequence", "is_complete",
                  "actor", "actor_label", "decided_at", "comments"]


class PDIInspectionSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = PDIInspection
        fields = ["id", "pdi_order", "inspection_date", "inspector", "result",
                  "remarks", "items"]

    def get_items(self, obj):
        return [
            {
                "sequence": i.sequence, "parameter": i.parameter,
                "specification": i.specification, "actual_value": i.actual_value,
                "result": i.result,
            }
            for i in obj.items.all()
        ]


class PDIOrderSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    approvals = PDIApprovalSerializer(many=True, read_only=True)
    inspection = PDIInspectionSerializer(read_only=True)

    class Meta:
        model = PDIOrder
        fields = [
            "id", "uid", "pdi_id", "production_order", "production_id", "product",
            "product_name", "customer", "customer_name", "quantity", "batch",
            "inspection_status", "status", "created_on", "remarks",
            "approvals", "inspection",
        ]
        read_only_fields = ["pdi_id", "status", "uid"]


class PackingPackageSerializer(serializers.ModelSerializer):
    class Meta:
        model = PackingPackage
        fields = ["id", "sequence", "package_no", "quantity", "label_code",
                  "qr_payload", "status"]


class PackingOrderSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(read_only=True)
    packages = PackingPackageSerializer(many=True, read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PackingOrder
        fields = [
            "id", "uid", "packing_id", "production_order", "production_id", "product",
            "product_name", "customer", "package_quantity", "package_type",
            "units_per_package", "status", "packed_on", "packages",
        ]
        read_only_fields = ["packing_id", "uid"]


class DispatchItemSerializer(serializers.ModelSerializer):
    production_id = serializers.CharField(
        source="production_order.production_id", read_only=True
    )
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = DispatchItem
        fields = ["id", "production_order", "production_id", "product", "product_name",
                  "packing_order", "quantity", "package_count", "status"]


class ShipmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shipment
        fields = ["id", "status", "loaded_at", "dispatched_at", "delivered_at",
                  "lr_number", "remarks"]


class DispatchOrderSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    items = DispatchItemSerializer(many=True, read_only=True)
    shipment = ShipmentSerializer(read_only=True)
    total_quantity = serializers.IntegerField(read_only=True)

    class Meta:
        model = DispatchOrder
        fields = [
            "id", "uid", "dispatch_id", "customer", "customer_name", "vehicle_number",
            "transporter", "driver_name", "driver_contact", "route", "planned_date",
            "actual_date", "status", "remarks", "total_quantity", "items", "shipment",
        ]
        read_only_fields = ["dispatch_id", "uid"]


# ==========================================================================
# Audit
# ==========================================================================
class AuditLogSerializer(serializers.ModelSerializer):
    user_display = serializers.CharField(read_only=True)
    action_label = serializers.CharField(source="get_action_display", read_only=True)

    class Meta:
        model = AuditLog
        fields = [
            "id", "timestamp", "user", "user_display", "role", "ip_address", "action",
            "action_label", "module", "object_type", "object_id", "object_label",
            "production_id", "old_value", "new_value", "reason",
        ]
        read_only_fields = fields
