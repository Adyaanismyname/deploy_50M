import hmac
import threading
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request


class RateLimiter:
    """Sliding one-minute window per key. shortcut: counted per process, so N pods allow N times the limit; the ingress limit covers that."""

    def __init__(self, per_minute):
        self.per_minute = per_minute
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


def authenticate(request: Request, x_api_key: str | None = Header(None)):
    state = request.app.state
    given = (x_api_key or "").encode()
    key = next(
        (k for k in state.api_keys if hmac.compare_digest(k.encode(), given)), None
    )
    if key is None:
        raise HTTPException(401, "invalid API key")
    if not state.limiter.allow(key):
        raise HTTPException(429, "rate limit exceeded", headers={"Retry-After": "60"})
    return key
