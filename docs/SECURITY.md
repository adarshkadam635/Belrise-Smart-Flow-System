# Security — BUDVE SmartFlow

## 1. Authentication

* Users authenticate with their **Employee ID** (`USERNAME_FIELD = employee_id`), the
  same ID printed on the shop-floor badge (`OP-BND-001`).
* Passwords use Django's PBKDF2-SHA256 hasher. Validators enforce a minimum of 8
  characters, reject common and numeric-only passwords, and reject passwords similar to
  the user's own attributes.
* `must_change_password` and `last_password_change` support a rotation policy;
  `create_user()` sets `must_change_password=True` by default.
* Sessions idle out after `SESSION_COOKIE_AGE` (default 3600s), enforced by
  `apps.core.middleware.SessionTimeoutMiddleware`.
* Successful and failed attempts are written to `accounts_loginaudit` with IP and user
  agent, and to the audit trail.

**There is no hardcoded frontend authentication anywhere in the application.**

## 2. Authorisation

Two layers, both server-side:

* `apps/core/permissions.py` — `role_required`, `process_required`, `is_super_admin`,
  `accessible_processes`, `can_access_process` for the portal.
* `apps/api/permissions.py` — `IsSuperAdmin`, `IsMasterDataMaintainer`,
  `BlocksOperators`, `ProcessScoped` for the REST API.

### Role matrix

| Role | Super Admin portal | Master data | Process workspaces | PDI portal | Operator | Audit | Users |
|---|---|---|---|---|---|---|---|
| Super Admin | full | write | all | yes | yes | read | manage |
| Master Data Admin | read | **write** | all (read) | read | – | – | – |
| Bending / Pressing / Welding / Painting Sub Admin | – | read | **own process only** | – | – | – | – |
| PDI & Dispatch Sub Admin | – | read | – | **full** | – | – | – |
| Quality User | quality areas | read | all (read) | quality | – | – | – |
| Maintenance User | maintenance | read | all (read) | – | – | – | – |
| Management User | reports | read | all (read) | read | – | – | – |
| Machine User / Operator | **blocked** | – | **blocked** | – | **yes** | – | – |

Verified by tests:

* `test_operator_cannot_open_the_super_admin_dashboard` → 403
* `test_operator_cannot_open_hr_and_access` → 403
* `test_operator_cannot_open_the_audit_trail` → 403
* `test_bending_sub_admin_cannot_open_the_welding_workspace` → 403
* `test_bending_sub_admin_cannot_read_welding_production_records` → 403
* `test_sub_admin_only_sees_its_own_machines` (API queryset scoping)
* `test_master_data_is_read_only_for_a_sub_admin` → 403
* `test_operator_cannot_browse_a_restricted_document_category` → 403

## 3. Web hardening

Always on:

* CSRF protection on every form and HTMX request (`hx-headers` carries the token).
* `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`,
  `Referrer-Policy: same-origin`, XSS filter.
* Django templates auto-escape; `mark_safe` is used only for the inline SVG icon set
  and status badges built from server-controlled values.
* ORM parameterisation everywhere — no raw SQL in application code.

Production settings (`config/settings/prod.py`) add:

* `SECURE_SSL_REDIRECT`, HSTS for one year with `includeSubDomains` and preload
* `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY`
* `SECURE_PROXY_SSL_HEADER` for deployments behind nginx or a load balancer
* `DEBUG=False`, so stack traces never reach a browser — errors render the branded
  403/404/500 pages and the API returns a structured error

## 4. File uploads

`apps/documents/validators.py` runs on every upload:

* Extension allow-list — `.pdf .png .jpg .jpeg .gif .webp .xls .xlsx .csv .doc .docx
  .txt .dwg .dxf` (configurable via `ALLOWED_UPLOAD_EXTENSIONS`)
* Maximum size `MAX_UPLOAD_SIZE_MB` (default 25 MB), also applied to
  `DATA_UPLOAD_MAX_MEMORY_SIZE` and `FILE_UPLOAD_MAX_MEMORY_SIZE`
* Uploads are stored outside the database (filesystem or S3-compatible object storage);
  the database keeps only metadata
* Uploaded files are never executed or included as templates

## 5. Rate limiting

DRF throttling: 2000 requests/hour per authenticated user, 60/hour anonymous
(`DEFAULT_THROTTLE_RATES`). Put a WAF or nginx `limit_req` in front for
internet-exposed deployments.

## 6. Audit

`audit_auditlog` is append-only — the Django admin blocks add, change and delete, and
nothing in the application updates a row. Each entry records timestamp, user, role, IP,
action, module, object type/id/label, Production ID, old value, new value and reason.

Every quality-gate and dispatch-release override is audited with the blocking reasons
and the justification the user typed.

## 7. Before going live

- [ ] Generate a fresh 50+ character `DJANGO_SECRET_KEY`
- [ ] `DJANGO_DEBUG=False`, `DJANGO_SETTINGS_MODULE=config.settings.prod`
- [ ] Set `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to the real hostnames
- [ ] Rotate every seeded password; delete unused seed accounts
- [ ] Use a dedicated PostgreSQL role with only the privileges the app needs
- [ ] Terminate TLS at nginx or the load balancer; keep `SECURE_SSL_REDIRECT=True`
- [ ] Point `FILE_STORAGE_BACKEND=s3` at a private bucket with server-side encryption
- [ ] Configure a real `EMAIL_BACKEND` for notifications
- [ ] Schedule database and media backups, and test a restore
- [ ] Ship application logs to your SIEM; alert on repeated `LOGIN_FAILED` and on
      `OVERRIDE` audit entries
- [ ] Review `Role.permissions` against your own separation-of-duties policy

## 8. Reporting a vulnerability

Send details to your Belrise IT security contact. Do not open a public issue.
