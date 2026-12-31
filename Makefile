# `make help` lists everything.
.DEFAULT_GOAL := help
GITHUB_ID ?= 168807234
GITHUB_LOGIN ?= Soham-o

help: ## Show this list
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /|/' | column -t -s '|'

secrets: ## Create random secrets in ./secrets (existing ones stay)
	python3 tools/make_secrets.py

up: secrets ## Start the database, API and worker
	docker compose up -d --build --wait

admin: ## Make GITHUB_ID the first administrator
	docker compose run --rm migrate admin bootstrap --github-id $(GITHUB_ID) --login $(GITHUB_LOGIN)

setup: ## Apply config/setup.yaml and the policies
	docker compose run --rm -v ./config:/config:ro migrate admin setup /config/setup.yaml

messages: secrets ## Connect n8n to OP.see and Telegram, then start it (needs secrets/telegram_bot and secrets/telegram_chat)
	docker compose --profile automation stop n8n
	docker compose run --rm -T migrate admin machine-token > secrets/opsee_access.new && mv secrets/opsee_access.new secrets/opsee_access
	docker compose --profile automation run --rm n8n-setup
	docker compose --profile automation up -d n8n

monitoring: ## Start Grafana and Jaeger
	docker compose --profile monitoring up -d grafana jaeger

cluster: ## Create or repair the local cluster (GITOPS=path of opsee-gitops)
	infra/cluster/up.sh

traffic: ## Send requests to the demo services
	python3 tools/traffic.py

audit: ## Check the audit chain
	docker compose run --rm migrate verify-audit

backup: ## Write a checked backup into ./backups
	mkdir -p backups && docker compose exec -T postgres pg_dump -U opsee_owner --format=custom opsee > backups/opsee-$$(date -u +%Y%m%d-%H%M%S).dump

down: ## Stop everything; data stays
	docker compose --profile automation --profile monitoring down

check: ## Lint, types and tests (needs Python 3.12 and PostgreSQL)
	ruff format --check src tests && ruff check src tests && mypy && pytest --cov=opsee --cov-branch --cov-fail-under=80
	cd dashboard && npm test && npm run build

.PHONY: help secrets up admin setup messages monitoring cluster traffic audit backup down check
