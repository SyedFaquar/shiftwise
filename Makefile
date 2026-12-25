.PHONY: setup lint test simulate extract land load build export app

UV ?= uv
SQL_FILES := $(shell find . \( -path './.venv' -o -path './.git' -o -path './transform/target' -o -path './transform/dbt_packages' \) -prune -o -name '*.sql' -print)

setup:
	$(UV) sync

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	@if [ -n "$(SQL_FILES)" ]; then \
		echo "Linting SQL files with sqlfluff..."; \
		$(UV) run sqlfluff lint $(SQL_FILES); \
	else \
		echo "No SQL files found; skipping sqlfluff."; \
	fi

test:
	$(UV) run pytest

simulate:
	@echo "Phase 1 implements simulate: seeded product-data generation into Supabase and R2 landing."

extract:
	@echo "Phase 3 implements extract: public labor-market API pulls (BLS JOLTS, DOL, Indeed, Open States)."

land:
	@echo "Phase 2 implements land: append-only raw and quarantine writes to Cloudflare R2."

load:
	@echo "Phase 4 implements load: warehouse loads into Snowflake, then MotherDuck."

build:
	@echo "Phase 4 implements build: dbt staging and warehouse models."

export:
	@echo "Phase 6 implements export: mart extracts and regulatory report files."

app:
	@echo "Phase 7 implements app: Streamlit analytics application."
