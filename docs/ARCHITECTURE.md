# Architecture — BUDVE SmartFlow

## 1. Layering

```
Browser (Django templates + HTMX)        REST clients / integrations
             │                                      │
             ▼                                      ▼
      apps.portal.views                        apps.api.views
             │                                      │
             └──────────────┬───────────────────────┘
                            ▼
                    *.services  (business rules, transactions)
                            │
          apps.reporting.selectors (read models, dashboards)
                            ▼
                      Django ORM models
                            ▼
                        PostgreSQL
```

Supporting services, each its own app:

| Service | App | Responsibility |
|---|---|---|
| Document storage | `documents` | versioned files, approvals, operator visibility |
| Notification | `notifications` | in-app rows + optional e-mail fan-out |
| Audit | `audit` | immutable trail, request context middleware |
| Reporting | `reporting` | every dashboard and report figure |
| Background tasks | `config.celery` | Celery + Redis worker and beat |
| Barcode / QR | `core.barcode` | payload format, encode, decode, images |
| Workflow | `workflow` | configurable transitions, approvals, gate overrides |

### The rule

**Views never contain business logic.** A view parses input, calls a service, and
renders. Both the HTML portal and the REST API call the *same* services, so a rule
cannot be bypassed by choosing a different client.

```python
# apps/portal/views/workspace.py
submit_production_count(production_process=pp, input_quantity=..., ...)

# apps/api/views.py
submit_production_count(production_process=pp, input_quantity=..., ...)
```

## 2. Apps

| App | Owns |
|---|---|
| `core` | abstract base models, the domain vocabulary (`constants.py`), RBAC helpers, tolerance evaluation, sequence numbering, barcode/QR, session timeout, error views |
| `accounts` | `User` (logs in with Employee ID), `Role`, `RoleAssignment`, `UserProfile`, machine/plant assignment, login audit |
| `organizations` | `Organization → Plant → Department → Shift` |
| `master_data` | `Product`, `ProductComponent`, `ComponentOperation`, `ProcessInstruction`, `RawMaterial` (incl. paints/chemicals), `Machine`, `Process`, `Operation`, `OperationStage`, `BOM`, `Routing`, `QualityParameter`, `DefectType`, `NCRType`, `Standard`, `Customer`, `Supplier` |
| `production` | `ProductionOrder` (the Production ID), `ProductionComponent`, `ProductionProcess`, `ProductionStage`, `ProductionCount`, `ProductionHistory` |
| `quality` | `Inspection`, `InspectionResult`, `Defect`, `NCR`, `Rework`, `Rejection`, `RejectionReason`, `CAPA`, `CustomerComplaint` |
| `inventory` | `StorageLocation`, `BatchLot`, `InventoryStock`, `StockMovement`, `FinishedGoods` |
| `documents` | `Document`, `DocumentRevision`, `DocumentApproval`, upload validation |
| `maintenance` | `MaintenanceRequest`, `MaintenanceHistory`, downtime and availability |
| `pdi` | `PDIOrder`, `PDIInspection`, `PDIInspectionItem`, `PDIApproval`, `PackingOrder`, `PackingPackage` |
| `dispatch` | `Transporter`, `DispatchOrder`, `DispatchItem`, `Shipment`, `DispatchHistory` |
| `workflow` | `Workflow`, `WorkflowStep`, `WorkflowApproval`, `StateTransition`, `GateOverride` |
| `audit` | `AuditLog`, `AuditContextMiddleware`, `record_audit()` |
| `notifications` | `Notification`, fan-out services, unread badge context processor |
| `reporting` | selectors only — no models |
| `api` | DRF serializers, viewsets, permissions, pagination, structured errors |
| `portal` | server-rendered views, navigation, exports (CSV/XLSX/PDF) |

## 3. Process-driven Sub Admin workspaces

The four process workspaces (Bending, Pressing, Welding, Painting) share **one** set of
views (`apps/portal/views/workspace.py`) parameterised by a `process` URL segment. What
makes each one distinct is *data*, not code: the `Process` master record supplies the
workspace title, the supervisor label, the greeting line, the footer tagline, the accent
colour and two behaviour flags.

```python
class Process(models.Model):
    code                # BENDING | PRESSING | WELDING | PAINTING | PDI
    name                # "Bending"
    workspace_label     # "Sub Admin - Bending"
    supervisor_title    # -> "Bending Supervisor"
    greeting_subtitle   # "Drive Quality Bending, Build a Better Tomorrow."
    footer_tagline      # "Precision Today. A Better Tomorrow."
    requires_stages     # Welding: multi-stage execution, sequence enforced
    tracks_consumables  # Painting: Paint / Chemicals master + consumption
```

Adding a sixth process is a master-data change plus a routing step — no new views,
templates or URLs. PDI & Dispatch keeps its own portal (`apps/portal/views/pdi_views.py`)
because its screens differ from the production processes.

## 4. The Production ID backbone

`ProductionOrder.production_id` (`PROD-<year>-<5 digits>`) is the single traceability key.
Every downstream record carries it, either directly or through a FK chain:

```
ProductionOrder
 ├── ProductionComponent      (per sub-part progress)
 ├── ProductionProcess        (one per routing step)
 │    ├── ProductionStage     (Welding: Fixture&Tack → Main → Cleaning → Final)
 │    ├── ProductionCount     (the reconciled count transactions)
 │    └── Inspection          (in-process, with results)
 ├── Defect / NCR / Rework / Rejection
 ├── FinishedGoods → BatchLot
 ├── PDIOrder → PDIInspection → PDIApproval (4 steps)
 ├── PackingOrder → PackingPackage (barcode + QR)
 ├── DispatchItem → DispatchOrder → Shipment
 ├── Document
 ├── ProductionHistory        (state-transition timeline)
 └── AuditLog                 (production_id is indexed)
```

## 5. Request lifecycle for a production count

1. Operator posts the counter form (or a client `POST`s `/api/production-orders/<id>/count/`).
2. `SessionTimeoutMiddleware` refreshes idle tracking; `AuditContextMiddleware` stores the
   request so services can audit without plumbing it through every call.
3. The view resolves the `ProductionProcess` and calls `submit_production_count`.
4. The service validates `Input = Good + Rework + Reject + Pending` and that input > 0,
   inside `transaction.atomic`.
5. `ProductionCount.save()` calls `full_clean()`, so the invariant also holds for direct
   ORM writes and the Django admin.
6. `ProductionProcess.recalculate()` re-aggregates from the counts — the denormalised
   totals are never trusted as the source of truth.
7. Painting consumption is issued against stock; low stock raises a notification.
8. `record_audit()` writes the SUBMIT entry with the quantities and the Production ID.

A `ValidationError` from any step rolls the whole transaction back; the portal renders
the message, and the API returns a structured 400.

## 6. Reporting

`apps/reporting/selectors.py` is the only place dashboard figures are produced, and every
function reads the database. Templates receive plain numbers and a JSON payload for
Chart.js. There is no hardcoded metric anywhere in the templates or JavaScript — the smoke
test asserts the Super Admin dashboard prints the live `ProductionOrder.objects.count()`.

`system_status()` actively probes the database, file storage, the barcode service, the
e-mail backend and the audit store, and reports a degraded service rather than raising.

## 7. Error handling

* `apps/core/views.py` serves branded 403/404/500 pages; `DEBUG=False` never leaks a trace.
* `apps/api/exceptions.py` normalises every API error to
  `{"success": false, "error": {"code": ..., "detail": ...}}`.
* Services raise `django.core.exceptions.ValidationError`; both layers translate it.

## 8. Real-time (optional)

Channels is configured and `config/asgi.py` falls back to plain ASGI when Channels or
Redis is unavailable. `apps/portal/consumers.py` exposes a `shopfloor` group and a
fire-and-forget `broadcast()`. No screen depends on it — the application is fully usable
over plain HTTP, which is deliberate for shop-floor networks.

## 9. Storage

`FILE_STORAGE_BACKEND=local` uses the filesystem; `s3` switches to
`django-storages` + boto3 and works with any S3-compatible endpoint (AWS, MinIO,
Supabase). The database stores only file metadata: name, MIME type, size, revision,
uploader and timestamps.
