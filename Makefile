.PHONY: setup lint test simulate extract publish-landing land load build export file-report publish-app-data app

UV ?= uv
SQL_FILES := $(shell find . \( -path './.venv' -o -path './.git' -o -path './transform' -o -path './transform/target' -o -path './transform/dbt_packages' \) -prune -o -name '*.sql' -print)
DBT_SQL_FILES := $(shell find transform/models transform/macros -name '*.sql' 2>/dev/null)
PYTHONPATH_VALUE := simulator:pipeline:.:app
SHIFTWISE_DUCKDB_PATH ?= $(abspath transform/dev.duckdb)
export SHIFTWISE_DUCKDB_PATH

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
	@if [ -n "$(DBT_SQL_FILES)" ]; then \
		echo "Linting dbt SQL files with sqlfluff..."; \
		cd transform && DBT_PROFILES_DIR=. $(UV) run dbt deps --project-dir . --profiles-dir . && DBT_PROFILES_DIR=. $(UV) run sqlfluff lint models macros; \
	fi

test:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run pytest

simulate:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_sim

extract:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline extract

publish-landing:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline publish-landing --source $${SOURCE:-landing_clean}

land:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline land

load:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline load

build:
	cd transform && DBT_PROFILES_DIR=. $(UV) run dbt deps --project-dir . --profiles-dir .
	cd transform && DBT_PROFILES_DIR=. $(UV) run dbt build --project-dir . --profiles-dir . --target $${DBT_TARGET:-dev}
	cd transform && DBT_PROFILES_DIR=. $(UV) run dbt source freshness --project-dir . --profiles-dir . --target $${DBT_TARGET:-dev}

export:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline export

file-report:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline file-report --run-id $${RUN_ID:?RUN_ID is required}

publish-app-data:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run python -m shiftwise_pipeline publish-app-data

app:
	PYTHONPATH=$(PYTHONPATH_VALUE) $(UV) run streamlit run app/streamlit_app.py
