include weights.env
WINDOW ?= 7d
BASELINE := $(or $(wildcard eval/baseline_ci.json),eval/onnx_fp32.json)

.PHONY: setup weights eval optimize gate serve test load lint drift-baseline drift

setup:
	uv sync

weights:
	uv run hf download adyaanahmed/Distil_50M_SLM --revision $(MODEL_REVISION) --local-dir weights
	uv run hf download Qwen/Qwen2.5-0.5B tokenizer.json --revision $(TOKENIZER_REVISION) --local-dir weights

eval:
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py

optimize:
	PYTHONPATH=hybrid50m:. uv run python optimize/export_onnx.py weights/student_chat.safetensors weights/model_fp32.onnx
	PYTHONPATH=hybrid50m:. uv run python optimize/quantize.py weights/model_fp32.onnx weights/model_int8.onnx
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py --onnx weights/model_fp32.onnx --out eval/onnx_fp32.json
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py --onnx weights/model_int8.onnx --out eval/onnx_int8.json

gate:
	PYTHONPATH=hybrid50m:. uv run python optimize/export_onnx.py weights/student_chat.safetensors weights/model_fp32.onnx
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py --onnx weights/model_fp32.onnx --out eval/ci.json
	uv run python eval/gate.py $(BASELINE) eval/ci.json

serve:
	docker compose -f deploy/docker-compose.yml up --build

test:
	uv run pytest

load:
	k6 run loadtest/ramp.js

lint:
	uv run ruff check . && uv run black --check . && uv run mypy .

drift-baseline:
	uv run python observability/drift.py baseline $(WINDOW)

drift:
	uv run python observability/drift.py check $(WINDOW)
