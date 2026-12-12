"""Source manager providing rate limiting, retries, robots.txt checks, and deduplication."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx

from src.config import PlatformConfig, ProjectConfig


def canonicalize_url(url: str) -> str:
    """Normalize URL scheme/host casing and strip fragments for deduplication."""
    parsed = urlparse(url.strip())
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            clean_path,
            parsed.params,
            parsed.query,
            "",
        )
    )


def content_sha256(text: str) -> str:
    """Compute SHA-256 hex digest for content deduplication."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


@dataclass
class PlatformMetrics:
    """Operational telemetry collected per platform during a discovery run."""

    requests_made: int = 0
    retries: int = 0
    errors: int = 0
    robots_blocked: int = 0
    deduplicated_urls: int = 0


@dataclass
class SourceManager:
    """Coordinates polite HTTP requests, rate limits, retries, robots.txt, and URL dedup."""

    config: ProjectConfig
    transport: httpx.BaseTransport | None = None
    timeout_seconds: float = 20.0
    max_retries: int = 3
    backoff_base_seconds: float = 0.5
    enforce_rate_limit: bool = True

    _last_request_ts: dict[str, float] = field(default_factory=dict, init=False)
    _robots_cache: dict[str, RobotFileParser | None] = field(default_factory=dict, init=False)
    _seen_urls: set[str] = field(default_factory=set, init=False)
    metrics: dict[str, PlatformMetrics] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        headers = {
            "User-Agent": self.config.settings.rii_user_agent,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        }
        client_kwargs: dict[str, object] = {
            "headers": headers,
            "timeout": self.timeout_seconds,
            "follow_redirects": True,
        }
        if self.transport is not None:
            client_kwargs["transport"] = self.transport
        self._client = httpx.Client(**client_kwargs)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "SourceManager":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def get_platform(self, platform_key: str) -> PlatformConfig:
        if platform_key not in self.config.platforms:
            raise KeyError(f"Unknown platform '{platform_key}'")
        return self.config.platforms[platform_key]

    def is_enabled(self, platform_key: str) -> bool:
        return platform_key in self.config.platforms and self.config.platforms[platform_key].enabled

    def mark_seen_url(self, url: str) -> bool:
        """Return True if URL is new in this session, False if already seen."""
        canon = canonicalize_url(url)
        if canon in self._seen_urls:
            return False
        self._seen_urls.add(canon)
        return True

    def record_deduplicated(self, platform_key: str) -> None:
        self._metrics_for(platform_key).deduplicated_urls += 1

    def _metrics_for(self, platform_key: str) -> PlatformMetrics:
        if platform_key not in self.metrics:
            self.metrics[platform_key] = PlatformMetrics()
        return self.metrics[platform_key]

    def _respect_rate_limit(self, platform_key: str) -> None:
        if not self.enforce_rate_limit:
            return
        cfg = self.get_platform(platform_key)
        min_interval = 60.0 / max(1, cfg.requests_per_minute)
        last = self._last_request_ts.get(platform_key)
        if last is not None:
            elapsed = time.monotonic() - last
            if elapsed < min_interval:
                time.sleep(min_interval - elapsed)
        self._last_request_ts[platform_key] = time.monotonic()

    def is_allowed_by_robots(self, platform_key: str, url: str) -> bool:
        """Check robots.txt for HTML scraping sources; allow if unavailable or non-HTML API."""
        cfg = self.get_platform(platform_key)
        if not cfg.respect_robots_txt or cfg.access_method == "api":
            return True

        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_cache:
            robots_url = f"{origin}/robots.txt"
            parser = RobotFileParser()
            try:
                resp = self._client.get(robots_url, timeout=8.0)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                    self._robots_cache[origin] = parser
                else:
                    self._robots_cache[origin] = None
            except httpx.HTTPError:
                self._robots_cache[origin] = None

        cached = self._robots_cache[origin]
        if cached is None:
            return True
        allowed = cached.can_fetch(self.config.settings.rii_user_agent, url)
        if not allowed:
            self._metrics_for(platform_key).robots_blocked += 1
        return allowed

    def get(
        self,
        platform_key: str,
        url: str,
        *,
        params: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
        check_robots: bool = True,
    ) -> httpx.Response:
        """Perform a rate-limited GET request with retries and robots.txt enforcement."""
        if not self.is_enabled(platform_key):
            raise RuntimeError(f"Platform '{platform_key}' is disabled in configuration.")

        if check_robots and not self.is_allowed_by_robots(platform_key, url):
            raise PermissionError(f"Blocked by robots.txt for {url}")

        metrics = self._metrics_for(platform_key)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit(platform_key)
            metrics.requests_made += 1
            try:
                response = self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    metrics.retries += 1
                    time.sleep(self.backoff_base_seconds * (2**attempt))
                    continue
                metrics.errors += 1
                raise

            if response.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                metrics.retries += 1
                retry_after = response.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    delay = min(float(retry_after), 10.0)
                else:
                    delay = self.backoff_base_seconds * (2**attempt)
                time.sleep(delay)
                continue

            if response.status_code >= 400:
                metrics.errors += 1
                response.raise_for_status()

            return response

        metrics.errors += 1
        assert last_exc is not None
        raise last_exc

    def post(
        self,
        platform_key: str,
        url: str,
        *,
        data: dict[str, object] | None = None,
        json: dict[str, object] | None = None,
        auth: tuple[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Perform a rate-limited POST request with retries and metrics."""
        if not self.is_enabled(platform_key):
            raise RuntimeError(f"Platform '{platform_key}' is disabled in configuration.")

        metrics = self._metrics_for(platform_key)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit(platform_key)
            metrics.requests_made += 1
            try:
                response = self._client.post(
                    url, data=data, json=json, auth=auth, headers=headers
                )
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    metrics.retries += 1
                    time.sleep(self.backoff_base_seconds * (2**attempt))
                    continue
                metrics.errors += 1
                raise

            if response.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                metrics.retries += 1
                time.sleep(self.backoff_base_seconds * (2**attempt))
                continue

            if response.status_code >= 400:
                metrics.errors += 1
                response.raise_for_status()

            return response

        metrics.errors += 1
        assert last_exc is not None
        raise last_exc
