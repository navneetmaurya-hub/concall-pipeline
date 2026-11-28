"""Retry with exponential backoff and a per-exchange circuit breaker."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

import httpx

logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass
class CircuitBreaker:
    """Prevents one failing exchange from stalling or blocking the other."""

    name: str
    failure_threshold: int = 3
    recovery_seconds: float = 120.0
    _failures: int = 0
    _opened_at: float | None = None

    def allow_request(self) -> bool:
        if self._opened_at is None:
            return True
        elapsed = time.monotonic() - self._opened_at
        if elapsed >= self.recovery_seconds:
            # Half-open: allow one probe call to check if the exchange recovered.
            return True
        return False

    def record_success(self) -> None:
        if self._failures > 0 or self._opened_at is not None:
            logger.info("Circuit breaker [%s] closed after successful call.", self.name)
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.failure_threshold and self._opened_at is None:
            self._opened_at = time.monotonic()
            logger.warning(
                "Circuit breaker [%s] OPENED for %.0fs after %d consecutive failures.",
                self.name,
                self.recovery_seconds,
                self._failures,
            )

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if (time.monotonic() - self._opened_at) >= self.recovery_seconds:
            return "half_open"
        return "open"


def retry_with_backoff(
    fn: Callable[[], T],
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 15.0,
    label: str = "request",
) -> T:
    """Run fn with exponential backoff + jitter on transient network or 429/5xx errors."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            # Retry rate limits and server errors; surface 4xx client errors immediately.
            if status not in (429, 500, 502, 503, 504):
                raise
            last_exc = exc
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc

        if attempt == retries:
            break
        delay = min(max_delay, base_delay * (2**attempt)) + random.uniform(0.1, 0.7)
        logger.warning("%s failed (%s); retrying in %.2fs (attempt %d/%d)", label, last_exc, delay, attempt + 1, retries)
        time.sleep(delay)

    assert last_exc is not None
    raise last_exc
