"""
Master data - the single source of truth for everything the shop floor sees.

Nothing in the operator or Sub Admin screens is hardcoded: process details,
checksheet tolerances, defect catalogues, machines, BOM and routing are all
read from these tables.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.core.constants import (
    UOM,
    ApprovalStatus,
    DefectStatus,
    MachineStatus,
    MaterialType,
    ProcessCode,
    Severity,
    StockStatus,
)
from apps.core.models import ActivatableModel, AuthoredModel, UUIDModel


# ==========================================================================
# Business partners
# ==========================================================================
class Customer(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    contact_person = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=25, blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Supplier(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    contact_person = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=25, blank=True)
    address = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


# ==========================================================================
# Process / Machine / Operation
# ==========================================================================
class Process(ActivatableModel, AuthoredModel):
    """
    A manufacturing process (Bending, Pressing, Welding, Painting, PDI).

    The Sub Admin workspace is *driven* by this record: its name, greeting,
    tagline and accent colour come from here, which is how each workspace keeps
    its own process-specific terminology.
    """

    code = models.CharField(max_length=20, unique=True, choices=ProcessCode.choices)
    name = models.CharField(max_length=60)
    sequence = models.PositiveIntegerField(default=1)
    department = models.ForeignKey(
        "organizations.Department", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="processes",
    )
    supervisor_title = models.CharField(max_length=60, default="Supervisor")
    workspace_label = models.CharField(max_length=60, blank=True)
    greeting_subtitle = models.CharField(max_length=160, blank=True)
    footer_tagline = models.CharField(max_length=160, blank=True)
    accent_color = models.CharField(max_length=9, default="#0E9F6E")
    requires_stages = models.BooleanField(
        default=False, help_text="Multi-stage execution (Welding) with enforced sequence."
    )
    tracks_consumables = models.BooleanField(
        default=False, help_text="Records paint / chemical consumption (Painting)."
    )
    default_operation = models.ForeignKey(
        "Operation", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="default_for_processes",
        help_text="Operation a sub-part is booked against when the process is "
                  "not subdivided into operations (Bending, Welding, PDI, Dispatch).",
    )
    builds_major_part = models.BooleanField(
        default=False,
        help_text="Works on the finished major product rather than sub-parts "
                  "(Painting, PDI, Dispatch).",
    )

    class Meta:
        ordering = ["sequence"]
        verbose_name_plural = "Processes"

    def __str__(self) -> str:
        return self.name

    @property
    def slug(self) -> str:
        return self.code.lower()

    @property
    def workspace_title(self) -> str:
        return self.workspace_label or f"Sub Admin - {self.name}"

    @property
    def supervisor_label(self) -> str:
        return f"{self.name} {self.supervisor_title}"

    @property
    def stage_list(self):
        """The process-wide stages (Welding's seven), in order."""
        return self.stages.filter(operation__isnull=True, is_active=True).order_by("sequence")

    @property
    def operation_list(self):
        """
        The operations this process is subdivided into in the builder.

        Only catalogue steps count: a process may carry any number of other
        routable operations without turning into a menu.
        """
        return self.operations.filter(
            is_active=True, is_process_step=True
        ).order_by("sequence", "code")


class Machine(ActivatableModel, AuthoredModel, UUIDModel):
    machine_id = models.CharField(max_length=30, unique=True, db_index=True)
    name = models.CharField(max_length=120)
    machine_type = models.CharField(max_length=60, blank=True)
    process = models.ForeignKey(Process, on_delete=models.PROTECT, related_name="machines")
    plant = models.ForeignKey(
        "organizations.Plant", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="machines",
    )
    location = models.CharField(max_length=120, blank=True)
    capacity = models.CharField(max_length=60, blank=True)
    status = models.CharField(
        max_length=20, choices=MachineStatus.choices, default=MachineStatus.IDLE, db_index=True
    )
    manufacturer = models.CharField(max_length=120, blank=True)
    model_number = models.CharField(max_length=80, blank=True)
    serial_number = models.CharField(max_length=80, blank=True)
    last_maintenance = models.DateField(null=True, blank=True)
    next_maintenance = models.DateField(null=True, blank=True)
    maintenance_interval_days = models.PositiveIntegerField(default=90)
    utilisation_target = models.PositiveIntegerField(default=85)

    class Meta:
        ordering = ["machine_id"]

    def __str__(self) -> str:
        return f"{self.machine_id} - {self.name}"

    @property
    def is_available(self) -> bool:
        return self.status in {MachineStatus.RUNNING, MachineStatus.IDLE}

    @property
    def maintenance_overdue(self) -> bool:
        return bool(self.next_maintenance and self.next_maintenance < timezone.localdate())


class Operation(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    process = models.ForeignKey(Process, on_delete=models.CASCADE, related_name="operations")
    standard_time_min = models.DecimalField(
        max_digits=8, decimal_places=1, default=Decimal("0.0"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    description = models.TextField(blank=True)
    sequence = models.PositiveIntegerField(default=1)
    is_process_step = models.BooleanField(
        default=False,
        help_text="Shown as a tile in the process builder (Pressing's four "
                  "operations, Painting's two coating lines).  Other operations "
                  "are still routable, they just do not subdivide the process.",
    )

    class Meta:
        ordering = ["process__sequence", "sequence", "code"]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class OperationStage(ActivatableModel, AuthoredModel):
    """
    A stage of multi-stage work.

    A stage hangs off *either* a single operation (that operation's own
    sub-steps) *or* off a whole process, which is how Welding is run: the
    process owns seven stages and every welded sub-part is booked against the
    stage it belongs to.  A stage cannot be completed out of sequence unless an
    authorised user records an override.
    """

    operation = models.ForeignKey(
        Operation, null=True, blank=True, on_delete=models.CASCADE, related_name="stages"
    )
    process = models.ForeignKey(
        Process, null=True, blank=True, on_delete=models.CASCADE, related_name="stages",
        help_text="Set instead of an operation for process-wide stages (Welding).",
    )
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    instructions = models.TextField(blank=True)
    image = models.ImageField(upload_to="stages/", blank=True, null=True)
    drawing = models.ForeignKey(
        "documents.Document", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="operation_stages",
    )
    wps_reference = models.CharField("WPS reference", max_length=60, blank=True)
    expected_result = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["process", "operation", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["operation", "sequence"], name="uniq_stage_sequence",
                condition=models.Q(operation__isnull=False),
            ),
            models.UniqueConstraint(
                fields=["process", "sequence"], name="uniq_process_stage_sequence",
                condition=models.Q(operation__isnull=True),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.owner_code} / {self.sequence}. {self.name}"

    @property
    def owner_code(self) -> str:
        if self.operation_id:
            return self.operation.code
        return self.process.code if self.process_id else "-"

    @property
    def owning_process(self):
        """The process this stage belongs to, however it is attached."""
        return self.process or (self.operation.process if self.operation_id else None)


# ==========================================================================
# Products & components
# ==========================================================================
class Product(ActivatableModel, AuthoredModel, UUIDModel):
    product_code = models.CharField(max_length=30, unique=True, db_index=True)
    part_number = models.CharField(max_length=40, blank=True, db_index=True)
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=80, blank=True)
    customer = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="products"
    )
    drawing_number = models.CharField(max_length=40, blank=True)
    revision_number = models.CharField(max_length=10, blank=True)
    revision_date = models.DateField(null=True, blank=True)
    uom = models.CharField(max_length=10, choices=UOM.choices, default=UOM.NOS)
    image = models.ImageField(upload_to="products/", blank=True, null=True)
    description = models.TextField(blank=True)
    standard_target_qty = models.PositiveIntegerField(default=0)
    painting_operations = models.ManyToManyField(
        Operation, blank=True, related_name="painted_products",
        limit_choices_to={"process__code": ProcessCode.PAINTING, "is_process_step": True},
        help_text="Coating lines chosen when the product is registered "
                  "(Powder Coating / CED).  Drives which Painting tile it appears under.",
    )
    pdi_image = models.ImageField(
        upload_to="pdi/", blank=True, null=True,
        help_text="Reference photo of the finished major part, shown to the PDI inspector.",
    )

    class Meta:
        ordering = ["product_code"]

    def __str__(self) -> str:
        return f"{self.product_code} - {self.name}"

    @property
    def revision_label(self) -> str:
        if self.revision_number and self.revision_date:
            return f"{self.revision_number} & {self.revision_date:%d.%m.%Y}"
        return self.revision_number or "-"

    @property
    def active_bom(self):
        return self.boms.filter(is_active=True).order_by("-effective_date").first()

    @property
    def active_routing(self):
        return self.routings.filter(is_active=True).order_by("-effective_date").first()

    @property
    def painting_label(self) -> str:
        names = [op.name for op in self.painting_operations.all()]
        return " + ".join(names) if names else "Not painted"

    @property
    def inspection_image(self):
        """The PDI photo, falling back to the product image."""
        return self.pdi_image or self.image


class ProductRevision(AuthoredModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="revisions")
    revision = models.CharField(max_length=10)
    revision_date = models.DateField(default=timezone.localdate)
    change_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-revision_date"]
        constraints = [
            models.UniqueConstraint(fields=["product", "revision"], name="uniq_product_revision")
        ]

    def __str__(self) -> str:
        return f"{self.product.product_code} Rev {self.revision}"


class ProductComponent(ActivatableModel, AuthoredModel, UUIDModel):
    """
    A sub-part of an assembly, e.g. ``IA343865 - PIPE`` under
    ``CABIN TILT HANDLE ASSY``.  Components can be routed through different
    processes from one another.
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="components")
    part_number = models.CharField(max_length=40, db_index=True)
    name = models.CharField(max_length=150)
    quantity_per_assembly = models.PositiveIntegerField(default=1)
    sequence = models.PositiveIntegerField(default=1)
    image = models.ImageField(upload_to="components/", blank=True, null=True)
    dimensions = models.CharField(max_length=200, blank=True)
    material = models.CharField(max_length=120, blank=True)
    primary_process = models.ForeignKey(
        Process, null=True, blank=True, on_delete=models.SET_NULL, related_name="components"
    )
    primary_operation = models.ForeignKey(
        Operation, null=True, blank=True, on_delete=models.SET_NULL, related_name="components"
    )

    class Meta:
        ordering = ["product", "sequence", "part_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "part_number"], name="uniq_component_per_product"
            )
        ]

    def __str__(self) -> str:
        return f"{self.part_number} - {self.name}"


class ComponentOperation(ActivatableModel, AuthoredModel):
    """
    The operator's "Process Details" screen for one component + operation.

    ``spec_values`` holds the ordered process-specific rows (Material, Tube
    Size, Thickness, Length, Bend Angle, Bend Radius, Surface Finish ...) so
    each process can expose its own vocabulary without schema changes.
    """

    component = models.ForeignKey(
        ProductComponent, on_delete=models.CASCADE, related_name="component_operations"
    )
    process = models.ForeignKey(Process, on_delete=models.PROTECT, related_name="component_operations")
    operation = models.ForeignKey(
        Operation, on_delete=models.PROTECT, related_name="component_operations"
    )
    stage = models.ForeignKey(
        OperationStage, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="component_operations",
        help_text="Welding stage this sub-part is worked at; blank for single-stage processes.",
    )
    sequence = models.PositiveIntegerField(default=1)
    machine = models.ForeignKey(
        Machine, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="component_operations",
    )
    fixture_die = models.CharField("Fixture / Die", max_length=60, blank=True)
    spec_values = models.JSONField(
        default=list, blank=True,
        help_text='Ordered [{"label": "Tube Size", "value": "Ø41 mm"}, ...]',
    )
    expected_result = models.CharField(max_length=200, blank=True)
    drawing = models.ForeignKey(
        "documents.Document", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="component_operations",
    )
    part_image = models.ImageField(upload_to="operations/", blank=True, null=True)

    class Meta:
        ordering = ["component", "sequence"]
        constraints = [
            # A sub-part is booked once per operation, or once per welding
            # stage when the process runs stage-wise.
            models.UniqueConstraint(
                fields=["component", "operation"], name="uniq_component_operation",
                condition=models.Q(stage__isnull=True),
            ),
            models.UniqueConstraint(
                fields=["component", "operation", "stage"], name="uniq_component_operation_stage",
                condition=models.Q(stage__isnull=False),
            ),
        ]

    def __str__(self) -> str:
        if self.stage_id:
            return f"{self.component.part_number} / {self.operation.name} / {self.stage.name}"
        return f"{self.component.part_number} / {self.operation.name}"


class StageAssembly(AuthoredModel):
    """
    What the parts welded together at one stage look like once joined.

    The seven welding stages are shared by every product, but the assembly that
    comes out of a stage is product-specific - so the reference photo the
    welder works to lives here, against the pair.
    """

    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="stage_assemblies"
    )
    stage = models.ForeignKey(
        OperationStage, on_delete=models.CASCADE, related_name="assemblies"
    )
    image = models.ImageField(
        upload_to="stages/assembly/", blank=True, null=True,
        help_text="How the welded parts should look after this stage.",
    )
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["product", "stage__sequence"]
        verbose_name_plural = "Stage assemblies"
        constraints = [
            models.UniqueConstraint(
                fields=["product", "stage"], name="uniq_stage_assembly"
            )
        ]

    def __str__(self) -> str:
        return f"{self.product.product_code} / {self.stage.name}"


class ProcessInstruction(models.Model):
    """The numbered "Process Instructions" list shown to operators."""

    component_operation = models.ForeignKey(
        ComponentOperation, on_delete=models.CASCADE, related_name="instructions"
    )
    sequence = models.PositiveIntegerField()
    text = models.CharField(max_length=300)

    class Meta:
        ordering = ["sequence"]

    def __str__(self) -> str:
        return f"{self.sequence}. {self.text[:50]}"


# ==========================================================================
# Materials & chemicals
# ==========================================================================
class RawMaterialQuerySet(models.QuerySet):
    def chemicals(self):
        return self.filter(
            material_type__in=[
                MaterialType.PAINT, MaterialType.CHEMICAL, MaterialType.THINNER,
                MaterialType.HARDENER, MaterialType.DEGREASER, MaterialType.PRIMER,
                MaterialType.TOP_COAT,
            ]
        )

    def raw(self):
        return self.exclude(
            material_type__in=[
                MaterialType.PAINT, MaterialType.CHEMICAL, MaterialType.THINNER,
                MaterialType.HARDENER, MaterialType.DEGREASER, MaterialType.PRIMER,
                MaterialType.TOP_COAT,
            ]
        )


class RawMaterial(ActivatableModel, AuthoredModel):
    """
    Raw materials *and* paint / chemicals.  The Painting workspace surfaces the
    chemical subset under its own "Paint / Chemicals" tab.
    """

    material_code = models.CharField(max_length=30, unique=True, db_index=True)
    name = models.CharField(max_length=150)
    material_type = models.CharField(
        max_length=20, choices=MaterialType.choices, default=MaterialType.RAW, db_index=True
    )
    uom = models.CharField(max_length=10, choices=UOM.choices, default=UOM.KG)
    current_stock = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    minimum_stock = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="materials"
    )
    specification = models.CharField(max_length=200, blank=True)
    shelf_life_days = models.PositiveIntegerField(null=True, blank=True)

    objects = RawMaterialQuerySet.as_manager()

    class Meta:
        ordering = ["material_code"]

    def __str__(self) -> str:
        return f"{self.material_code} - {self.name}"

    @property
    def stock_status(self) -> str:
        if self.current_stock <= 0:
            return StockStatus.OUT_OF_STOCK
        if self.current_stock <= self.minimum_stock:
            return StockStatus.LOW_STOCK
        return StockStatus.IN_STOCK

    @property
    def stock_status_label(self) -> str:
        return StockStatus(self.stock_status).label

    @property
    def is_chemical(self) -> bool:
        return self.material_type in {
            MaterialType.PAINT, MaterialType.CHEMICAL, MaterialType.THINNER,
            MaterialType.HARDENER, MaterialType.DEGREASER, MaterialType.PRIMER,
            MaterialType.TOP_COAT,
        }


# ==========================================================================
# BOM & Routing
# ==========================================================================
class BOM(ActivatableModel, AuthoredModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="boms")
    revision = models.CharField(max_length=10, default="01")
    effective_date = models.DateField(default=timezone.localdate)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-effective_date"]
        verbose_name = "BOM"
        verbose_name_plural = "BOMs"
        constraints = [
            models.UniqueConstraint(fields=["product", "revision"], name="uniq_bom_revision")
        ]

    def __str__(self) -> str:
        return f"BOM {self.product.product_code} Rev {self.revision}"


class BOMItem(models.Model):
    bom = models.ForeignKey(BOM, on_delete=models.CASCADE, related_name="items")
    material = models.ForeignKey(RawMaterial, on_delete=models.PROTECT, related_name="bom_items")
    quantity_per_unit = models.DecimalField(max_digits=12, decimal_places=3, default=Decimal("0"))
    scrap_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    alternative_material = models.ForeignKey(
        RawMaterial, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="alternative_for",
    )
    sequence = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["sequence", "id"]
        verbose_name = "BOM item"

    def __str__(self) -> str:
        return f"{self.material.material_code} x {self.quantity_per_unit}"

    @property
    def uom(self) -> str:
        return self.material.uom

    @property
    def effective_quantity(self) -> Decimal:
        return self.quantity_per_unit * (1 + self.scrap_percent / Decimal("100"))


class Routing(ActivatableModel, AuthoredModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="routings")
    revision = models.CharField(max_length=10, default="01")
    effective_date = models.DateField(default=timezone.localdate)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-effective_date"]
        constraints = [
            models.UniqueConstraint(fields=["product", "revision"], name="uniq_routing_revision")
        ]

    def __str__(self) -> str:
        return f"Routing {self.product.product_code} Rev {self.revision}"


class RoutingStep(models.Model):
    routing = models.ForeignKey(Routing, on_delete=models.CASCADE, related_name="steps")
    step_no = models.PositiveIntegerField()
    process = models.ForeignKey(Process, on_delete=models.PROTECT, related_name="routing_steps")
    operation = models.ForeignKey(
        Operation, null=True, blank=True, on_delete=models.SET_NULL, related_name="routing_steps"
    )
    machine = models.ForeignKey(
        Machine, null=True, blank=True, on_delete=models.SET_NULL, related_name="routing_steps"
    )
    standard_time_min = models.DecimalField(max_digits=8, decimal_places=1, default=Decimal("0"))
    is_required = models.BooleanField(default=True)
    skip_allowed = models.BooleanField(default=False)
    quality_gate = models.BooleanField(
        default=True, help_text="Production cannot advance past this step until inspection passes."
    )

    class Meta:
        ordering = ["routing", "step_no"]
        constraints = [
            models.UniqueConstraint(fields=["routing", "step_no"], name="uniq_routing_step")
        ]

    def __str__(self) -> str:
        return f"{self.step_no}. {self.process.name}"


# ==========================================================================
# Quality master data
# ==========================================================================
class QualityParameter(ActivatableModel, AuthoredModel):
    """
    Tolerance master used by both in-process inspections and operator
    checksheets.  PASS/FAIL is derived from these limits server-side.
    """

    name = models.CharField(max_length=120)
    process = models.ForeignKey(
        Process, null=True, blank=True, on_delete=models.CASCADE, related_name="quality_parameters"
    )
    product = models.ForeignKey(
        Product, null=True, blank=True, on_delete=models.CASCADE, related_name="quality_parameters"
    )
    component = models.ForeignKey(
        ProductComponent, null=True, blank=True, on_delete=models.CASCADE,
        related_name="quality_parameters",
    )
    operation = models.ForeignKey(
        Operation, null=True, blank=True, on_delete=models.CASCADE,
        related_name="quality_parameters",
    )
    stage = models.ForeignKey(
        OperationStage, null=True, blank=True, on_delete=models.CASCADE,
        related_name="quality_parameters",
        help_text="Narrows the row to one welding stage; blank applies to every stage.",
    )
    specification = models.CharField(max_length=120, blank=True)
    lower_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    upper_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    uom = models.CharField(max_length=20, blank=True)
    sequence = models.PositiveIntegerField(default=1)
    is_critical = models.BooleanField(default=False)
    is_checksheet = models.BooleanField(
        default=False, help_text="Shown on the operator checksheet (drawing-derived)."
    )

    class Meta:
        ordering = ["sequence", "id"]

    def __str__(self) -> str:
        return self.name

    @property
    def limits_label(self) -> str:
        if self.lower_limit is not None and self.upper_limit is not None:
            return f"{self.lower_limit} - {self.upper_limit}"
        if self.upper_limit is not None:
            return f"≤ {self.upper_limit}"
        if self.lower_limit is not None:
            return f"≥ {self.lower_limit}"
        return "-"


class DefectType(ActivatableModel, AuthoredModel):
    """Process-specific defect catalogue (Porosity, Orange Peel, Die Mark ...)."""

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    process = models.ForeignKey(Process, on_delete=models.CASCADE, related_name="defect_types")
    category = models.CharField(max_length=60, blank=True)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.MAJOR)
    default_status = models.CharField(
        max_length=20, choices=DefectStatus.choices, default=DefectStatus.OPEN
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["process__sequence", "code"]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class NCRType(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "NCR type"

    def __str__(self) -> str:
        return self.name


class Standard(ActivatableModel, AuthoredModel):
    """Quality / industry standards referenced by documents and inspections."""

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=150)
    issuing_body = models.CharField(max_length=120, blank=True)
    revision = models.CharField(max_length=20, blank=True)
    effective_date = models.DateField(null=True, blank=True)
    approval_status = models.CharField(
        max_length=20, choices=ApprovalStatus.choices, default=ApprovalStatus.APPROVED
    )

    class Meta:
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"
