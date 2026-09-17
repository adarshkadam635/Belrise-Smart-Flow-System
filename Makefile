.PHONY: install migrate makemigrations seed run test lint build superuser shell docker-up docker-down

install:
	pip install -r requirements-dev.txt

makemigrations:
	python manage.py makemigrations

migrate:
	python manage.py migrate

seed:
	python manage.py seed_demo

superuser:
	python manage.py createsuperuser

run:
	python manage.py runserver 0.0.0.0:8000

test:
	DJANGO_SETTINGS_MODULE=config.settings.test python manage.py test apps -v 2

lint:
	ruff check apps config && black --check apps config

build:
	python manage.py collectstatic --noinput

shell:
	python manage.py shell

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down
