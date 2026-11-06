# EnterpriseOne on Vercel

Live URL: https://enterpriseone-erp-qms-pms.vercel.app/

The Python 3.12 WSGI application uses production Django settings, Neon PostgreSQL
over TLS, and a private Vercel Blob store. Vercel collects and serves static assets.
SQLite and local media files are excluded from deployments. No demonstration users
or production records are copied from the developer database.

## Environment variables

Configure these for Production in Vercel:

| Variable | Value |
| --- | --- |
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` |
| `DJANGO_SECRET_KEY` | Random secret of at least 50 characters |
| `DATABASE_URL` | Neon PostgreSQL TLS connection URL, supplied by integration |
| `BLOB_READ_WRITE_TOKEN` | Private Blob store credential, supplied by integration |
| `DJANGO_ALLOWED_HOSTS` | Exact production hostname; add custom domains explicitly |
| `CSRF_TRUSTED_ORIGINS` | Exact HTTPS production origin |
| `DJANGO_DEBUG` | `False` |
| `USE_SQLITE` | `False` |
| `SECURE_SSL_REDIRECT` | `True` |
| `OPERATOR_EXIT_CODE` | Unique six-digit supervisor code, never `123456` |
| `MAX_UPLOAD_SIZE_MB` | `4`, leaving room below Vercel's request payload limit |

Private file URLs expire after five minutes. Reload a document page to renew its
link. Only the signed download endpoint permits same-origin embedding; other
production pages deny framing. Downloads never expose the Blob credential.
Login attempts are limited through the shared database: ten failures per account
or thirty per IP address in fifteen minutes. Production does not display seed
credentials. Store administrator credentials privately and create additional users
through the administrative portal.

## Release

1. Install `requirements-dev.txt` with Python 3.12.
2. Run `pytest -q` and `python manage.py makemigrations --check --dry-run --settings=config.settings.test`.
3. Load the production environment into a trusted shell. Do not commit pulled env files.
4. Run `python manage.py check --deploy --settings=config.settings.prod`.
5. Apply migrations once with `python manage.py migrate --settings=config.settings.prod`.
   Migrations never run at request startup or automatically during preview builds.
6. Deploy with `vercel deploy --prod` and check `/healthz/`, both login screens,
   authenticated dashboard access, and a document upload/download.

For a new database, create the initial administrator using Django's interactive
`createsuperuser` command after migrations. Never run `seed_demo` against production.
Keep Preview environments isolated from production data with their own database,
storage credentials, secret key, allowed hosts and trusted origins.

## Operations and limits

The initial services use the account's free Neon plan and Vercel's existing plan.
Review capacity and usage in each provider before onboarding a production workload.
Configure and verify backup retention and recovery procedures with Neon; the free
plan's limits do not substitute for an organizational backup policy. SMTP delivery
requires your own email provider environment variables. Background queue workers
and cross-instance WebSocket notifications require separately provisioned services;
the deployed portal uses standard HTTP and database-backed in-app notifications.
Business master data starts empty and must be entered by the administrator.

Secrets, local access notes, media and database files are ignored by Git. GitHub
Actions runs checks and regression tests on pushes and pull requests.
