import json
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from app.inference import sample

KEY = {"x-api-key": "k1"}


class StubEngine:
    def __init__(self, *args):
        pass

    def encode(self, query):
        return list(range(len(query.split())))

    def generate(
        self, ids, max_new, temperature, top_k, repetition_penalty, deadline, seed=None
    ):
        n = min(max_new, 3)
        for i in range(n - 1):
            yield "ab", i + 1, None
        yield "ab", n, "stop"


@pytest.fixture
def make_client(monkeypatch):
    monkeypatch.setattr(main, "Engine", StubEngine)
    monkeypatch.setattr(main, "BatchedEngine", StubEngine)
    monkeypatch.setenv("API_KEYS", "k1,k2")

    def make(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, str(v))
        return TestClient(main.app)

    return make


def events(response):
    return [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def test_stream(make_client):
    with make_client() as c:
        r = c.post("/v1/generate", json={"prompt": "hello there"}, headers=KEY)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        ev = events(r)
        assert "".join(e.get("text", "") for e in ev) == "ababab"
        assert ev[-1] == {"done": True, "finish_reason": "stop", "tokens": 3}


def test_json_response_and_request_id(make_client):
    with make_client() as c:
        r = c.post(
            "/v1/generate",
            json={"prompt": "hi", "stream": False},
            headers={**KEY, "x-request-id": "abc"},
        )
        assert r.json() == {"text": "ababab", "finish_reason": "stop", "tokens": 3}
        assert r.headers["x-request-id"] == "abc"


def test_probes_and_metrics(make_client):
    with make_client(MODEL_VERSION="v9") as c:
        assert c.get("/health").json() == {"status": "ok"}
        assert c.get("/ready").status_code == 200
        assert c.get("/version").json()["version"] == "v9"
        c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY)
        m = c.get("/metrics").text
        assert "generate_seconds_count" in m
        assert 'reply_tokens_bucket{le="8.0"}' in m
        assert 'generate_finished_total{reason="stop"}' in m


def test_not_ready_before_model_loads():
    assert TestClient(main.app).get("/ready").status_code == 503


def test_startup_needs_api_keys(monkeypatch):
    monkeypatch.setattr(main, "Engine", StubEngine)
    monkeypatch.setattr(main, "BatchedEngine", StubEngine)
    monkeypatch.delenv("API_KEYS", raising=False)
    with pytest.raises(RuntimeError), TestClient(main.app):
        pass


@pytest.mark.parametrize("headers", [{}, {"x-api-key": "wrong"}])
def test_auth_rejects_before_validation(make_client, headers):
    with make_client() as c:
        assert (
            c.post("/v1/generate", json={"prompt": ""}, headers=headers).status_code
            == 401
        )


@pytest.mark.parametrize(
    "body",
    [
        {"prompt": ""},
        {"prompt": "x" * 2001},
        {"prompt": "hi", "max_new_tokens": 0},
        {"prompt": "hi", "max_new_tokens": 257},
        {"prompt": "hi", "temperature": 3},
        {"prompt": "hi", "repetition_penalty": 0.5},
        {"prompt": "hi", "top_k": -1},
    ],
)
def test_validation(make_client, body):
    with make_client() as c:
        assert c.post("/v1/generate", json=body, headers=KEY).status_code == 422


def test_prompt_longer_than_context(make_client):
    with make_client() as c:
        r = c.post("/v1/generate", json={"prompt": "a " * 600}, headers=KEY)
        assert r.status_code == 422 and "tokens" in r.json()["detail"]


def test_body_too_large(make_client):
    with make_client() as c:
        assert (
            c.post(
                "/v1/generate", json={"prompt": "a" * 20000}, headers=KEY
            ).status_code
            == 413
        )


def test_rate_limit_is_per_key(make_client):
    with make_client(RATE_LIMIT_PER_MIN=2) as c:
        codes = [
            c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY).status_code
            for _ in range(3)
        ]
        assert codes == [200, 200, 429]
        assert (
            c.post(
                "/v1/generate", json={"prompt": "hi"}, headers={"x-api-key": "k2"}
            ).status_code
            == 200
        )


def test_overload_returns_503_after_the_wait_and_recovers(make_client):
    with make_client(MAX_CONCURRENT=1, QUEUE_WAIT_S=0.2) as c:
        c.app.state.sem.acquire()
        start = time.monotonic()
        r = c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY)
        assert r.status_code == 503 and r.headers["retry-after"] == "1"
        assert time.monotonic() - start >= 0.2
        c.app.state.sem.release()
        for _ in range(2):  # the slot is given back after each request
            assert (
                c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY).status_code
                == 200
            )


def test_request_waits_for_a_free_slot(make_client):
    with make_client(MAX_CONCURRENT=1, QUEUE_WAIT_S=5) as c:
        c.app.state.sem.acquire()
        threading.Timer(0.3, c.app.state.sem.release).start()
        r = c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY)
        assert r.status_code == 200


def test_too_many_waiters_are_rejected_at_once(make_client):
    with make_client(MAX_CONCURRENT=1, MAX_WAITING=0, QUEUE_WAIT_S=5) as c:
        c.app.state.sem.acquire()
        start = time.monotonic()
        assert (
            c.post("/v1/generate", json={"prompt": "hi"}, headers=KEY).status_code
            == 503
        )
        assert time.monotonic() - start < 1
        assert c.get("/health").status_code == 200


def test_sampling():
    rng = np.random.default_rng(0)
    logits = np.array([1.0, 3.0, 2.0, 0.5])
    assert sample(logits, np.array([0]), 0, 0, 1.0, rng) == 1
    assert all(sample(logits, np.array([0]), 1.0, 1, 1.0, rng) == 1 for _ in range(20))
    assert (
        sample(logits, np.array([1]), 0, 0, 2.0, rng) == 2
    )  # the repeated token is pushed down
    picks = {sample(logits, np.array([0]), 1.0, 0, 1.0, rng) for _ in range(200)}
    assert picks == {0, 1, 2, 3}
