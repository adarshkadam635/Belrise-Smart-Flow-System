[Live application — EnterpriseOne](https://enterpriseone-erp-qms-pms.vercel.app/)

# EnterpriseOne

**Enterprise Resource Planning + QMS + PMS**

## Production administrator login

- Login: https://enterpriseone-erp-qms-pms.vercel.app/login/
- User ID: `ADMIN-001`
- Password: `REDACTED`

These credentials grant administrator access to the live application.


Production runs on Vercel with Neon PostgreSQL and private Vercel Blob uploads.
See [Vercel deployment](docs/VERCEL.md) for configuration and release instructions.

A production-ready Django/PostgreSQL MES/QMS for Belrise Industries. It replaces the
browser-`localStorage` prototype with a real backend: every
production, quality, inventory, PDI and dispatch decision is validated and stored
server-side, and every critical change is written to an immutable audit trail.

---

## Contents

| Document | What it covers |
|---|---|
| `README.md` | Install, run, seed, test, project layout |
| `docs/ARCHITECTURE.md` | Layering, apps, request lifecycle, design decisions |
| `docs/DATABASE.md` | Entity model, traceability chain, indexes |
| `docs/API.md` | REST endpoints, auth, pagination, error format |
| `docs/WORKFLOW.md` | State machine, quality gates, approval chains, overrides |
| `docs/SECURITY.md` | RBAC matrix, hardening checklist, upload rules |
| `docs/DEPLOYMENT.md` | Docker, environment, migrations, backups, scaling |

---

## How to run locally

Use this flow when Docker/PostgreSQL is not running. The repository includes a
SQLite database file (`db.sqlite3`), and the local configuration is already set up
for it.

### 1) Open a terminal in the project root

```powershell
cd C:\path\to\budve-smartflow
```

### 2) Create and activate a virtual environment (optional but recommended)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3) Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

### 4) Run the app

```powershell
python manage.py check
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 0.0.0.0:8000
```

Then open:

- <http://127.0.0.1:8000/>
- Login page: <http://127.0.0.1:8000/login/>
- Operator login: <http://127.0.0.1:8000/operator/login/>

The seeded password for demo accounts is `Belrise@2026`.

### Reset the local database

If you want a clean local database, stop the server, delete `db.sqlite3`, then run:

```powershell
python manage.py migrate
python manage.py seed_demo
```

## Quick start (Docker)

```bash
cp .env.example .env            # then edit DJANGO_SECRET_KEY and the DB password
docker compose up --build -d

docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_demo
docker compose exec web python manage.py createsuperuser   # optional
```

Open <http://localhost:8000/> (or <http://localhost/> through nginx).

Docker Compose overrides `USE_SQLITE` and uses the `db` PostgreSQL service even
though the local `.env` is configured for SQLite. Do not run local `python manage.py`
commands against the Docker environment; use `docker compose exec web ...` instead.

`make install migrate seed run test lint build` wrap the local commands.

---

## Seed users

`python manage.py seed_demo` creates the demonstration plant and these accounts.
**Password for every account: `Belrise@2026`.** They are development credentials —
rotate them before any production deployment (see `docs/SECURITY.md`).

| Role | User ID | Lands on |
|---|---|---|
| Super Admin | `SA-001` | `/admin-portal/` |
| Master Data Admin | `MD-001` | `/admin-portal/master-data/products/` |
| Bending Sub Admin | `BS-001` | `/workspace/bending/` |
| Pressing Sub Admin | `PS-001` | `/workspace/pressing/` |
| Welding Sub Admin | `WS-001` | `/workspace/welding/` |
| Painting Sub Admin | `PT-001` | `/workspace/painting/` |
| PDI & Dispatch Sub Admin | `PD-001` | `/pdi/` |
| Quality User | `QA-001` | `/admin-portal/quality/inspections/` |
| Maintenance User | `MT-001` | `/admin-portal/maintenance/` |
| Management User | `MG-001` | `/admin-portal/reports/` |
| Machine User / Operator (Rahul Sharma) | `OP-BND-001` | `/operator/` |

Operators sign in at **`/operator/login/`**; everyone else at **`/login/`**.

> The seeded figures are illustrative sample data for the prototype. They are **not**
> Belrise Industries' historical production records.

---

## What is in the box

### Portals

* **Super Admin** — Dashboard, Master Data, Production, Quality, Inventory,
  PDI & Dispatch, Document Control, Maintenance, HR & Access, Reports & Analytics,
  Workflow Engine, Audit & Compliance, System Settings.
* **Process Sub Admin** — an independent workspace per process
  (Bending, Pressing, Welding, Painting), each with its own dashboard, master data,
  production queue, count entry, quality screens, defect catalogue, NCR, rework /
  rejection, documents, maintenance, machine status, reports and profile.
  Painting adds Paint / Chemicals and paint-consumption tracking; Welding adds
  multi-stage execution and weld defects.
* **PDI & Dispatch Sub Admin** — finished goods, PDI orders, inspection, the
  four-step approval chain, packing with barcode/QR label generation, dispatch
  planning, shipment tracking, dispatch history, documents, final quality and reports.
* **Operator** — mobile-first: login → dashboard → scan Production ID →
  product/assembly → components → operation → process details + drawing →
  checksheet → production counter → success. Navigation is limited to Home,
  Drawing, PFD, PFMEA, Control Plan and Packing Standard.

### Rules that are enforced by the server, not the browser

| Rule | Where |
|---|---|
| `Input = Good + Rework + Reject + Pending` | `ProductionCount.clean()` + `production.services.submit_production_count` |
| Routing sequence (no step starts before its predecessors finish) | `production.services.start_process` |
| Quality gate (failed inspection, open NCR, incomplete stage, no good qty) | `production.services.quality_gate` |
| Welding stage order | `production.services.complete_stage` |
| Checksheet PASS/FAIL recomputed from the tolerance master | `quality.models.InspectionResult.save` |
| Rejection needs an approved reason | `quality.services.create_rejection` |
| PDI approval needs a passed inspection | `pdi.services.approve_pdi` |
| Packing needs an approved PDI | `pdi.services.create_packing_order` |
| Dispatch needs production complete + final inspection + PDI approved + packing complete | `dispatch.services.release_check` |
| Operators only see approved, effective document revisions | `documents.models.DocumentQuerySet.visible_to_operators` |
| Every gate override records who, why and when | `workflow.services.record_override` |

### Traceability

One Production ID (`PROD-2026-00125`) carries through creation → Bending → Pressing →
Welding → Painting → PDI → Packing → Dispatch. `production.services.genealogy()` and
`GET /api/production-orders/<production_id>/genealogy/` return the complete chain.

---

## Project layout

```
budve-smartflow/
├── config/                  settings (base/dev/prod/test), urls, wsgi, asgi, celery
├── apps/
│   ├── core/                base models, constants, RBAC helpers, barcode/QR, utils
│   ├── accounts/            User (Employee ID login), Role, RoleAssignment, profiles
│   ├── organizations/       Organization → Plant → Department → Shift
│   ├── master_data/         products, components, machines, processes, operations,
│   │                        BOM, routing, quality parameters, defect types, standards
│   ├── production/          Production ID backbone, processes, stages, counts, history
│   ├── quality/             inspections, defects, NCR, rework, rejection, CAPA
│   ├── inventory/           raw materials, batches, movements, finished goods
│   ├── documents/           document control, revisions, approvals
│   ├── maintenance/         preventive / breakdown / corrective + downtime
│   ├── pdi/                 PDI orders, inspection, approval chain, packing
│   ├── dispatch/            dispatch orders, shipments, history
│   ├── workflow/            configurable transitions, approvals, gate overrides
│   ├── audit/               immutable audit log + request context middleware
│   ├── notifications/       in-app + e-mail notification centre
│   ├── reporting/           every dashboard/report selector (all DB-driven)
│   ├── api/                 DRF serializers, viewsets, permissions, error handler
│   └── portal/              server-rendered views, navigation, exports
├── templates/               base shell, partials, superadmin/, workspace/, pdi/, operator/
├── static/                  budve.css design system, budve.js, vendored htmx/Chart.js/qr
├── tests/                   133 tests: permissions, production, quality, PDI, API, smoke
├── docs/                    ARCHITECTURE, DATABASE, API, WORKFLOW, SECURITY, DEPLOYMENT
├── docker-compose.yml       web, db (PostgreSQL 16), redis, worker, beat, nginx
└── Makefile
```

Business logic lives in `services.py` modules and read logic in
`reporting/selectors.py`. Views and serializers stay thin — they translate HTTP into
service calls and back.

---

## Commands

```bash
make install        # pip install -r requirements-dev.txt
make migrate        # python manage.py migrate
make seed           # python manage.py seed_demo      (add --reset to wipe transactions)
make run            # python manage.py runserver 0.0.0.0:8000
make test           # 133 tests against SQLite, in ~10s
make lint           # ruff + black --check
make build          # collectstatic
make superuser      # createsuperuser
make docker-up      # docker compose up --build -d
```

Run one test module:

```bash
DJANGO_SETTINGS_MODULE=config.settings.test python manage.py test tests.test_production -v 2
```

---

## Front end

Django templates + **HTMX**, with a hand-written enterprise CSS system
(`static/css/budve.css`) that reproduces the reference design: dark navy sidebar,
green primary actions, white cards, compact tables, status badges and KPI tiles.
Charts are **Chart.js**; QR scanning uses **html5-qrcode**. All three libraries are
vendored under `static/vendor/`, so the shop floor works with no CDN access.

No build step is required. `python manage.py collectstatic` is the only asset task.
Brand assets are `static/img/logo.png` and `static/img/Nav.jpg`; the shared product
name is **BELRISE SMART FLOW**.

---

## Known gaps and next steps

* **Product / component images and document files are not bundled.** The models,
  upload validation, preview and versioning are all in place — upload the real
  drawings and part photos through Document Control and Master Data.
* **Excel import** (`openpyxl` is installed and the spec calls for validated imports
  of products, BOM, routing and quality parameters) is not yet wired to a UI.
* **WebSockets** are scaffolded (`apps/portal/consumers.py`, Channels in
  `requirements.txt`, an `ASGI` app that degrades gracefully) but no screen depends on
  them; the portal works entirely over plain HTTP.
* **Reference data conflict.** The Sub Admin screenshots show `PROD-2026-00125` as
  *MS Cabinet Frame*, while the written specification (sections 9, 59 and 67) and the
  operator screenshots show it as *CABIN TILT HANDLE ASSY* (`IA343874`). The seed
  follows the written specification; MS Cabinet Frame is seeded on
  `PROD-2026-00118/00120/00128`. Change `_production()` in
  `apps/core/management/commands/seed_demo.py` if you want the other mapping.
