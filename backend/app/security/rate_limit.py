"""Process-local sliding-window limits for the single-instance demo."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import math
from threading import Lock
from time import monotonic

from fastapi import Depends, HTTPException, Request

from app.security.auth import AuthenticatedPrincipal, require_authenticated_user


@dataclass
class _RateLimitBucket:
    window_seconds: int
    requests: deque[float] = field(default_factory=deque)


class InMemoryRateLimiter:
    """Limits are local to this process and reset when it restarts."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._buckets: dict[tuple[str, str], _RateLimitBucket] = {}
        self._lock = Lock()
        self._last_cleanup = self._clock() - 60

    def enforce(
        self,
        bucket_name: str,
        identity: str,
        *,
        limit: int,
        window_seconds: int,
        detail: str,
    ) -> None:
        if limit < 1 or window_seconds < 1:
            raise ValueError("Rate limits require positive limits and windows.")

        now = self._clock()
        key = (bucket_name, identity)
        with self._lock:
            if now - self._last_cleanup >= 60:
                self._remove_expired_buckets(now)
                self._last_cleanup = now

            bucket = self._buckets.get(key)
            if bucket is None or bucket.window_seconds != window_seconds:
                bucket = _RateLimitBucket(window_seconds=window_seconds)
                self._buckets[key] = bucket

            cutoff = now - window_seconds
            while bucket.requests and bucket.requests[0] <= cutoff:
                bucket.requests.popleft()

            if len(bucket.requests) >= limit:
                retry_after = max(
                    1,
                    math.ceil(bucket.requests[0] + window_seconds - now),
                )
                raise HTTPException(
                    status_code=429,
                    detail=f"{detail} Retry after {retry_after} seconds.",
                    headers={"Retry-After": str(retry_after)},
                )

            bucket.requests.append(now)

    def _remove_expired_buckets(self, now: float) -> None:
        for key, bucket in list(self._buckets.items()):
            cutoff = now - bucket.window_seconds
            while bucket.requests and bucket.requests[0] <= cutoff:
                bucket.requests.popleft()
            if not bucket.requests:
                del self._buckets[key]


def get_request_client_ip(request: Request) -> str:
    """Use the ASGI client address; never trust forwarded headers here."""
    client = request.client
    if client is None or not client.host:
        return "unknown"
    return client.host


def authenticated_rate_limit(
    bucket_name: str,
    *,
    limit: int,
    window_seconds: int,
    detail: str,
) -> Callable[..., None]:
    def enforce_authenticated_limit(
        request: Request,
        principal: AuthenticatedPrincipal = Depends(require_authenticated_user),
    ) -> None:
        limiter: InMemoryRateLimiter = request.app.state.rate_limiter
        limiter.enforce(
            bucket_name,
            principal.token_id,
            limit=limit,
            window_seconds=window_seconds,
            detail=detail,
        )

    return enforce_authenticated_limit
