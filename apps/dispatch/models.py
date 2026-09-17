"""Dispatch planning, shipment tracking and dispatch history."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.constants import DispatchStatus
from apps.core.models import AuthoredModel, TimeStampedModel, UUIDModel


class Transporter(TimeStampedModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    contact_person = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=25, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class DispatchOrder(AuthoredModel, UUIDModel):
    dispatch_id = models.CharField(max_length=40, unique=True, db_index=True)
    customer = models.ForeignKey(
        "master_data.Customer", on_delete=models.PROTECT, related_name="dispatch_orders"
    )
    vehicle_number = models.CharField(max_length=30, blank=True)
    transporter = models.ForeignKey(
        Transporter, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="dispatch_orders",
    )
    driver_name = models.CharField(max_length=120, blank=True)
    driver_contact = models.CharField(max_length=25, blank=True)
    route = models.CharField(max_length=150, blank=True)
    planned_date = models.DateField(null=True, blank=True)
    actual_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=DispatchStatus.choices,
        default=DispatchStatus.PLANNED, db_index=True,
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-planned_date", "-created_at"]

    def __str__(self) -> str:
        return self.dispatch_id

    @property
    def total_quantity(self) -> int:
        return sum(item.quantity for item in self.items.all())

    @property
    def is_on_time(self) -> bool | None:
        if not self.actual_date or not self.planned_date:
            return None
        return self.actual_date <= self.planned_date

    @property
    def primary_production_id(self) -> str:
        item = self.items.select_related("production_order").first()
        return item.production_order.production_id if item else ""


class DispatchItem(TimeStampedModel):
    dispatch_order = models.ForeignKey(
        DispatchOrder, on_delete=models.CASCADE, related_name="items"
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.PROTECT, related_name="dispatch_items"
    )
    product = models.ForeignKey(
        "master_data.Product", on_delete=models.PROTECT, related_name="dispatch_items"
    )
    packing_order = models.ForeignKey(
        "pdi.PackingOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="dispatch_items",
    )
    quantity = models.PositiveIntegerField(default=0)
    package_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default="Ready")

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.production_order.production_id} x{self.quantity}"


class Shipment(AuthoredModel):
    dispatch_order = models.OneToOneField(
        DispatchOrder, on_delete=models.CASCADE, related_name="shipment"
    )
    status = models.CharField(
        max_length=20, choices=DispatchStatus.choices, default=DispatchStatus.PLANNED
    )
    loaded_at = models.DateTimeField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    lr_number = models.CharField("LR / Docket number", max_length=60, blank=True)
    remarks = models.TextField(blank=True)

    def __str__(self) -> str:
        return f"Shipment {self.dispatch_order.dispatch_id}"

    @property
    def timeline(self) -> list[dict]:
        """The Planned -> Loaded -> In Transit -> Delivered stepper."""

        def stamp(value, fmt="%d/%m/%Y %H:%M"):
            if value is None:
                return ""
            if hasattr(value, "hour"):
                return timezone.localtime(value).strftime(fmt)
            return value.strftime("%d/%m/%Y")

        return [
            {"label": "Planned", "done": True,
             "at": stamp(self.dispatch_order.planned_date)},
            {"label": "Loaded", "done": bool(self.loaded_at), "at": stamp(self.loaded_at)},
            {"label": "In Transit", "done": bool(self.dispatched_at),
             "at": stamp(self.dispatched_at)},
            {"label": "Delivered", "done": bool(self.delivered_at),
             "at": stamp(self.delivered_at)},
        ]


class DispatchHistory(TimeStampedModel):
    dispatch_order = models.ForeignKey(
        DispatchOrder, on_delete=models.CASCADE, related_name="history"
    )
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    note = models.CharField(max_length=250, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="dispatch_history",
    )
    recorded_on = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Dispatch history"
        verbose_name_plural = "Dispatch history"

    def __str__(self) -> str:
        return f"{self.dispatch_order.dispatch_id}: {self.to_status}"
