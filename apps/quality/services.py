"""Quality services: inspections, checksheets, defects, NCR, rework, rejection."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import (
    AuditAction,
    InspectionStatus,
    NCRStatus,
    RejectionStatus,
    ResultChoice,
    ReworkStatus,
    RoleCode,
    Severity,
)
from apps.core.utils import next_sequence
from apps.master_data.models import QualityParameter
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import (
    CAPA,
    NCR,
    Defect,
    Inspection,
    InspectionResult,
    InspectionType,
    Rejection,
    RejectionReason,
    Rework,
)


# ==========================================================================
# Tolerance master lookup
# ==========================================================================
def checksheet_parameters(*, component=None, operation=None, product=None, process=None,
                          stage=None, checksheet_only: bool = False):
    """
    Resolve the tolerance rows for a context, most specific first.

    Sub-part + operation + welding stage beats sub-part + operation, beats
    sub-part, beats product, beats process - so a drawing-specific tolerance
    always wins over the generic process default.  A row that names a stage is
    only ever returned for that stage.
    """
    base = QualityParameter.objects.filter(is_active=True)
    if checksheet_only:
        base = base.filter(is_checksheet=True)

    branches = []
    if stage is not None:
        branches.append({"component": component, "operation": operation, "stage": stage})
        branches.append({"product": product, "operation": operation, "stage": stage})
    branches += [
        {"component": component, "operation": operation, "stage": None},
        {"component": component, "stage": None},
        {"product": product, "operation": operation, "stage": None},
        {"product": product, "stage": None},
        {"operation": operation, "stage": None},
        {"process": process, "stage": None},
    ]

    for filters in branches:
        scope = {k: v for k, v in filters.items() if k != "stage"}
        # Every key a branch names must be supplied, otherwise the branch would
        # silently widen: a missing sub-part would turn "this sub-part at this
        # operation" into "every product's rows for this operation".
        if not scope or any(v is None for v in scope.values()):
            continue
        # A blank ``stage`` on the branch means "rows that name no stage",
        # which is what keeps stage-specific rows out of the generic sheet.
        if filters["stage"] is None:
            scope["stage__isnull"] = True
        else:
            scope["stage"] = filters["stage"]
        qs = base.filter(**scope).order_by("sequence", "id")
        if qs.exists():
            return qs
    return base.none()


# ==========================================================================
# Inspections
# ==========================================================================
@transaction.atomic
def submit_inspection(
    *,
    production_order,
    rows: list[dict],
    production_process=None,
    process=None,
    component=None,
    operation=None,
    stage=None,
    inspector=None,
    inspection_type: str = InspectionType.IN_PROCESS,
    sample_size: int = 0,
    accepted_quantity: int = 0,
    rejected_quantity: int = 0,
    remarks: str = "",
    request=None,
) -> Inspection:
    """
    Record an inspection or operator checksheet.

    ``rows`` = ``[{parameter_name, specification, lower_limit, upper_limit,
    actual_value, parameter_id?}]``.  Results are recomputed from the limits -
    the client's PASS/FAIL opinion is ignored.
    """
    if not rows:
        raise ValidationError("At least one inspection parameter is required.")

    inspection = Inspection.objects.create(
        inspection_no=next_sequence(Inspection, "inspection_no", "QCR", width=4),
        inspection_type=inspection_type,
        production_order=production_order,
        production_process=production_process,
        process=process or (production_process.process if production_process else None),
        component=component,
        operation=operation,
        stage=stage,
        inspector=inspector,
        sample_size=sample_size,
        accepted_quantity=accepted_quantity,
        rejected_quantity=rejected_quantity,
        remarks=remarks,
        status=InspectionStatus.UNDER_INSPECTION,
        created_by=inspector,
    )

    for index, row in enumerate(rows, start=1):
        InspectionResult.objects.create(
            inspection=inspection,
            parameter_id=row.get("parameter_id"),
            sequence=row.get("sequence", index),
            parameter_name=row.get("parameter_name") or row.get("parameter") or "",
            specification=row.get("specification", ""),
            lower_limit=row.get("lower_limit"),
            upper_limit=row.get("upper_limit"),
            actual_value=str(row.get("actual_value", "")),
        )

    status = inspection.recompute_status()

    record_audit(
        action=AuditAction.SUBMIT, module="Quality", obj=inspection,
        new_value={"status": status, "parameters": len(rows)},
        reason=remarks, user=inspector, request=request,
        production_id=production_order.production_id,
    )

    if status == InspectionStatus.FAIL:
        failed = [
            r.parameter_name for r in inspection.results.filter(result=ResultChoice.FAIL)
        ]
        notify_roles(
            [RoleCode.QUALITY_USER, RoleCode.SUPER_ADMIN],
            event=NotificationEvent.INSPECTION_FAILED,
            title=f"Inspection failed: {production_order.production_id}",
            message="Out of specification: " + ", ".join(failed),
            production_id=production_order.production_id,
            send_email=True,
        )
        if production_process is not None:
            from apps.core.constants import ProcessStatus

            production_process.status = ProcessStatus.QC_HOLD
            production_process.save(update_fields=["status", "updated_at"])

    return inspection


# ==========================================================================
# Defects
# ==========================================================================
@transaction.atomic
def record_defect(*, defect_type, quantity: int, production_order=None, production_process=None,
                  inspection=None, severity: str | None = None, description: str = "",
                  actor=None, request=None) -> Defect:
    defect = Defect.objects.create(
        defect_type=defect_type,
        production_order=production_order,
        production_process=production_process,
        inspection=inspection,
        quantity=quantity,
        severity=severity or defect_type.severity,
        description=description,
        created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Quality", obj=defect,
        new_value={"defect": defect_type.code, "quantity": quantity},
        user=actor, request=request,
        production_id=production_order.production_id if production_order else "",
    )
    return defect


# ==========================================================================
# NCR
# ==========================================================================
@transaction.atomic
def create_ncr(*, issue: str, quantity: int, production_order=None, process=None, machine=None,
               operator=None, defect_type=None, ncr_type=None, severity: str = Severity.MAJOR,
               owner=None, due_date=None, root_cause: str = "", containment_action: str = "",
               actor=None, request=None) -> NCR:
    ncr = NCR.objects.create(
        ncr_number=next_sequence(NCR, "ncr_number", "NCR"),
        production_order=production_order,
        product=production_order.product if production_order else None,
        process=process,
        machine=machine,
        operator=operator,
        defect_type=defect_type,
        ncr_type=ncr_type,
        issue=issue,
        quantity=quantity,
        severity=severity,
        owner=owner,
        due_date=due_date,
        root_cause=root_cause,
        containment_action=containment_action,
        created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Quality", obj=ncr,
        new_value={"issue": issue, "quantity": quantity, "severity": severity},
        user=actor, request=request,
        production_id=production_order.production_id if production_order else "",
    )
    recipients = [RoleCode.QUALITY_USER, RoleCode.SUPER_ADMIN]
    notify_roles(
        recipients,
        event=NotificationEvent.NCR_CREATED,
        title=f"NCR raised: {ncr.ncr_number}",
        message=issue,
        production_id=ncr.production_id,
    )
    if owner is not None:
        from apps.notifications.services import notify_users

        notify_users(
            [owner], event=NotificationEvent.NCR_ASSIGNED,
            title=f"NCR {ncr.ncr_number} assigned to you", message=issue,
            production_id=ncr.production_id,
        )
    return ncr


@transaction.atomic
def close_ncr(ncr: NCR, *, corrective_action: str, preventive_action: str = "",
              actor=None, request=None) -> NCR:
    if not corrective_action.strip():
        raise ValidationError("A corrective action is required before closing an NCR.")
    previous = ncr.status
    ncr.corrective_action = corrective_action
    ncr.preventive_action = preventive_action
    ncr.status = NCRStatus.CLOSED
    ncr.closed_at = timezone.now()
    ncr.save(update_fields=[
        "corrective_action", "preventive_action", "status", "closed_at", "updated_at"
    ])
    record_audit(
        action=AuditAction.UPDATE, module="Quality", obj=ncr,
        old_value={"status": previous}, new_value={"status": NCRStatus.CLOSED},
        reason=corrective_action, user=actor, request=request,
        production_id=ncr.production_id,
    )
    return ncr


# ==========================================================================
# Rework & rejection
# ==========================================================================
@transaction.atomic
def create_rework(*, quantity: int, reason: str, production_order=None, process=None,
                  operator=None, ncr=None, actor=None, request=None) -> Rework:
    rework = Rework.objects.create(
        reference_no=next_sequence(Rework, "reference_no", "RW"),
        production_order=production_order,
        process=process,
        ncr=ncr,
        quantity=quantity,
        reason=reason,
        operator=operator,
        created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Quality", obj=rework,
        new_value={"quantity": quantity, "reason": reason}, user=actor, request=request,
        production_id=rework.production_id,
    )
    return rework


@transaction.atomic
def verify_rework(rework: Rework, *, verifier, accepted: bool = True, remarks: str = "",
                  request=None) -> Rework:
    previous = rework.status
    rework.status = ReworkStatus.VERIFIED if accepted else ReworkStatus.REJECTED
    rework.verified_by = verifier
    rework.remarks = remarks
    rework.save(update_fields=["status", "verified_by", "remarks", "updated_at"])
    record_audit(
        action=AuditAction.UPDATE, module="Quality", obj=rework,
        old_value={"status": previous}, new_value={"status": rework.status},
        reason=remarks, user=verifier, request=request, production_id=rework.production_id,
    )
    return rework


@transaction.atomic
def create_rejection(*, quantity: int, reason_code: str, production_order=None, process=None,
                     operator=None, note: str = "", ncr=None, actor=None,
                     request=None) -> Rejection:
    """A rejection requires an *approved* reason from the master list."""
    reason = RejectionReason.objects.filter(code=reason_code, is_active=True).first()
    if reason is None:
        raise ValidationError(
            f"'{reason_code}' is not an approved rejection reason. "
            "Select a reason from the master list."
        )
    rejection = Rejection.objects.create(
        reference_no=next_sequence(Rejection, "reference_no", "RJ"),
        production_order=production_order,
        process=process,
        ncr=ncr,
        quantity=quantity,
        reason=reason,
        reason_note=note,
        operator=operator,
        status=RejectionStatus.PENDING if reason.requires_approval else RejectionStatus.CLOSED,
        created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Quality", obj=rejection,
        new_value={"quantity": quantity, "reason": reason.code}, reason=note,
        user=actor, request=request, production_id=rejection.production_id,
    )
    return rejection


@transaction.atomic
def approve_rejection(rejection: Rejection, *, approver, request=None) -> Rejection:
    previous = rejection.status
    rejection.status = RejectionStatus.CLOSED
    rejection.approved_by = approver
    rejection.save(update_fields=["status", "approved_by", "updated_at"])
    record_audit(
        action=AuditAction.APPROVE, module="Quality", obj=rejection,
        old_value={"status": previous}, new_value={"status": RejectionStatus.CLOSED},
        user=approver, request=request, production_id=rejection.production_id,
    )
    return rejection


@transaction.atomic
def create_capa(*, title: str, ncr=None, root_cause: str = "", corrective_action: str = "",
                preventive_action: str = "", owner=None, due_date=None, actor=None) -> CAPA:
    capa = CAPA.objects.create(
        capa_number=next_sequence(CAPA, "capa_number", "CAPA"),
        ncr=ncr, title=title, root_cause=root_cause,
        corrective_action=corrective_action, preventive_action=preventive_action,
        owner=owner, due_date=due_date, created_by=actor,
    )
    record_audit(action=AuditAction.CREATE, module="Quality", obj=capa, user=actor)
    return capa
