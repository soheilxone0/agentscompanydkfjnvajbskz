.PHONY: install run test lint docker openagents backup clean

install:
	pip install -r requirements-dev.txt

run:
	python -m ai_company.server

test:
	python -m pytest tests -q

demo:
	python scripts/demo_company.py

docker:
	docker compose up --build

openagents:
	python -m ai_company.runtime.openagents_bridge --install ./openagents_workspace --overwrite
	@echo "now run: openagents --no-banner network start ./openagents_workspace"

backup:
	python -c "from ai_company.runtime.company_service import get_service; print(get_service().backup())"

clean:
	rm -rf data/company.db data/company.db-wal data/company.db-shm .pytest_cache
	find . -name __pycache__ -type d -exec rm -rf {} +
