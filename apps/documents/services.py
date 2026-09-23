"""Document control services: publish revisions, approve, obsolete."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import ApprovalStatus, AuditAction, RoleCode
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import Document, DocumentApproval, DocumentRevision


@transaction.atomic
def submit_for_approval(document: Document, *, actor=None, request=None, comments: str = ""):
    document.approval_status = ApprovalStatus.PENDING
    document.save(update_fields=["approval_status", "updated_at"])
    DocumentApproval.objects.create(
        document=document, revision=document.revision, decision=ApprovalStatus.PENDING,
        comments=comments, created_by=actor,
    )
    record_audit(
        action=AuditAction.SUBMIT, module="Document Control", obj=document,
        reason="Submitted for approval", user=actor, request=request,
    )
    notify_roles(
        [RoleCode.SUPER_ADMIN, RoleCode.QUALITY_USER],
        event=NotificationEvent.DOCUMENT_APPROVAL_REQUIRED,
        title=f"Document approval required: {document.document_id}",
        message=f"{document.title} (Rev {document.revision}) is awaiting approval.",
    )
    return document


@transaction.atomic
def approve_document(document: Document, *, approver, comments: str = "", request=None):
    previous = document.approval_status
    document.approval_status = ApprovalStatus.APPROVED
    document.approved_by = approver
    document.approved_at = timezone.now()
    if not document.effective_date:
        document.effective_date = timezone.localdate()
    document.save(
        update_fields=["approval_status", "approved_by", "approved_at", "effective_date", "updated_at"]
    )
    DocumentApproval.objects.create(
        document=document, revision=document.revision, approver=approver,
        decision=ApprovalStatus.APPROVED, comments=comments, decided_at=timezone.now(),
        created_by=approver,
    )
    record_audit(
        action=AuditAction.APPROVE, module="Document Control", obj=document,
        old_value={"approval_status": previous},
        new_value={"approval_status": ApprovalStatus.APPROVED},
        reason=comments, user=approver, request=request,
    )
    return document


@transaction.atomic
def reject_document(document: Document, *, approver, comments: str = "", request=None):
    previous = document.approval_status
    document.approval_status = ApprovalStatus.REJECTED
    document.save(update_fields=["approval_status", "updated_at"])
    DocumentApproval.objects.create(
        document=document, revision=document.revision, approver=approver,
        decision=ApprovalStatus.REJECTED, comments=comments, decided_at=timezone.now(),
        created_by=approver,
    )
    record_audit(
        action=AuditAction.REJECT, module="Document Control", obj=document,
        old_value={"approval_status": previous},
        new_value={"approval_status": ApprovalStatus.REJECTED},
        reason=comments, user=approver, request=request,
    )
    return document


@transaction.atomic
def publish_revision(document: Document, *, revision: str, file=None, change_note: str = "",
                     actor=None, request=None):
    """Archive the current revision and move the document to a new one."""
    DocumentRevision.objects.create(
        document=document, revision=document.revision, file=document.file,
        file_name=document.file_name, change_note=change_note,
        effective_date=document.effective_date, superseded_at=timezone.now(),
        created_by=actor,
    )
    old = {"revision": document.revision, "approval_status": document.approval_status}
    document.revision = revision
    document.approval_status = ApprovalStatus.DRAFT
    document.approved_by = None
    document.approved_at = None
    document.effective_date = None
    if file is not None:
        document.file = file
        document.file_name = getattr(file, "name", "")
        document.file_size = getattr(file, "size", 0) or 0
    document.save()
    record_audit(
        action=AuditAction.UPDATE, module="Document Control", obj=document,
        old_value=old, new_value={"revision": revision, "approval_status": ApprovalStatus.DRAFT},
        reason=change_note or "New revision published", user=actor, request=request,
    )
    return document


def operator_documents(*, product=None, component=None, operation=None, process=None,
                       doc_types=None):
    """Approved, effective documents an operator may open for this context."""
    return (
        Document.objects.visible_to_operators()
        .for_context(
            product=product, component=component, operation=operation,
            process=process, doc_types=doc_types,
        )
        .order_by("document_type", "-effective_date")
    )


def ensure_pdf_preview(document: Document) -> None:
    """
    Make sure a spreadsheet document has an up-to-date PDF preview.

    Runs when the file is saved, and again lazily for documents uploaded
    before previews existed.  A file that cannot be converted keeps no PDF
    and records why, so the page can say so instead of failing.
    """
    import logging
    import os

    from django.core.files.base import ContentFile

    from .pdf_convert import spreadsheet_to_pdf
    from .preview import preview_kind

    if not document.file or document.preview_source == document.file.name:
        return
    if preview_kind(os.path.splitext(document.file_name or document.file.name)[1]) != "sheet":
        return

    old_pdf = document.preview_pdf.name if document.preview_pdf else ""
    try:
        pdf = spreadsheet_to_pdf(document.file, document.file_name, title=document.title)
    except Exception as exc:  # noqa: BLE001 - a bad upload must still save
        logging.getLogger(__name__).warning("PDF preview failed for %s: %s", document.pk, exc)
        document.preview_pdf = None
        document.preview_error = f"This spreadsheet could not be converted to PDF ({exc.__class__.__name__})."[:255]
    else:
        stem = os.path.splitext(os.path.basename(document.file_name or document.file.name))[0]
        document.preview_pdf.save(f"{stem}.pdf", ContentFile(pdf), save=False)
        document.preview_error = ""
    document.preview_source = document.file.name
    Document.objects.filter(pk=document.pk).update(
        preview_pdf=document.preview_pdf.name if document.preview_pdf else None,
        preview_source=document.preview_source, preview_error=document.preview_error,
    )
    if old_pdf and old_pdf != (document.preview_pdf.name if document.preview_pdf else ""):
        document.preview_pdf.storage.delete(old_pdf)
