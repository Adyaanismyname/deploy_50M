.PHONY: setup weights eval optimize serve test load lint

setup:
	uv sync

weights:
	uv run hf download adyaanahmed/Distil_50M_SLM --local-dir weights
	uv run hf download Qwen/Qwen2.5-0.5B tokenizer.json --local-dir weights

eval:
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py

optimize:
	PYTHONPATH=hybrid50m:. uv run python optimize/export_onnx.py weights/student_chat.safetensors weights/model_fp32.onnx
	PYTHONPATH=hybrid50m:. uv run python optimize/quantize.py weights/model_fp32.onnx weights/model_int8.onnx
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py --onnx weights/model_fp32.onnx --out eval/onnx_fp32.json
	PYTHONPATH=hybrid50m:. uv run python eval/run_eval.py --onnx weights/model_int8.onnx --out eval/onnx_int8.json

serve:
	docker compose -f deploy/docker-compose.yml up --build

test:
	uv run pytest

load:
	k6 run loadtest/baseline.js

lint:
	uv run ruff check . && uv run black --check . && uv run mypy .
