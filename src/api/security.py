"""CORS configuration, security headers middleware, and single-process rate limiting."""

from __future__ import annotations

import os
import threading
import time
from collections import deque

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from src.config import AppSettings


def parse_cors_origins(raw_origins: str) -> list[str]:
    """Parse comma-separated CORS origins; reject wildcard '*'."""
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    if "*" in origins:
        raise RuntimeError(
            "Wildcard '*' is not permitted in RII_CORS_ORIGINS when credentialed requests are enabled."
        )
    return origins


def enforce_single_process_beta(settings: AppSettings) -> None:
    """Explicitly enforce single-process deployment when using in-memory rate limiting."""
    if not settings.rii_rate_limit_enabled:
        return
    if not settings.rii_single_process_beta:
        raise RuntimeError(
            "In-memory rate limiting requires RII_SINGLE_PROCESS_BETA=true. "
            "Configure a distributed rate limiter (e.g., Redis) before enabling multi-process mode."
        )
    env_concurrency = os.environ.get("WEB_CONCURRENCY") or os.environ.get("UVICORN_WORKERS")
    workers = settings.rii_web_concurrency
    if env_concurrency:
        try:
            workers = max(workers, int(env_concurrency))
        except ValueError:
            pass
    if workers > 1:
        raise RuntimeError(
            f"In-memory rate limiting only supports single-process beta deployment (workers={workers} > 1)."
        )


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter for single-process beta deployment."""

    def __init__(self, auth_per_minute: int = 15, default_per_minute: int = 120) -> None:
        self.auth_per_minute = max(1, auth_per_minute)
        self.default_per_minute = max(1, default_per_minute)
        self._window_seconds = 60.0
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def check(self, client_ip: str, path: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if path.startswith("/auth/") or path == "/discover":
            bucket = "auth"
            limit = self.auth_per_minute
        else:
            bucket = "default"
            limit = self.default_per_minute

        now = time.monotonic()
        cutoff = now - self._window_seconds
        key = (client_ip or "unknown", bucket)

        with self._lock:
            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(self._window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0


class SecurityHeadersAndRateLimitMiddleware(BaseHTTPMiddleware):
    """Applies defensive HTTP security headers and optional in-memory rate limiting."""

    def __init__(
        self,
        app,
        *,
        rate_limiter: InMemoryRateLimiter | None = None,
    ) -> None:
        super().__init__(app)
        self.rate_limiter = rate_limiter

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path
        if self.rate_limiter is not None and not path.startswith("/static/") and path != "/favicon.ico":
            client_ip = request.client.host if request.client else "unknown"
            allowed, retry_after = self.rate_limiter.check(client_ip, path)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please try again later."},
                    headers={"Retry-After": str(retry_after)},
                )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        path = request.url.path
        if path in ("/", "/app") or path.startswith("/static/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
            )
        else:
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if path.startswith("/auth/") or path.startswith("/users/"):
            response.headers["Cache-Control"] = "no-store"
        return response
