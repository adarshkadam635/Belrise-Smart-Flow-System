# Workflow & business rules — BUDVE SmartFlow

Everything below is enforced **server-side**. The browser mirrors these rules for
feedback only; bypassing the UI does not bypass the rule.

## 1. Production order state machine

```
CREATED ──► APPROVED ──► QUEUED ──► IN_PROGRESS ──► COMPLETED ──► PDI ──► PACKED ──► DISPATCHED ──► CLOSED
                                        │  ▲  │
                                 PAUSED ◄┘  │  └──► QC_HOLD ──► REWORK ──► IN_PROGRESS
                                            └───────── REWORK ┘
                                                        └────► REJECTED ──► CLOSED
```

The permitted edges live in `workflow_statetransition`, not in an `if` tree.
`set_order_status()` calls `assert_transition()`; an unconfigured edge raises
`ValidationError`. A fresh install with no rows is permissive so the app is usable
before seeding; `seed_demo` installs the 26 real edges.

Process-level status is separate: `NOT_STARTED → WAITING → IN_PROGRESS ⇄ PAUSED →
QC_HOLD → COMPLETED`.

## 2. Routing sequence

`start_process()` refuses to start a step while an earlier **required** step is
incomplete. A `RoutingStep` marked `skip_allowed` or `is_required=False` is ignored by
the check.

```
Routing sequence violation: Bending, Pressing must be completed first.
```

Completing a step sets the next one to `WAITING` and carries the good quantity forward
as its input.

## 3. Production count reconciliation

```
Input = Good + Rework + Reject + Pending
```

Enforced in three places so no client can get around it:

1. `ProductionCount.clean()` — model validation
2. `ProductionCount.save()` — calls `full_clean()`, so direct ORM writes and the Django
   admin are covered
3. `submit_production_count()` — the service, before anything is written

Example from the reference screens: `100 = 92 + 5 + 3 + 0` ✓

## 4. Checksheets and inspections

Tolerances come from `QualityParameter` (component + operation beats component, beats
product, beats process). `evaluate_tolerance()` decides the result:

* `actual < lower_limit` → **FAIL**
* `actual > upper_limit` → **FAIL**
* otherwise → **PASS**
* non-numeric values pass unless they read `NOT OK`, `NG`, `NOK`, `FAIL` or `REJECT`

`InspectionResult.save()` always recomputes, so a client-supplied result is discarded.
Any failed parameter fails the whole inspection, puts the routing step on `QC_HOLD` and
notifies Quality by e-mail and in-app.

## 5. Quality gates

`quality_gate(production_process)` blocks completion when:

| Condition | Message |
|---|---|
| An inspection for the step failed | *An in-process inspection has failed for this step.* |
| No passed inspection exists (and the routing step has `quality_gate=True`) | *A passed in-process inspection is required before completion.* |
| An NCR on this Production ID and process is open | *Open NCR(s) on this process: NCR-0012.* |
| A multi-stage process has incomplete stages | *Incomplete stage(s): Main Welding.* |
| No good quantity recorded | *No good quantity has been recorded for this step.* |

### Override

Only a **Super Admin** or **Quality User** may override, and only with a reason. The
override writes a `GateOverride` row (gate, blocking reasons, justification, user,
timestamp) **and** an `AuditLog` entry with `action=OVERRIDE`. Everyone else gets
*"Your role is not authorised to override a blocked quality gate."*

## 6. Multi-stage execution (Welding)

`OperationStage` defines the sequence; `ProductionStage` rows are materialised the first
time the step starts.

```
1. Fixture & Tack Welding
2. Main Welding
3. Cleaning & Visual Check
4. Final Inspection
```

`complete_stage()` refuses out-of-sequence completion. An authorised user may override
with a reason, which is recorded on the stage *and* as a gate override.

## 7. PDI approval chain

```
Inspection Completed ──► PDI Review ──► PDI Approved ──► Ready for Packing
```

Four `PDIApproval` rows are created with the PDI order. `approve_pdi()` refuses unless
the PDI inspection result is **PASS**, then completes the *PDI Approved* and
*Ready for Packing* steps and moves the production order to `PDI`.

## 8. Packing

`create_packing_order()` refuses without an approved PDI. Packages are generated from
`units_per_package`, each with a label code and a QR payload that resolves back to the
Production ID. `complete_packing()` refuses while any package is still `PENDING`.

## 9. Dispatch release rules

`release_check(production_order)` returns every unmet condition:

1. Production is complete (every non-PDI routing step `COMPLETED`)
2. Final inspection passed (a `FINAL`/`PDI` inspection, or a passed PDI inspection)
3. PDI approved
4. Packing completed

`create_dispatch_order()` raises unless the list is empty. An authorised user may pass
`allow_override=True` with an `override_reason`; the override is audited.

Shipment states: `PLANNED → LOADED → IN_TRANSIT → DELIVERED`, plus `DELAYED` and
`CANCELLED`. Reaching `IN_TRANSIT` or `DELIVERED` decrements finished-goods allocation
and moves the production order to `DISPATCHED`.

## 10. Document control

`DRAFT → PENDING → APPROVED → (OBSOLETE)`, with `REJECTED` and `RETURNED` as loops.
Operators only ever see documents that are `APPROVED`, active and whose effective date
has passed (`DocumentQuerySet.visible_to_operators()`). Publishing a new revision
archives the old one and returns the document to `DRAFT`, so it disappears from the
operator's view until re-approved.

## 11. Rejections

A rejection must cite an approved `RejectionReason`. An unknown code raises
*"'X' is not an approved rejection reason. Select a reason from the master list."*

## 12. Notifications

`PRODUCTION_ORDER_CREATED`, `PRODUCTION_STARTED`, `INSPECTION_FAILED` (e-mail too),
`NCR_CREATED`, `NCR_ASSIGNED`, `MAINTENANCE_DUE`, `MACHINE_BREAKDOWN`, `LOW_STOCK`,
`PDI_PENDING`, `DISPATCH_DELAYED`, `DOCUMENT_APPROVAL_REQUIRED`.

## 13. What gets audited

Production order created/updated, process started/completed, counts submitted,
inspections submitted, defects recorded, NCR created/closed, rework and rejection
created/approved, document submitted/approved/rejected/revised, user created/updated,
role changed, password reset, machine and maintenance changes, PDI created/inspected/
approved/rejected, packing completed, dispatch created and status changes, quality gate
overrides, report exports, login, logout and failed login.

Each entry stores timestamp, user, role, IP, action, module, object type/id/label,
Production ID, old value, new value and reason.
