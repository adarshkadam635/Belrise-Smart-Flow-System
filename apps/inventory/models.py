"""Inventory: raw materials, WIP, finished goods, batches and movements."""
from __future__ import annotations

from decimal import Decimal

from django.db import models
from django.utils import timezone

from apps.core.constants import InventoryCategory, MovementType, StockStatus
from apps.core.models import AuthoredModel, TimeStampedModel


class StorageLocation(TimeStampedModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    category = models.CharField(
        max_length=20, choices=InventoryCategory.choices,
        default=InventoryCategory.FINISHED_GOODS,
    )
    plant = models.ForeignKey(
        "organizations.Plant", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="locations",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self) -> str:
        return self.code


class BatchLot(AuthoredModel):
    lot_number = models.CharField(max_length=40, unique=True, db_index=True)
    material = models.ForeignKey(
        "master_data.RawMaterial", null=True, blank=True,
        on_delete=models.CASCADE, related_name="lots",
    )
    product = models.ForeignKey(
        "master_data.Product", null=True, blank=True,
        on_delete=models.CASCADE, related_name="lots",
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="lots",
    )
    supplier = models.ForeignKey(
        "master_data.Supplier", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="lots",
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    receipt_date = models.DateField(default=timezone.localdate)
    expiry_date = models.DateField(null=True, blank=True)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-receipt_date"]
        verbose_name = "Batch / Lot"
        verbose_name_plural = "Batches / Lots"

    def __str__(self) -> str:
        return self.lot_number

    @property
    def is_expired(self) -> bool:
        return bool(self.expiry_date and self.expiry_date < timezone.localdate())

    @property
    def target_label(self) -> str:
        if self.material_id:
            return self.material.name
        if self.product_id:
            return self.product.name
        return "-"


class InventoryStock(TimeStampedModel):
    """Location-wise stock of a raw material."""

    material = models.ForeignKey(
        "master_data.RawMaterial", on_delete=models.CASCADE, related_name="stocks"
    )
    location = models.ForeignKey(
        StorageLocation, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="stocks",
    )
    batch = models.ForeignKey(
        BatchLot, null=True, blank=True, on_delete=models.SET_NULL, related_name="stocks"
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))

    class Meta:
        ordering = ["material__material_code"]
        verbose_name_plural = "Inventory stock"

    def __str__(self) -> str:
        return f"{self.material.material_code} @ {self.location or '-'}: {self.quantity}"


class StockMovement(AuthoredModel):
    material = models.ForeignKey(
        "master_data.RawMaterial", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="movements",
    )
    product = models.ForeignKey(
        "master_data.Product", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="movements",
    )
    movement_type = models.CharField(max_length=20, choices=MovementType.choices, db_index=True)
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    batch = models.ForeignKey(
        BatchLot, null=True, blank=True, on_delete=models.SET_NULL, related_name="movements"
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="stock_movements",
    )
    from_location = models.ForeignKey(
        StorageLocation, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="outbound_movements",
    )
    to_location = models.ForeignKey(
        StorageLocation, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inbound_movements",
    )
    movement_date = models.DateField(default=timezone.localdate, db_index=True)
    reference = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ["-movement_date", "-created_at"]

    def __str__(self) -> str:
        return f"{self.get_movement_type_display()} {self.quantity} {self.target_label}"

    @property
    def target_label(self) -> str:
        """Material or product name - whichever this movement refers to."""
        if self.material_id:
            return self.material.name
        if self.product_id:
            return self.product.name
        return "-"


class FinishedGoods(AuthoredModel):
    """Finished goods held against a Production ID, ready for PDI and dispatch."""

    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.CASCADE, related_name="finished_goods"
    )
    product = models.ForeignKey(
        "master_data.Product", on_delete=models.PROTECT, related_name="finished_goods"
    )
    batch = models.ForeignKey(
        BatchLot, null=True, blank=True, on_delete=models.SET_NULL, related_name="finished_goods"
    )
    location = models.ForeignKey(
        StorageLocation, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="finished_goods",
    )
    finished_quantity = models.PositiveIntegerField(default=0)
    allocated_quantity = models.PositiveIntegerField(default=0)
    dispatched_quantity = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Finished goods"
        verbose_name_plural = "Finished goods"
        constraints = [
            models.UniqueConstraint(
                fields=["production_order", "batch"], name="uniq_fg_order_batch"
            )
        ]

    def __str__(self) -> str:
        return f"{self.production_order.production_id} - {self.finished_quantity}"

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def available_quantity(self) -> int:
        return max(self.finished_quantity - self.allocated_quantity - self.dispatched_quantity, 0)

    @property
    def status(self) -> str:
        if self.available_quantity <= 0:
            return StockStatus.OUT_OF_STOCK
        return StockStatus.IN_STOCK

    @property
    def status_label(self) -> str:
        return StockStatus(self.status).label

    @property
    def batch_label(self) -> str:
        return self.batch.lot_number if self.batch else "-"
