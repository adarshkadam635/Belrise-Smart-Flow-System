"""
Enterprise document control with revisions, approvals and access rules.

Operators are only ever served the *approved, effective* revision of a
document - enforced by :meth:`DocumentQuerySet.visible_to_operators`.
"""
from __future__ import annotations

import os

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.constants import ApprovalStatus, DocumentType
from apps.core.models import ActivatableModel, AuthoredModel, UUIDModel

from .validators import PREVIEWABLE, validate_upload


class DocumentQuerySet(models.QuerySet):
    def approved(self):
        return self.filter(approval_status=ApprovalStatus.APPROVED, is_active=True)

    def effective(self):
        today = timezone.localdate()
        return self.approved().filter(
            models.Q(effective_date__isnull=True) | models.Q(effective_date__lte=today)
        )

    def visible_to_operators(self):
        return self.effective()

    def for_context(self, *, product=None, component=None, operation=None, process=None,
                    doc_types=None):
        """
        Context-sensitive selection: narrow by component/operation when given,
        always falling back to the product-level and process-level documents.
        """
        qs = self
        if doc_types:
            qs = qs.filter(document_type__in=doc_types)
        clauses = models.Q()
        if component is not None:
            clauses |= models.Q(component=component)
        if product is not None:
            if component is not None:
                # A part is selected: product-level documents plus that part's own.
                clauses |= models.Q(product=product, component__isnull=True)
            else:
                # No part selected: every document for the product.
                clauses |= models.Q(product=product)
        if operation is not None:
            clauses |= models.Q(operation=operation)
        if process is not None:
            clauses |= models.Q(
                process=process, product__isnull=True, component__isnull=True
            )
        if clauses:
            qs = qs.filter(clauses)
        return qs.distinct()


class Document(ActivatableModel, AuthoredModel, UUIDModel):
    document_id = models.CharField(max_length=40, unique=True, db_index=True)
    title = models.CharField(max_length=200)
    document_type = models.CharField(
        max_length=25, choices=DocumentType.choices, db_index=True
    )
    revision = models.CharField(max_length=10, default="01")
    effective_date = models.DateField(null=True, blank=True)
    approval_status = models.CharField(
        max_length=20, choices=ApprovalStatus.choices,
        default=ApprovalStatus.DRAFT, db_index=True,
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="documents_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Context
    product = models.ForeignKey(
        "master_data.Product", null=True, blank=True,
        on_delete=models.CASCADE, related_name="documents",
    )
    component = models.ForeignKey(
        "master_data.ProductComponent", null=True, blank=True,
        on_delete=models.CASCADE, related_name="documents",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.CASCADE, related_name="documents",
    )
    operation = models.ForeignKey(
        "master_data.Operation", null=True, blank=True,
        on_delete=models.CASCADE, related_name="documents",
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.CASCADE, related_name="documents",
    )

    # File metadata (the binary itself lives in object storage)
    file = models.FileField(
        upload_to="documents/%Y/%m/", validators=[validate_upload], blank=True, null=True
    )
    file_name = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveBigIntegerField(default=0)
    description = models.TextField(blank=True)

    # Spreadsheets are converted to PDF for previewing (see
    # apps.documents.services.ensure_pdf_preview).  ``preview_source`` is the
    # stored file the PDF was made from, so a new upload is converted again.
    preview_pdf = models.FileField(upload_to="documents/previews/%Y/%m/", blank=True, null=True)
    preview_source = models.CharField(max_length=255, blank=True)
    preview_error = models.CharField(max_length=255, blank=True)

    objects = DocumentQuerySet.as_manager()

    class Meta:
        ordering = ["document_type", "document_id"]

    def __str__(self) -> str:
        return f"{self.document_id} - {self.title}"

    def save(self, *args, **kwargs):
        if self.file and not self.file_name:
            self.file_name = os.path.basename(self.file.name)
            self.file_size = getattr(self.file, "size", 0) or 0
        super().save(*args, **kwargs)
        if self.file and self.preview_source != self.file.name:
            from .services import ensure_pdf_preview

            ensure_pdf_preview(self)

    @property
    def extension(self) -> str:
        return os.path.splitext(self.file_name or "")[1].lower()

    @property
    def is_previewable(self) -> bool:
        return self.extension in PREVIEWABLE

    @property
    def is_approved(self) -> bool:
        return self.approval_status == ApprovalStatus.APPROVED

    @property
    def size_label(self) -> str:
        size = float(self.file_size or 0)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024:
                return f"{size:.0f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"


class DocumentRevision(AuthoredModel):
    """Immutable history of every published revision of a document."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="revision_history")
    revision = models.CharField(max_length=10)
    file = models.FileField(upload_to="documents/revisions/%Y/%m/", blank=True, null=True)
    file_name = models.CharField(max_length=255, blank=True)
    change_note = models.TextField(blank=True)
    effective_date = models.DateField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["document", "revision"], name="uniq_document_revision"
            )
        ]

    def __str__(self) -> str:
        return f"{self.document.document_id} Rev {self.revision}"


class DocumentApproval(AuthoredModel):
    """Approval decision trail: approver, timestamp, comments, decision."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="approvals")
    revision = models.CharField(max_length=10, blank=True)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="document_approvals",
    )
    decision = models.CharField(
        max_length=20, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING
    )
    comments = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.document.document_id} {self.decision}"
