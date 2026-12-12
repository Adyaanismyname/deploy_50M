import json
import os
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from pydantic import BaseModel, Field

from app.batcher import BatchedEngine
from app.inference import MAX_CONTEXT, Engine
from app.security import RateLimiter, authenticate

MAX_BODY_BYTES = 16 * 1024

REQUESTS = Counter("http_requests_total", "HTTP requests", ["path", "status"])
IN_FLIGHT = Gauge("generate_in_flight", "Generations running now")
WAITING = Gauge("generate_waiting", "Requests waiting for a free slot")
QUEUE_WAIT_SECONDS = Histogram(
    "queue_wait_seconds",
    "Time spent waiting for a free slot",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2),
)
GEN_SECONDS = Histogram(
    "generate_seconds",
    "Time to finish a generation",
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
FIRST_TOKEN_SECONDS = Histogram(
    "generate_first_token_seconds",
    "Time to the first token",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)
NEW_TOKENS = Counter("generated_tokens_total", "Tokens generated")
REPLY_TOKENS = Histogram(
    "reply_tokens", "Reply length in tokens", buckets=(8, 16, 32, 64, 128, 256)
)
FINISHES = Counter(
    "generate_finished_total", "Finished generations by reason", ["reason"]
)
PROMPT_TOKENS = Histogram(
    "prompt_tokens", "Prompt length in tokens", buckets=(16, 32, 64, 128, 256, 512)
)


def log(event, **fields):
    print(
        json.dumps({"ts": round(time.time(), 3), "event": event, **fields}), flush=True
    )


@asynccontextmanager
async def lifespan(app):
    s = app.state
    s.api_keys = [k for k in os.environ.get("API_KEYS", "").split(",") if k]
    if not s.api_keys:
        raise RuntimeError("API_KEYS is not set")
    threads = int(os.environ.get("ORT_THREADS", "2"))
    s.limiter = RateLimiter(int(os.environ.get("RATE_LIMIT_PER_MIN", "60")))
    batching = os.environ.get("BATCHING", "1") == "1"
    workers = int(
        os.environ.get("WORKERS") or max(1, (os.cpu_count() or 1) // threads - 1)
    )
    max_batch = int(os.environ.get("MAX_BATCH", "16"))
    default_slots = (
        workers * max_batch if batching else max(1, (os.cpu_count() or 1) // threads)
    )
    slots = int(os.environ.get("MAX_CONCURRENT") or default_slots)
    s.sem = threading.BoundedSemaphore(slots)
    # waiters and running streams each hold a thread-pool thread, so their number is capped
    waiting = int(os.environ.get("MAX_WAITING") or (slots if batching else 4 * slots))
    s.waiting = threading.BoundedSemaphore(waiting)
    anyio.to_thread.current_default_thread_limiter().total_tokens = slots + waiting + 10
    s.queue_wait = float(os.environ.get("QUEUE_WAIT_S", "2"))
    s.timeout = float(os.environ.get("REQUEST_TIMEOUT_S", "30"))
    s.version = os.environ.get("MODEL_VERSION", "dev")
    model_dir = os.environ.get("MODEL_DIR", "weights")
    s.engine = (
        BatchedEngine(model_dir, threads, workers, max_batch)
        if batching
        else Engine(model_dir, threads)
    )
    for _ in s.engine.generate(
        s.engine.encode("hi"), 4, 0, 0, 1.0, time.monotonic() + 60
    ):
        pass
    s.ready = True
    log("ready", model_version=s.version)
    yield
    s.ready = False


app = FastAPI(title="distil-50m", lifespan=lifespan)
app.state.ready = False


@app.middleware("http")
async def request_middleware(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    request.state.request_id = rid
    t0 = time.perf_counter()
    length = request.headers.get("content-length", "0")
    # shortcut: trusts Content-Length, so a chunked body skips this check; the ingress body limit covers it
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        response = JSONResponse({"detail": "request body too large"}, status_code=413)
    else:
        response = await call_next(request)
    response.headers["x-request-id"] = rid
    route = request.scope.get("route")
    path = (
        route.path if route else "unmatched"
    )  # a fixed label set keeps scanners from creating metrics
    REQUESTS.labels(path, response.status_code).inc()
    log(
        "request",
        request_id=rid,
        model_version=getattr(request.app.state, "version", None),
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        latency_ms=round((time.perf_counter() - t0) * 1000, 1),
    )
    return response


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    max_new_tokens: int = Field(128, ge=1, le=256)
    temperature: float = Field(0.6, ge=0, le=2)
    top_k: int = Field(40, ge=0, le=1000)
    repetition_penalty: float = Field(1.15, ge=1, le=2)
    stream: bool = True


def run(s, rid, ids, max_new, req) -> Iterator[tuple[str, int, str | None]]:
    """Runs one generation and always gives the concurrency slot back."""
    IN_FLIGHT.inc()
    t0 = time.monotonic()
    n, reason, first = 0, "error", None
    try:
        gen = s.engine.generate(
            ids,
            max_new,
            req.temperature,
            req.top_k,
            req.repetition_penalty,
            t0 + s.timeout,
        )
        for text, n, done in gen:
            if first is None:
                first = time.monotonic() - t0
                FIRST_TOKEN_SECONDS.observe(first)
            reason = done or reason
            yield text, n, done
    finally:
        s.sem.release()
        IN_FLIGHT.dec()
        total = time.monotonic() - t0
        GEN_SECONDS.observe(total)
        NEW_TOKENS.inc(n)
        REPLY_TOKENS.observe(n)
        FINISHES.labels(reason).inc()
        # the prompt text is never logged, only its size
        log(
            "generate",
            request_id=rid,
            model_version=s.version,
            prompt_tokens=len(ids),
            new_tokens=n,
            finish_reason=reason,
            first_token_ms=None if first is None else round(first * 1000, 1),
            latency_ms=round(total * 1000, 1),
        )


def sse(pieces):
    for text, n, done in pieces:
        if text:
            yield f"data: {json.dumps({'text': text})}\n\n"
        if done:
            yield f"data: {json.dumps({'done': True, 'finish_reason': done, 'tokens': n})}\n\n"


@app.post("/v1/generate")
def generate(req: GenerateRequest, request: Request, _key: str = Depends(authenticate)):
    s = request.app.state
    if not s.ready:
        raise HTTPException(503, "model is not ready")
    ids = s.engine.encode(req.prompt)
    PROMPT_TOKENS.observe(len(ids))
    if len(ids) >= MAX_CONTEXT:
        raise HTTPException(
            422, f"prompt is {len(ids)} tokens, the limit is {MAX_CONTEXT - 1}"
        )
    busy = HTTPException(503, "server is busy", headers={"Retry-After": "1"})
    if not s.waiting.acquire(blocking=False):
        raise busy
    WAITING.inc()
    try:
        with QUEUE_WAIT_SECONDS.time():
            got_slot = s.sem.acquire(timeout=s.queue_wait)
    finally:
        WAITING.dec()
        s.waiting.release()
    if not got_slot:
        raise busy
    pieces = run(
        s,
        request.state.request_id,
        ids,
        min(req.max_new_tokens, MAX_CONTEXT - len(ids)),
        req,
    )
    if req.stream:
        return StreamingResponse(sse(pieces), media_type="text/event-stream")
    items = list(pieces)
    return {
        "text": "".join(t for t, _, _ in items),
        "finish_reason": items[-1][2],
        "tokens": items[-1][1],
    }


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready(request: Request):
    if not request.app.state.ready:
        raise HTTPException(503, "model is not ready")
    return {"status": "ready"}


@app.get("/version")
async def version(request: Request):
    return {
        "model": "Distil_50M_SLM",
        "version": getattr(request.app.state, "version", None),
    }


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
