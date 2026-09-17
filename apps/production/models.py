"""
Production - the Production ID traceability backbone.

Every transaction in BUDVE SmartFlow hangs off a ``ProductionOrder`` and its
``production_id`` (e.g. ``PROD-2026-00125``), which is preserved unchanged from
order creation through Bending, Pressing, Welding, Painting, PDI, Packing and
Dispatch.
"""
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum
from django.utils import timezone

from apps.core.constants import (
    Priority,
    ProcessStatus,
    ProductionOrderStatus,
)
from apps.core.models import AuthoredModel, TimeStampedModel, UUIDModel


class ProductionOrderQuerySet(models.QuerySet):
    def open(self):
        return self.exclude(
            status__in=[ProductionOrderStatus.CLOSED, ProductionOrderStatus.DISPATCHED]
        )

    def active(self):
        return self.filter(
            status__in=[
                ProductionOrderStatus.QUEUED, ProductionOrderStatus.IN_PROGRESS,
                ProductionOrderStatus.PAUSED, ProductionOrderStatus.QC_HOLD,
                ProductionOrderStatus.REWORK,
            ]
        )

    def for_process(self, process_code: str | None):
        if not process_code:
            return self
        return self.filter(processes__process__code=process_code).distinct()


class ProductionOrder(AuthoredModel, UUIDModel):
    """The Production ID record."""

    production_id = models.CharField(max_length=40, unique=True, db_index=True)
    product = models.ForeignKey(
        "master_data.Product", on_delete=models.PROTECT, related_name="production_orders"
    )
    customer = models.ForeignKey(
        "master_data.Customer", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_orders",
    )
    plant = models.ForeignKey(
        "organizations.Plant", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_orders",
    )
    routing = models.ForeignKey(
        "master_data.Routing", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_orders",
    )
    target_quantity = models.PositiveIntegerField(default=0)
    completed_quantity = models.PositiveIntegerField(default=0)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(
        max_length=20, choices=ProductionOrderStatus.choices,
        default=ProductionOrderStatus.CREATED, db_index=True,
    )
    current_process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="current_orders",
    )
    batch_lot = models.CharField(max_length=40, blank=True)
    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    completed_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    objects = ProductionOrderQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Production order"
        indexes = [models.Index(fields=["status", "-created_at"])]

    def __str__(self) -> str:
        return self.production_id

    # -- derived quantities ------------------------------------------------
    @property
    def pending_quantity(self) -> int:
        return max(self.target_quantity - self.completed_quantity, 0)

    @property
    def completion_percent(self) -> float:
        if not self.target_quantity:
            return 0.0
        return round(self.completed_quantity / self.target_quantity * 100, 1)

    @property
    def is_overdue(self) -> bool:
        return bool(
            self.due_date
            and self.due_date < timezone.localdate()
            and self.status
            not in {ProductionOrderStatus.CLOSED, ProductionOrderStatus.DISPATCHED}
        )

    def process_for(self, process_code: str):
        return self.processes.filter(process__code=process_code).first()

    @property
    def ordered_processes(self):
        return self.processes.select_related("process", "machine", "operator").order_by("sequence")


class ProductionComponent(TimeStampedModel):
    """Per-component progress inside a Production ID."""

    production_order = models.ForeignKey(
        ProductionOrder, on_delete=models.CASCADE, related_name="components"
    )
    component = models.ForeignKey(
        "master_data.ProductComponent", on_delete=models.PROTECT,
        related_name="production_components",
    )
    required_quantity = models.PositiveIntegerField(default=0)
    completed_quantity = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["component__sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["production_order", "component"], name="uniq_order_component"
            )
        ]

    def __str__(self) -> str:
        return f"{self.production_order.production_id} / {self.component.part_number}"

    @property
    def pending_quantity(self) -> int:
        return max(self.required_quantity - self.completed_quantity, 0)


class ProductionProcess(TimeStampedModel):
    """
    One routing step of a Production ID as executed on the shop floor.

    This is what the Bending / Pressing / Welding / Painting queues read from.
    """

    production_order = models.ForeignKey(
        ProductionOrder, on_delete=models.CASCADE, related_name="processes"
    )
    process = models.ForeignKey(
        "master_data.Process", on_delete=models.PROTECT, related_name="production_processes"
    )
    routing_step = models.ForeignKey(
        "master_data.RoutingStep", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_processes",
    )
    sequence = models.PositiveIntegerField(default=1)
    queue_sequence = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=20, choices=ProcessStatus.choices,
        default=ProcessStatus.NOT_STARTED, db_index=True,
    )
    machine = models.ForeignKey(
        "master_data.Machine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_processes",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_processes",
    )
    input_quantity = models.PositiveIntegerField(default=0)
    good_quantity = models.PositiveIntegerField(default=0)
    rework_quantity = models.PositiveIntegerField(default=0)
    reject_quantity = models.PositiveIntegerField(default=0)
    pending_quantity = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["production_order", "sequence"]
        verbose_name = "Production process"
        verbose_name_plural = "Production processes"
        constraints = [
            models.UniqueConstraint(
                fields=["production_order", "process"], name="uniq_order_process"
            )
        ]
        indexes = [models.Index(fields=["process", "status"])]

    def __str__(self) -> str:
        return f"{self.production_order.production_id} / {self.process.name}"

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def output_quantity(self) -> int:
        return self.good_quantity

    @property
    def target_quantity(self) -> int:
        return self.production_order.target_quantity

    @property
    def balance_quantity(self) -> int:
        return max(self.target_quantity - self.good_quantity, 0)

    @property
    def pass_rate(self) -> float:
        total = self.good_quantity + self.rework_quantity + self.reject_quantity
        if not total:
            return 0.0
        return round(self.good_quantity / total * 100, 1)

    def recalculate(self, commit: bool = True):
        """Re-derive the aggregate quantities from the underlying counts."""
        agg = self.counts.aggregate(
            i=Sum("input_quantity"), g=Sum("good_quantity"),
            rw=Sum("rework_quantity"), rj=Sum("reject_quantity"),
            p=Sum("pending_quantity"),
        )
        self.input_quantity = agg["i"] or 0
        self.good_quantity = agg["g"] or 0
        self.rework_quantity = agg["rw"] or 0
        self.reject_quantity = agg["rj"] or 0
        self.pending_quantity = agg["p"] or 0
        if commit:
            self.save(update_fields=[
                "input_quantity", "good_quantity", "rework_quantity",
                "reject_quantity", "pending_quantity", "updated_at",
            ])
        return self


class ProductionStage(TimeStampedModel):
    """
    Multi-stage execution (Welding: Fixture & Tack -> Main Welding -> Cleaning
    & Visual Check -> Final Inspection).  Sequence is enforced in
    :func:`apps.production.services.complete_stage`.
    """

    production_process = models.ForeignKey(
        ProductionProcess, on_delete=models.CASCADE, related_name="stages"
    )
    stage = models.ForeignKey(
        "master_data.OperationStage", on_delete=models.PROTECT, related_name="production_stages"
    )
    sequence = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20, choices=ProcessStatus.choices, default=ProcessStatus.NOT_STARTED
    )
    machine = models.ForeignKey(
        "master_data.Machine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_stages",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_stages",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    override_reason = models.TextField(blank=True)
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="stage_overrides",
    )

    class Meta:
        ordering = ["production_process", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["production_process", "stage"], name="uniq_process_stage"
            )
        ]

    def __str__(self) -> str:
        return f"{self.production_process} / {self.sequence}. {self.stage.name}"


class ProductionCount(AuthoredModel, UUIDModel):
    """
    A production count submission.

    **Business rule (enforced in the database layer, not the browser):**

        ``input_quantity == good + rework + reject + pending``
    """

    production_order = models.ForeignKey(
        ProductionOrder, on_delete=models.CASCADE, related_name="counts"
    )
    production_process = models.ForeignKey(
        ProductionProcess, on_delete=models.CASCADE, related_name="counts"
    )
    component = models.ForeignKey(
        "master_data.ProductComponent", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="counts",
    )
    operation = models.ForeignKey(
        "master_data.Operation", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="counts",
    )
    stage = models.ForeignKey(
        ProductionStage, null=True, blank=True, on_delete=models.SET_NULL, related_name="counts"
    )
    machine = models.ForeignKey(
        "master_data.Machine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="counts",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_counts",
    )
    shift = models.ForeignKey(
        "organizations.Shift", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="counts",
    )

    count_date = models.DateField(default=timezone.localdate, db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)

    input_quantity = models.PositiveIntegerField(default=0)
    good_quantity = models.PositiveIntegerField(default=0)
    rework_quantity = models.PositiveIntegerField(default=0)
    reject_quantity = models.PositiveIntegerField(default=0)
    pending_quantity = models.PositiveIntegerField(default=0)

    # Painting-specific traceability
    paint_batch = models.CharField(max_length=40, blank=True)
    consumables = models.JSONField(
        default=dict, blank=True,
        help_text='e.g. {"Primer": 72, "Top Coat": 60, "Thinner": 18, "Hardener": 12}',
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-count_date", "-created_at"]
        verbose_name = "Production count"
        indexes = [
            models.Index(fields=["production_order", "-count_date"]),
            models.Index(fields=["count_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.production_order.production_id} {self.count_date} ({self.good_quantity} good)"

    # -- validation --------------------------------------------------------
    @property
    def reconciled_total(self) -> int:
        return (
            self.good_quantity + self.rework_quantity
            + self.reject_quantity + self.pending_quantity
        )

    @property
    def is_reconciled(self) -> bool:
        return self.input_quantity == self.reconciled_total

    def clean(self):
        super().clean()
        if not self.is_reconciled:
            raise ValidationError({
                "input_quantity": (
                    f"Input ({self.input_quantity}) must equal Good + Rework + Reject + "
                    f"Pending ({self.good_quantity} + {self.rework_quantity} + "
                    f"{self.reject_quantity} + {self.pending_quantity} = "
                    f"{self.reconciled_total})."
                )
            })

    def save(self, *args, **kwargs):
        self.full_clean(exclude=None, validate_unique=False)
        super().save(*args, **kwargs)

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def pass_rate(self) -> float:
        base = self.good_quantity + self.rework_quantity + self.reject_quantity
        if not base:
            return 0.0
        return round(self.good_quantity / base * 100, 1)


class ProductionHistory(TimeStampedModel):
    """State-transition log for a Production ID (genealogy timeline)."""

    production_order = models.ForeignKey(
        ProductionOrder, on_delete=models.CASCADE, related_name="history"
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="history_entries",
    )
    from_status = models.CharField(max_length=30, blank=True)
    to_status = models.CharField(max_length=30, blank=True)
    note = models.CharField(max_length=300, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_history",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Production history"
        verbose_name_plural = "Production history"

    def __str__(self) -> str:
        return f"{self.production_order.production_id}: {self.from_status} -> {self.to_status}"
