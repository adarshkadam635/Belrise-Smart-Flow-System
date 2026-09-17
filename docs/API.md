# REST API — BUDVE SmartFlow

Base URL: `/api/`. Every endpoint requires authentication and enforces the same
role rules as the portal.

## Authentication

Session (the portal) or JWT (integrations).

```http
POST /api/auth/login/
Content-Type: application/json

{"employee_id": "SA-001", "password": "Belrise@2026"}
```

```json
{
  "success": true,
  "access": "<jwt>",
  "refresh": "<jwt>",
  "user": {"employee_id": "SA-001", "full_name": "Super Admin", "roles": ["SUPER_ADMIN"]}
}
```

Send `Authorization: Bearer <access>` on later calls. `POST /api/auth/refresh/`
rotates the token (60-minute access, 1-day refresh). `POST /api/auth/logout/` ends a
session. `GET /api/auth/me/` returns the current user with role, plant, department,
process, machine and shift.

## Conventions

* **Pagination** — 25 rows per page, `?page=`, `?page_size=` (max 200).
  Response: `{"count", "next", "previous", "results"}`.
* **Search** — `?search=` across the endpoint's indexed text fields.
* **Filter** — exact-match query parameters (`?status=`, `?process=`, `?product=`).
* **Ordering** — `?ordering=field` / `?ordering=-field`.
* **Throttling** — 2000 requests/hour per user, 60/hour anonymous.
* **Errors** — always

```json
{"success": false, "error": {"code": "validation_error", "detail": {"input_quantity": ["..."]}}}
```

Codes: `validation_error` (400), `invalid_credentials` (401), `permission_denied` (403),
`not_found` (404), `server_error` (500).

## Endpoint map

| Resource | Endpoint | Notes |
|---|---|---|
| Users | `/api/users/` | Super Admin only; `POST {id}/disable/`, `enable/`, `reset-password/` |
| Plants / Departments / Shifts | `/api/plants/` `/api/departments/` `/api/shifts/` | |
| Customers / Suppliers | `/api/customers/` `/api/suppliers/` | write = Super or Master Data Admin |
| Processes | `/api/processes/` | |
| Machines | `/api/machines/` | Sub Admins only see their own process |
| Operations | `/api/operations/` | `?process=` |
| Raw materials | `/api/raw-materials/` | `?material_type=PAINT` for paints/chemicals |
| Products | `/api/products/` | plus `{id}/components/`, `{id}/bom/`, `{id}/routing/`, `{id}/quality-parameters/` |
| Components | `/api/components/` | |
| Component operations | `/api/component-operations/` | the operator's Process Details source |
| BOM / Routing | `/api/bom/` `/api/routing/` | |
| Quality parameters | `/api/quality-parameters/` | `?is_checksheet=true` |
| Defect types | `/api/defect-types/` | `?process=` |
| Production orders | `/api/production-orders/` | **looked up by `production_id`** |
| Production processes | `/api/production-processes/` | `?process=&status=` |
| Production counts | `/api/production-counts/` | |
| Inspections | `/api/inspections/` | |
| NCR | `/api/ncr/` | `POST {id}/close/` |
| Defects / Rework / Rejection | `/api/defects/` `/api/rework/` `/api/rejection/` | |
| Finished goods / Batches / Movements | `/api/finished-goods/` `/api/batches/` `/api/stock-movements/` | |
| Documents | `/api/documents/` | `POST {id}/approve/`, `{id}/reject/`; operators see approved only |
| Maintenance | `/api/maintenance/` | |
| PDI | `/api/pdi/` | `POST {id}/inspect/`, `{id}/approve/`, `{id}/reject/` |
| Packing | `/api/packing/` | `POST {id}/generate-labels/`, `{id}/complete/` |
| Dispatch | `/api/dispatch/` | `POST {id}/set-status/`, `GET release-check/?production_id=` |
| Audit | `/api/audit/` | read-only, Super Admin |
| Reports | `/api/reports/?report=` | `super_admin`, `process`, `pdi`, `oee`, `trend`, `quality`, `inventory`, `paint` |
| Scan | `/api/scan/` | resolves a barcode/QR payload to its production context |

## Production lifecycle

```http
POST /api/production-orders/
{"product": 6, "target_quantity": 500, "customer": 1, "due_date": "2026-09-18", "priority": "HIGH"}
→ 201 {"production_id": "PROD-2026-00129", ...}
```

```http
POST /api/production-orders/PROD-2026-00125/start/     {"process": "BENDING", "machine": 1}
POST /api/production-orders/PROD-2026-00125/count/
{"process": "BENDING", "input_quantity": 100, "good_quantity": 92,
 "rework_quantity": 5, "reject_quantity": 3, "pending_quantity": 0}
POST /api/production-orders/PROD-2026-00125/complete/  {"process": "BENDING"}
GET  /api/production-orders/PROD-2026-00125/quality-gate/?process=BENDING
GET  /api/production-orders/PROD-2026-00125/genealogy/
```

An unreconciled count is refused:

```json
{"success": false,
 "error": {"code": "validation_error",
           "detail": {"input_quantity": ["Input must equal Good + Rework + Reject + Pending (got 100 vs 98)."]}}}
```

`quality-gate` explains a block rather than just refusing:

```json
{"allowed": false,
 "reasons": ["An in-process inspection has failed for this step.",
             "Open NCR(s) on this process: NCR-0012."]}
```

`start/` and `complete/` are refused when the routing sequence or a quality gate
blocks them. `complete/` accepts `{"override_reason": "..."}`; the override needs
Super Admin or Quality User and is written to the audit trail.

## Inspections

```http
POST /api/inspections/
{"production_order": 8, "production_process": 22, "inspection_type": "IN_PROCESS",
 "sample_size": 10, "accepted_quantity": 10, "rejected_quantity": 0,
 "rows": [{"parameter_name": "Dimension (mm)", "specification": "100 ± 2",
           "lower_limit": 98, "upper_limit": 102, "actual_value": "100.5"}]}
```

PASS/FAIL is recomputed server-side from the limits — a `result` sent by the client is
ignored. A FAIL puts the routing step on QC hold and notifies Quality.

## PDI → packing → dispatch

```http
POST /api/pdi/                     {"production_order": 8, "quantity": 480}
POST /api/pdi/12/inspect/          {"rows": [...], "remarks": "All parameters OK"}
POST /api/pdi/12/approve/          {"comments": "Released for packing"}
POST /api/packing/                 (portal) or create via the PDI workspace
POST /api/packing/11/generate-labels/
POST /api/packing/11/complete/
GET  /api/dispatch/release-check/?production_id=PROD-2026-00125
POST /api/dispatch/10/set-status/  {"status": "IN_TRANSIT", "note": "Left the plant"}
```

`release-check` returns the exact blockers:

```json
{"production_id": "PROD-2026-00125", "releasable": false,
 "reasons": ["PDI approval is missing.", "Packing has not been completed."]}
```

## Scanning

```http
POST /api/scan/   {"payload": "BUDVE:PROD:PROD-2026-00125"}
```

Accepted payloads: `BUDVE:PROD:<production_id>`,
`BUDVE:PKG:<packing_id>:<package_no>:<production_id>`, `BUDVE:MCH:<machine_id>`,
`BUDVE:DOC:<document_id>:<revision>`, `BUDVE:PART:<part_number>`, and a bare
`PROD-2026-00125` typed by hand. Every payload that identifies a Production ID returns
the full order.

## Reports

```http
GET /api/reports/?report=super_admin
GET /api/reports/?report=process&process=BENDING
GET /api/reports/?report=oee&process=WELDING
```

Every figure is computed from the database by `apps/reporting/selectors.py`.
