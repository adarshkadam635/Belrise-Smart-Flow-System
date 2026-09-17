# Database — BUDVE SmartFlow

Target: **PostgreSQL 16**. `USE_SQLITE=True` switches to SQLite for offline inspection
and for the test suite; nothing in the schema depends on PostgreSQL-only features, so
both work.

## 1. Conventions

* `BigAutoField` primary keys.
* Abstract bases in `apps/core/models.py`:
  * `TimeStampedModel` — `created_at`, `updated_at`
  * `AuthoredModel` — adds `created_by`, `updated_by`
  * `UUIDModel` — adds `uid`, the opaque external identifier used in QR payloads
  * `ActivatableModel` — `is_active`; master data is deactivated, never hard-deleted
* Human-readable business keys are unique and indexed: `production_id`, `ncr_number`,
  `pdi_id`, `packing_id`, `dispatch_id`, `document_id`, `machine_id`, `material_code`,
  `product_code`, `employee_id`.
* Master data uses `on_delete=PROTECT`; transactional children use `CASCADE`;
  optional people/machine references use `SET_NULL`.

## 2. Organisation

```
Organization ─< Plant ─< Department ─< Process ─< Machine
                  └─< Shift
```

`accounts.UserProfile` completes the chain to the user (plant, department, process,
machine, shift), and `UserMachineAssignment` / `UserPlantAssignment` allow many-to-many
certification.

## 3. Accounts & RBAC

| Table | Notes |
|---|---|
| `accounts_user` | `USERNAME_FIELD = employee_id`; `must_change_password`, `last_password_change` |
| `accounts_role` | 11 system roles; M2M to `auth_permission` |
| `accounts_roleassignment` | unique `(user, role)`; `is_primary` decides the landing portal |
| `accounts_userprofile` | 1:1 with user — plant, department, process, machine, shift, designation |
| `accounts_loginaudit` | successful and failed authentication attempts with IP and user agent |

## 4. Master data

| Table | Key columns |
|---|---|
| `master_data_product` | `product_code`, `part_number`, `category`, `customer`, `drawing_number`, `revision_number`, `revision_date` |
| `master_data_productcomponent` | unique `(product, part_number)`, `quantity_per_assembly`, `dimensions`, `primary_process`, `primary_operation` |
| `master_data_componentoperation` | unique `(component, operation)`; `spec_values` JSON drives the operator's Process Details rows; `fixture_die`, `machine`, `drawing` |
| `master_data_processinstruction` | ordered numbered steps for one component operation |
| `master_data_machine` | `machine_id`, `process`, `status`, `capacity`, maintenance dates and interval |
| `master_data_operation` / `operationstage` | operations per process; stages give Welding its enforced sequence |
| `master_data_rawmaterial` | `material_type` separates raw materials from paints/chemicals; `current_stock` vs `minimum_stock` derives the stock status |
| `master_data_bom` / `bomitem` | unique `(product, revision)`; `quantity_per_unit`, `scrap_percent`, `alternative_material` |
| `master_data_routing` / `routingstep` | unique `(routing, step_no)`; `is_required`, `skip_allowed`, `quality_gate` |
| `master_data_qualityparameter` | tolerance master, scoped to process / product / component / operation; `is_checksheet` marks operator rows |
| `master_data_defecttype` | process-specific defect catalogue with severity |

### Why `spec_values` is JSON

Bending needs *Tube Size / Thickness / Bend Angle / Bend Radius*; Pressing needs
*Blank Size / Draw Depth / Tonnage*; Painting needs *Coating Thickness / Curing*. An
ordered `[{label, value}]` list keeps every process's own vocabulary without a schema
migration per process, while the numeric tolerances that drive PASS/FAIL stay in
`QualityParameter`, where they are typed and validated.

## 5. Production

| Table | Notes |
|---|---|
| `production_productionorder` | `production_id` unique; `target_quantity`, `completed_quantity`, `status`, `current_process`, `due_date`; index on `(status, -created_at)` |
| `production_productioncomponent` | unique `(production_order, component)` |
| `production_productionprocess` | unique `(production_order, process)`; per-step quantities; index on `(process, status)` |
| `production_productionstage` | unique `(production_process, stage)`; `override_reason`, `overridden_by` |
| `production_productioncount` | the transaction table; indexes on `(production_order, -count_date)` and `count_date`; `consumables` JSON for paint usage |
| `production_productionhistory` | state-transition timeline |

**Invariant, enforced in `clean()` and in the service:**

```
input_quantity = good_quantity + rework_quantity + reject_quantity + pending_quantity
```

`ProductionProcess` totals are a cache — `recalculate()` re-derives them with
`Sum()` over the counts.

## 6. Quality

`quality_inspection` + `quality_inspectionresult` (result recomputed on every save from
`lower_limit`/`upper_limit`), `quality_defect`, `quality_ncr`, `quality_rework`,
`quality_rejection` (FK to an **approved** `quality_rejectionreason`), `quality_capa`,
`quality_customercomplaint`.

## 7. Inventory

`inventory_storagelocation`, `inventory_batchlot`, `inventory_inventorystock`,
`inventory_stockmovement`, `inventory_finishedgoods` (unique `(production_order, batch)`;
`available = finished − allocated − dispatched`).

## 8. Documents

`documents_document` (context FKs to product, component, process, operation and
production order; `approval_status`, `effective_date`, `approved_by`),
`documents_documentrevision` (unique `(document, revision)`), `documents_documentapproval`.

## 9. PDI, packing and dispatch

`pdi_pdiorder` → `pdi_pdiinspection` → `pdi_pdiinspectionitem`; `pdi_pdiapproval`
(unique `(pdi_order, step)`, four steps); `pdi_packingorder` → `pdi_packingpackage`
(unique `(packing_order, package_no)`, carries `qr_payload` and label images);
`dispatch_dispatchorder` → `dispatch_dispatchitem`, `dispatch_shipment` (1:1),
`dispatch_dispatchhistory`.

## 10. Workflow & audit

`workflow_statetransition` (unique `(entity, from_status, to_status)`) makes the
production state machine configuration rather than code. `workflow_workflow` +
`workflow_workflowstep` + `workflow_workflowapproval` (generic FK) drive approval chains.
`workflow_gateoverride` records every quality-gate override with the blocking reasons,
the justification and the user.

`audit_auditlog` is append-only (the admin blocks add/change/delete) and carries
`timestamp`, `user`, `role`, `ip_address`, `action`, `module`, `object_type`,
`object_id`, `object_label`, `production_id`, `old_value`, `new_value`, `reason`, with
indexes on `(module, -timestamp)` and `(object_type, object_id)`.

## 11. Traceability query

```sql
SELECT po.production_id,
       pr.name                AS product,
       p.name                 AS process,
       pc.count_date, pc.input_quantity, pc.good_quantity,
       pc.rework_quantity, pc.reject_quantity, pc.pending_quantity,
       u.employee_id          AS operator,
       m.machine_id
FROM production_productionorder   po
JOIN master_data_product          pr ON pr.id = po.product_id
JOIN production_productionprocess pp ON pp.production_order_id = po.id
JOIN master_data_process          p  ON p.id  = pp.process_id
LEFT JOIN production_productioncount pc ON pc.production_process_id = pp.id
LEFT JOIN accounts_user           u  ON u.id  = pc.operator_id
LEFT JOIN master_data_machine     m  ON m.id  = pc.machine_id
WHERE po.production_id = 'PROD-2026-00125'
ORDER BY pp.sequence, pc.count_date;
```

The same chain is available as `production.services.genealogy(order)` and at
`GET /api/production-orders/<production_id>/genealogy/`.

## 12. Migrations

```bash
python manage.py makemigrations
python manage.py migrate
python manage.py showmigrations
python manage.py sqlmigrate production 0001
```

Migrations are committed. Never edit an applied migration — add a new one.
