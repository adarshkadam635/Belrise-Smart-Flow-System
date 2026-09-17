# Deployment — BUDVE SmartFlow

## 1. Topology

```
            ┌────────── nginx ──────────┐
Internet ─► │ TLS, static, media, proxy │
            └─────────────┬─────────────┘
                          ▼
                 gunicorn (web, 4 workers)
                          │
        ┌─────────────────┼──────────────────┐
        ▼                 ▼                  ▼
  PostgreSQL 16        Redis 7        object storage (S3)
                          ▲
              ┌───────────┴───────────┐
              │                       │
        celery worker            celery beat
```

`docker-compose.yml` provides all six services.

## 2. Environment

Copy `.env.example` to `.env` and set:

| Variable | Notes |
|---|---|
| `DJANGO_SECRET_KEY` | 50+ random characters — **never** reuse the example |
| `DJANGO_DEBUG` | `False` in production |
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` |
| `DJANGO_ALLOWED_HOSTS` | comma-separated hostnames |
| `CSRF_TRUSTED_ORIGINS` | full origins, e.g. `https://smartflow.belrise.com` |
| `POSTGRES_*` | database name, user, password, host, port |
| `USE_SQLITE` | leave `False`; `True` is only for an offline look |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Redis endpoints |
| `FILE_STORAGE_BACKEND` | `local` or `s3` |
| `AWS_*` | bucket, keys, region, endpoint (any S3-compatible service) |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL` | SMTP for notifications |
| `SESSION_COOKIE_AGE` | idle timeout in seconds (default 3600) |
| `MAX_UPLOAD_SIZE_MB` | default 25 |

Generate a key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

## 3. Docker

```bash
cp .env.example .env     # edit it
docker compose up --build -d
docker compose ps
docker compose logs -f web
```

`scripts/entrypoint.sh` waits for PostgreSQL, runs `migrate` and `collectstatic`, then
starts gunicorn. First-run data:

```bash
docker compose exec web python manage.py seed_demo      # demo plant
docker compose exec web python manage.py createsuperuser
```

For a clean production install, seed only the reference tables you need (roles,
processes, workflow transitions) and load your own master data rather than running
`seed_demo`.

## 4. Manual deployment

```bash
git clone <repo> && cd budve-smartflow
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # edit

python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py createsuperuser

gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 4 --timeout 120
```

ASGI (needed only if you enable WebSockets):

```bash
uvicorn config.asgi:application --host 0.0.0.0 --port 8000 --workers 4
```

systemd unit:

```ini
[Unit]
Description=BUDVE SmartFlow
After=network.target postgresql.service

[Service]
User=budve
WorkingDirectory=/opt/budve-smartflow
EnvironmentFile=/opt/budve-smartflow/.env
ExecStart=/opt/budve-smartflow/.venv/bin/gunicorn config.wsgi:application \
          --bind 127.0.0.1:8000 --workers 4 --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
```

## 5. Background tasks

```bash
celery -A config worker -l info
celery -A config beat   -l info
```

In development `CELERY_TASK_ALWAYS_EAGER=True` runs tasks inline, so Redis is optional.

## 6. nginx

`nginx/nginx.conf` proxies to gunicorn, serves `/static/` and `/media/`, allows 32 MB
uploads and sets security headers. Add TLS:

```nginx
listen 443 ssl http2;
ssl_certificate     /etc/letsencrypt/live/<host>/fullchain.pem;
ssl_certificate_key /etc/letsencrypt/live/<host>/privkey.pem;
```

## 7. Upgrades

```bash
git pull
docker compose build web worker
docker compose exec web python manage.py migrate --noinput
docker compose exec web python manage.py collectstatic --noinput
docker compose up -d web worker beat
```

Check `python manage.py showmigrations` first and take a database backup before any
migration that alters existing tables.

## 8. Backups

```bash
# database
docker compose exec -T db pg_dump -U budve budve_smartflow | gzip > backup-$(date +%F).sql.gz

# restore
gunzip -c backup-2026-09-17.sql.gz | docker compose exec -T db psql -U budve budve_smartflow

# media (local storage only)
docker run --rm -v budve-smartflow_media:/m -v "$PWD":/b alpine \
  tar czf /b/media-$(date +%F).tar.gz -C /m .
```

Keep daily backups for 30 days and monthly for 12 months, and rehearse a restore.
The audit trail is part of your compliance record — back it up with the same care.

## 9. Health checks

* `GET /healthz/` — JSON liveness probe (200 healthy, 503 degraded)
* Super Admin → Dashboard → **System Status** actively probes the database, file
  storage, barcode service, e-mail backend and audit store
* `docker compose ps` and the `db`/`redis` healthchecks

## 10. Scaling

| Symptom | Move |
|---|---|
| Slow page loads under load | add gunicorn workers (`2 × cores + 1`), then more `web` replicas behind nginx |
| Slow dashboards | the selectors are already aggregate queries; add a read replica, or cache `super_admin_dashboard()` for 30–60s |
| Slow exports | move `export_dispatch` to a Celery task and e-mail the file |
| Large media | switch to `FILE_STORAGE_BACKEND=s3` and serve through a CDN |
| Growing audit table | partition `audit_auditlog` by month and archive cold partitions |

## 11. Troubleshooting

| Symptom | Check |
|---|---|
| `relation does not exist` | migrations were not applied — run `migrate` |
| CSS missing in production | `collectstatic` did not run, or nginx is not serving `/static/` |
| 403 on every form | `CSRF_TRUSTED_ORIGINS` does not include the browser's origin |
| Users logged out constantly | `SESSION_COOKIE_AGE` too low, or Redis/session store unavailable |
| Uploads rejected | extension not in `ALLOWED_UPLOAD_EXTENSIONS`, or over `MAX_UPLOAD_SIZE_MB` |
| Dispatch refused | expected — call `GET /api/dispatch/release-check/` to see which rule is unmet |
