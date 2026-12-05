.PHONY: setup eval serve test load lint

setup:
	uv sync

eval:
	PYTHONPATH=hybrid50m uv run python eval/run_eval.py

serve:
	docker compose -f deploy/docker-compose.yml up --build

test:
	uv run pytest

load:
	k6 run loadtest/baseline.js

lint:
	uv run ruff check . && uv run black --check . && uv run mypy .
