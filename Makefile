.DEFAULT_GOAL := up

COMPOSE := docker compose
API_URL := http://localhost:8080
WEB_URL := http://loc	alhost:5173

.PHONY: up down stop restart rebuild status check logs test smoke help

up:
	$(COMPOSE) up -d --wait --wait-timeout 180
	$(MAKE) --no-print-directory status check
	@echo "FinLex Graph: $(WEB_URL)"

down:
	$(COMPOSE) down

stop:
	$(COMPOSE) stop

restart:
	$(COMPOSE) restart
	$(MAKE) --no-print-directory check

rebuild:
	$(COMPOSE) up -d --build --no-deps --force-recreate api web
	$(MAKE) --no-print-directory check

status:
	$(COMPOSE) ps

check:
	curl -fsS --retry 10 --retry-connrefused --retry-delay 2 --max-time 10 $(API_URL)/readyz
	@echo

logs:
	$(COMPOSE) logs -f --tail=100 $(SERVICE)

test:
	python3 -m unittest discover -s scripts/tests -v
	$(COMPOSE) exec -T web npm run build

.PHONY: rebuild-web

rebuild-web:
	docker compose up -d --build --no-deps --force-recreate web

smoke:
	python3 scripts/smoke-thematic.py
	python3 scripts/smoke-history.py
	python3 scripts/smoke-release.py

help:
	@echo "make up       - Start application"
	@echo "make down     - Remove containers, preserve data"
	@echo "make stop     - Stop containers"
	@echo "make restart  - Restart services"
	@echo "make rebuild  - Rebuild backend and frontend"
	@echo "make status   - Show container status"
	@echo "make check    - Check service connectivity"
	@echo "make logs     - Show logs"
	@echo "make test     - Run unit tests and frontend build"
	@echo "make smoke    - Run integration checks"