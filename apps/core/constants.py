"""
Domain vocabulary for BUDVE SmartFlow.

Terminology here is deliberate and mirrors the shop-floor language used in the
BUDVE SmartFlow reference screens: "Production ID", "Sub Admin", "Bending",
"PDI", "Dispatch".  Do not genericise these labels.

PDI and Dispatch are two separate processes: PDI inspects the finished major
part, Dispatch packs and ships it.
"""
from django.db import models


class ProcessCode(models.TextChoices):
    BENDING = "BENDING", "Bending"
    PRESSING = "PRESSING", "Pressing"
    WELDING = "WELDING", "Welding"
    PAINTING = "PAINTING", "Painting"
    PDI = "PDI", "PDI"
    DISPATCH = "DISPATCH", "Dispatch"


#: Ordered manufacturing route used as the default routing sequence.
PROCESS_SEQUENCE = [
    ProcessCode.BENDING,
    ProcessCode.PRESSING,
    ProcessCode.WELDING,
    ProcessCode.PAINTING,
    ProcessCode.PDI,
    ProcessCode.DISPATCH,
]


# ==========================================================================
# The fixed process catalogue built by ``seed_process_catalogue``
# ==========================================================================
#: Pressing is executed as four named operations, always in this order.
PRESSING_OPERATIONS = [
    ("OP-PRS-BLANKING", "Blanking"),
    ("OP-PRS-FORMING", "Forming"),
    ("OP-PRS-PIERCING", "Piercing"),
    ("OP-PRS-RESTRIKING", "Restriking"),
]

#: Painting is executed as one of two coating lines.
PAINTING_OPERATIONS = [
    ("OP-PNT-POWDER", "Powder Coating"),
    ("OP-PNT-CED", "CED"),
]

#: Welding is stage-wise: seven process-level stages, renameable per plant.
WELDING_STAGE_COUNT = 7


class RoleCode(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
    MASTER_DATA_ADMIN = "MASTER_DATA_ADMIN", "Master Data Admin"
    BENDING_SUB_ADMIN = "BENDING_SUB_ADMIN", "Bending Sub Admin"
    PRESSING_SUB_ADMIN = "PRESSING_SUB_ADMIN", "Pressing Sub Admin"
    WELDING_SUB_ADMIN = "WELDING_SUB_ADMIN", "Welding Sub Admin"
    PAINTING_SUB_ADMIN = "PAINTING_SUB_ADMIN", "Painting Sub Admin"
    PDI_SUB_ADMIN = "PDI_SUB_ADMIN", "PDI Sub Admin"
    DISPATCH_SUB_ADMIN = "DISPATCH_SUB_ADMIN", "Dispatch Sub Admin"
    MACHINE_USER = "MACHINE_USER", "Machine User / Operator"
    QUALITY_USER = "QUALITY_USER", "Quality User"
    MAINTENANCE_USER = "MAINTENANCE_USER", "Maintenance User"
    MANAGEMENT_USER = "MANAGEMENT_USER", "Management / Reporting User"


#: Sub Admin role -> the single process it owns.
SUB_ADMIN_PROCESS = {
    RoleCode.BENDING_SUB_ADMIN: ProcessCode.BENDING,
    RoleCode.PRESSING_SUB_ADMIN: ProcessCode.PRESSING,
    RoleCode.WELDING_SUB_ADMIN: ProcessCode.WELDING,
    RoleCode.PAINTING_SUB_ADMIN: ProcessCode.PAINTING,
    RoleCode.PDI_SUB_ADMIN: ProcessCode.PDI,
    RoleCode.DISPATCH_SUB_ADMIN: ProcessCode.DISPATCH,
}


class MachineStatus(models.TextChoices):
    RUNNING = "RUNNING", "Running"
    IDLE = "IDLE", "Idle"
    MAINTENANCE = "MAINTENANCE", "Maintenance"
    BREAKDOWN = "BREAKDOWN", "Breakdown"
    OFFLINE = "OFFLINE", "Offline"


class ProductionOrderStatus(models.TextChoices):
    CREATED = "CREATED", "Created"
    APPROVED = "APPROVED", "Approved"
    QUEUED = "QUEUED", "Queued"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    PAUSED = "PAUSED", "Paused"
    QC_HOLD = "QC_HOLD", "QC Hold"
    COMPLETED = "COMPLETED", "Completed"
    REWORK = "REWORK", "Rework"
    REJECTED = "REJECTED", "Rejected"
    PDI = "PDI", "PDI"
    PACKED = "PACKED", "Packed"
    DISPATCHED = "DISPATCHED", "Dispatched"
    CLOSED = "CLOSED", "Closed"


class ProcessStatus(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not Started"
    WAITING = "WAITING", "Waiting"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    PAUSED = "PAUSED", "Paused"
    QC_HOLD = "QC_HOLD", "QC Hold"
    COMPLETED = "COMPLETED", "Completed"


class Priority(models.TextChoices):
    HIGH = "HIGH", "High"
    MEDIUM = "MEDIUM", "Medium"
    LOW = "LOW", "Low"


class InspectionStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    UNDER_INSPECTION = "UNDER_INSPECTION", "Under Inspection"
    PASS = "PASS", "Pass"
    FAIL = "FAIL", "Fail"


class ResultChoice(models.TextChoices):
    PASS = "PASS", "Pass"
    FAIL = "FAIL", "Fail"


class Severity(models.TextChoices):
    CRITICAL = "CRITICAL", "Critical"
    MAJOR = "MAJOR", "Major"
    MINOR = "MINOR", "Minor"


class NCRStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    UNDER_REVIEW = "UNDER_REVIEW", "Under Review"
    CLOSED = "CLOSED", "Closed"


class DefectStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    CLOSED = "CLOSED", "Closed"


class ReworkStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    REWORKED = "REWORKED", "Reworked"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


class RejectionStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    IN_REVIEW = "IN_REVIEW", "In Review"
    FAILED = "FAILED", "Failed"
    CLOSED = "CLOSED", "Closed"


class StockStatus(models.TextChoices):
    IN_STOCK = "IN_STOCK", "In Stock"
    LOW_STOCK = "LOW_STOCK", "Low Stock"
    OUT_OF_STOCK = "OUT_OF_STOCK", "Out of Stock"


class MaterialType(models.TextChoices):
    PAINT = "PAINT", "Paint"
    CHEMICAL = "CHEMICAL", "Chemical"
    THINNER = "THINNER", "Thinner"
    HARDENER = "HARDENER", "Hardener"
    DEGREASER = "DEGREASER", "Degreaser"
    PRIMER = "PRIMER", "Primer"
    TOP_COAT = "TOP_COAT", "Top Coat"
    RAW = "RAW", "Raw Material"
    CONSUMABLE = "CONSUMABLE", "Consumable"


class DocumentType(models.TextChoices):
    SOP = "SOP", "SOP"
    WORK_INSTRUCTION = "WI", "Work Instruction"
    DRAWING = "DRAWING", "Drawing"
    PFD = "PFD", "PFD"
    PFMEA = "PFMEA", "PFMEA"
    CONTROL_PLAN = "CONTROL_PLAN", "Control Plan"
    PACKING_STANDARD = "PACKING_STANDARD", "Packing Standard"
    QUALITY_STANDARD = "QUALITY_STANDARD", "Quality Standard"
    PRODUCTION_DOC = "PRODUCTION_DOC", "Production Document"
    PDI_DOC = "PDI_DOC", "PDI Document"
    INSPECTION_REPORT = "INSPECTION_REPORT", "Inspection Report"
    PACKING_DOC = "PACKING_DOC", "Packing Document"
    DISPATCH_DOC = "DISPATCH_DOC", "Dispatch Document"
    CERTIFICATE = "CERTIFICATE", "Certificate"
    CUSTOMER_DOC = "CUSTOMER_DOC", "Customer Document"
    SPECIFICATION = "SPECIFICATION", "Specification"
    FORM = "FORM", "Form"
    REPORT = "REPORT", "Report"


#: The five document tabs an operator is allowed to browse.
OPERATOR_DOCUMENT_TYPES = [
    DocumentType.DRAWING,
    DocumentType.PFD,
    DocumentType.PFMEA,
    DocumentType.CONTROL_PLAN,
    DocumentType.PACKING_STANDARD,
]


class ApprovalStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING = "PENDING", "Pending"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    RETURNED = "RETURNED", "Returned"
    OBSOLETE = "OBSOLETE", "Obsolete"


class PDIStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    IN_INSPECTION = "IN_INSPECTION", "In Inspection"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    COMPLETED = "COMPLETED", "Completed"


class PackingStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    IN_PACKING = "IN_PACKING", "In Packing"
    COMPLETED = "COMPLETED", "Completed"


class PackageStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    PACKED = "PACKED", "Packed"


class DispatchStatus(models.TextChoices):
    PLANNED = "PLANNED", "Planned"
    LOADED = "LOADED", "Loaded"
    IN_TRANSIT = "IN_TRANSIT", "In Transit"
    DELIVERED = "DELIVERED", "Delivered"
    CANCELLED = "CANCELLED", "Cancelled"
    DELAYED = "DELAYED", "Delayed"


class MaintenanceType(models.TextChoices):
    PREVENTIVE = "PREVENTIVE", "Preventive Maintenance"
    BREAKDOWN = "BREAKDOWN", "Breakdown"
    CORRECTIVE = "CORRECTIVE", "Corrective Maintenance"


class MaintenanceStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    ASSIGNED = "ASSIGNED", "Assigned"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class AuditAction(models.TextChoices):
    CREATE = "CREATE", "Created"
    UPDATE = "UPDATE", "Updated"
    DELETE = "DELETE", "Deleted"
    LOGIN = "LOGIN", "Logged in"
    LOGOUT = "LOGOUT", "Logged out"
    LOGIN_FAILED = "LOGIN_FAILED", "Login failed"
    APPROVE = "APPROVE", "Approved"
    REJECT = "REJECT", "Rejected"
    SUBMIT = "SUBMIT", "Submitted"
    START = "START", "Started"
    COMPLETE = "COMPLETE", "Completed"
    OVERRIDE = "OVERRIDE", "Quality gate override"
    EXPORT = "EXPORT", "Exported"


class InventoryCategory(models.TextChoices):
    RAW_MATERIAL = "RAW_MATERIAL", "Raw Material"
    WIP = "WIP", "WIP"
    FINISHED_GOODS = "FINISHED_GOODS", "Finished Goods"


class MovementType(models.TextChoices):
    RECEIPT = "RECEIPT", "Receipt"
    ISSUE = "ISSUE", "Issue"
    RETURN = "RETURN", "Return"
    ADJUSTMENT = "ADJUSTMENT", "Adjustment"
    SCRAP = "SCRAP", "Scrap"
    TRANSFER = "TRANSFER", "Transfer"


class UOM(models.TextChoices):
    PCS = "Pcs", "Pcs"
    KG = "Kg", "Kg"
    LTR = "Ltr", "Ltr"
    MTR = "Mtr", "Mtr"
    NOS = "Nos", "Nos"
    SET = "Set", "Set"
    SQM = "SqM", "SqM"


#: Badge palette used consistently by the UI layer (see static/css/budve.css).
STATUS_BADGE_CLASS = {
    "RUNNING": "badge-green", "IDLE": "badge-amber", "MAINTENANCE": "badge-amber",
    "BREAKDOWN": "badge-red", "OFFLINE": "badge-slate",
    "ACTIVE": "badge-green", "INACTIVE": "badge-slate",
    "IN_STOCK": "badge-green", "LOW_STOCK": "badge-amber", "OUT_OF_STOCK": "badge-red",
    "PASS": "badge-green", "FAIL": "badge-red",
    "PENDING": "badge-amber", "UNDER_INSPECTION": "badge-blue",
    "IN_INSPECTION": "badge-blue", "APPROVED": "badge-green", "REJECTED": "badge-red",
    "DRAFT": "badge-slate", "RETURNED": "badge-amber", "OBSOLETE": "badge-slate",
    "OPEN": "badge-amber", "IN_PROGRESS": "badge-blue", "UNDER_REVIEW": "badge-blue",
    "CLOSED": "badge-green", "REWORKED": "badge-green", "VERIFIED": "badge-green",
    "IN_REVIEW": "badge-blue", "FAILED": "badge-red",
    "CREATED": "badge-slate", "QUEUED": "badge-slate", "WAITING": "badge-amber",
    "NOT_STARTED": "badge-slate", "PAUSED": "badge-amber", "QC_HOLD": "badge-red",
    "COMPLETED": "badge-green", "REWORK": "badge-amber",
    "PLANNED": "badge-amber", "LOADED": "badge-blue", "IN_TRANSIT": "badge-blue",
    "DELIVERED": "badge-green", "CANCELLED": "badge-slate", "DELAYED": "badge-red",
    "IN_PACKING": "badge-blue", "PACKED": "badge-green",
    "DISPATCHED": "badge-green", "PDI": "badge-blue",
    "HIGH": "badge-red", "MEDIUM": "badge-amber", "LOW": "badge-slate",
    "CRITICAL": "badge-red", "MAJOR": "badge-amber", "MINOR": "badge-slate",
    "REQUESTED": "badge-amber", "ASSIGNED": "badge-blue",
}
