"""Pre-Dispatch Inspection, approval workflow and packing."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.constants import (
    InspectionStatus,
    PackageStatus,
    PackingStatus,
    PDIStatus,
    ResultChoice,
)
from apps.core.models import AuthoredModel, TimeStampedModel, UUIDModel
from apps.core.utils import evaluate_tolerance


class PDIOrder(AuthoredModel, UUIDModel):
    pdi_id = models.CharField(max_length=40, unique=True, db_index=True)
    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.CASCADE, related_name="pdi_orders"
    )
    product = models.ForeignKey(
        "master_data.Product", on_delete=models.PROTECT, related_name="pdi_orders"
    )
    customer = models.ForeignKey(
        "master_data.Customer", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pdi_orders",
    )
    quantity = models.PositiveIntegerField(default=0)
    batch = models.ForeignKey(
        "inventory.BatchLot", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pdi_orders",
    )
    inspection_status = models.CharField(
        max_length=20, choices=InspectionStatus.choices,
        default=InspectionStatus.PENDING,
    )
    status = models.CharField(
        max_length=20, choices=PDIStatus.choices, default=PDIStatus.PENDING, db_index=True
    )
    created_on = models.DateField(default=timezone.localdate)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_on", "-created_at"]
        verbose_name = "PDI order"

    def __str__(self) -> str:
        return self.pdi_id

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def is_approved(self) -> bool:
        return self.status in {PDIStatus.APPROVED, PDIStatus.COMPLETED}

    @property
    def batch_label(self) -> str:
        return self.batch.lot_number if self.batch else "-"


class PDIInspection(AuthoredModel):
    pdi_order = models.OneToOneField(
        PDIOrder, on_delete=models.CASCADE, related_name="inspection"
    )
    inspection_date = models.DateField(default=timezone.localdate)
    inspector = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pdi_inspections",
    )
    result = models.CharField(max_length=10, choices=ResultChoice.choices, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        verbose_name = "PDI inspection"

    def __str__(self) -> str:
        return f"Inspection {self.pdi_order.pdi_id}"

    def recompute_result(self, commit: bool = True) -> str:
        items = list(self.items.all())
        if not items:
            self.result = ""
        elif any(i.result == ResultChoice.FAIL for i in items):
            self.result = ResultChoice.FAIL
        else:
            self.result = ResultChoice.PASS
        if commit:
            self.save(update_fields=["result", "updated_at"])
        return self.result


class PDIInspectionItem(models.Model):
    """One line of the PDI checklist (Dimension, Surface Finish, Paint ...)."""

    inspection = models.ForeignKey(
        PDIInspection, on_delete=models.CASCADE, related_name="items"
    )
    sequence = models.PositiveIntegerField(default=1)
    parameter = models.CharField(max_length=120)
    specification = models.CharField(max_length=120, blank=True)
    lower_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    upper_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    actual_value = models.CharField(max_length=60, blank=True)
    result = models.CharField(max_length=10, choices=ResultChoice.choices, blank=True)

    class Meta:
        ordering = ["sequence", "id"]

    def __str__(self) -> str:
        return f"{self.parameter}: {self.actual_value}"

    def save(self, *args, **kwargs):
        self.result = evaluate_tolerance(self.actual_value, self.lower_limit, self.upper_limit)
        super().save(*args, **kwargs)


class PDIApproval(TimeStampedModel):
    """
    The PDI approval chain shown on the PDI Approval screen:
    Inspection Completed -> PDI Review -> PDI Approved -> Ready for Packing.
    """

    class Step(models.TextChoices):
        INSPECTION_COMPLETED = "INSPECTION_COMPLETED", "Inspection Completed"
        PDI_REVIEW = "PDI_REVIEW", "PDI Review"
        PDI_APPROVED = "PDI_APPROVED", "PDI Approved"
        READY_FOR_PACKING = "READY_FOR_PACKING", "Ready for Packing"

    pdi_order = models.ForeignKey(PDIOrder, on_delete=models.CASCADE, related_name="approvals")
    step = models.CharField(max_length=30, choices=Step.choices)
    sequence = models.PositiveIntegerField(default=1)
    is_complete = models.BooleanField(default=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pdi_approvals",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    comments = models.TextField(blank=True)

    class Meta:
        ordering = ["pdi_order", "sequence"]
        verbose_name = "PDI approval"
        constraints = [
            models.UniqueConstraint(fields=["pdi_order", "step"], name="uniq_pdi_step")
        ]

    def __str__(self) -> str:
        return f"{self.pdi_order.pdi_id} {self.get_step_display()}"

    @property
    def actor_label(self) -> str:
        return self.actor.full_name if self.actor else ""


class PackingOrder(AuthoredModel, UUIDModel):
    packing_id = models.CharField(max_length=40, unique=True, db_index=True)
    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.CASCADE, related_name="packing_orders"
    )
    pdi_order = models.ForeignKey(
        PDIOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name="packing_orders"
    )
    product = models.ForeignKey(
        "master_data.Product", on_delete=models.PROTECT, related_name="packing_orders"
    )
    customer = models.ForeignKey(
        "master_data.Customer", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="packing_orders",
    )
    package_quantity = models.PositiveIntegerField(default=0, help_text="Total units to pack.")
    package_type = models.CharField(max_length=60, default="Carton Box")
    units_per_package = models.PositiveIntegerField(default=50)
    status = models.CharField(
        max_length=20, choices=PackingStatus.choices,
        default=PackingStatus.PENDING, db_index=True,
    )
    packed_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.packing_id

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def packed_units(self) -> int:
        return sum(
            p.quantity for p in self.packages.all() if p.status == PackageStatus.PACKED
        )


class PackingPackage(TimeStampedModel):
    packing_order = models.ForeignKey(
        PackingOrder, on_delete=models.CASCADE, related_name="packages"
    )
    sequence = models.PositiveIntegerField(default=1)
    package_no = models.CharField(max_length=40)
    quantity = models.PositiveIntegerField(default=0)
    label_code = models.CharField(max_length=80, blank=True)
    qr_payload = models.CharField(max_length=200, blank=True)
    barcode_image = models.ImageField(upload_to="labels/barcode/", blank=True, null=True)
    qr_image = models.ImageField(upload_to="labels/qr/", blank=True, null=True)
    status = models.CharField(
        max_length=20, choices=PackageStatus.choices, default=PackageStatus.PENDING
    )

    class Meta:
        ordering = ["packing_order", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["packing_order", "package_no"], name="uniq_package_no"
            )
        ]

    def __str__(self) -> str:
        return self.package_no
