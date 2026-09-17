#!/usr/bin/env bash
set -e

if [ "${POSTGRES_HOST:-}" != "" ] && [ "${USE_SQLITE:-False}" != "True" ]; then
  echo "Waiting for PostgreSQL at ${POSTGRES_HOST}:${POSTGRES_PORT:-5432} ..."
  until nc -z "${POSTGRES_HOST}" "${POSTGRES_PORT:-5432}"; do sleep 1; done
  echo "PostgreSQL is up."
fi

python manage.py migrate --noinput
python manage.py collectstatic --noinput

exec "$@"
