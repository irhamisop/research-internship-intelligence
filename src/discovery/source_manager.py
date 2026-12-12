"""Source manager providing rate limiting, retries, robots.txt checks, and deduplication."""

from __future__ import annotations

import hashlib
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx

from src.config import PlatformConfig, ProjectConfig

_ALLOWED_PORTS = {None, 80, 443}
_TRACKING_QUERY_PARAMS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
}


class SSRFBlockedError(PermissionError):
    """Raised when an outbound URL fails SSRF validation."""


def is_public_ip(ip_str: str) -> bool:
    """Return True only if ip_str is a globally routable public IP address."""
    try:
        ip = ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def validate_public_http_url(url: str, *, allow_unresolvable_mock: bool = False) -> str:
    """Validate that a URL is public HTTP(S) and resolves only to globally routable IPs."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Blocked URL scheme '{parsed.scheme}'; only http/https allowed.")
    if parsed.username or parsed.password:
        raise SSRFBlockedError("Blocked URL containing embedded credentials.")
    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError("Blocked URL with missing hostname.")
    if parsed.port not in _ALLOWED_PORTS:
        raise SSRFBlockedError(f"Blocked non-standard port '{parsed.port}'.")

    # Reject literal non-public IPs immediately
    try:
        ipaddress.ip_address(hostname.split("%")[0])
    except ValueError:
        pass
    else:
        if not is_public_ip(hostname):
            raise SSRFBlockedError(f"Blocked non-public IP address '{hostname}'.")

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        if allow_unresolvable_mock:
            return cleaned
        raise SSRFBlockedError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not addr_infos:
        if allow_unresolvable_mock:
            return cleaned
        raise SSRFBlockedError(f"DNS resolution returned no addresses for '{hostname}'.")

    for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        if not is_public_ip(ip_str):
            raise SSRFBlockedError(
                f"Blocked URL '{hostname}' resolving to non-public IP '{ip_str}'."
            )
    return cleaned


def canonicalize_url(url: str) -> str:
    """Normalize URL scheme/host/default-port/path/query and strip tracking params & fragments."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    path = parsed.path or "/"
    while "//" in path:
        path = path.replace("//", "/")
    clean_path = path.rstrip("/") or "/"

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    filtered_params.sort(key=lambda item: (item[0].lower(), item[1]))
    clean_query = urlencode(filtered_params)

    return urlunparse((scheme, netloc, clean_path, "", clean_query, ""))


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
            "follow_redirects": False,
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
                validate_public_http_url(
                    robots_url,
                    allow_unresolvable_mock=self.transport is not None,
                )
                resp = self._client.get(robots_url, timeout=8.0, follow_redirects=False)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                    self._robots_cache[origin] = parser
                else:
                    self._robots_cache[origin] = None
            except (httpx.HTTPError, SSRFBlockedError):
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
        max_redirects: int = 3,
    ) -> httpx.Response:
        """Perform a rate-limited GET request with SSRF validation, safe redirects, retries, and robots.txt."""
        if not self.is_enabled(platform_key):
            raise RuntimeError(f"Platform '{platform_key}' is disabled in configuration.")

        allow_mock = self.transport is not None
        current_url = validate_public_http_url(url, allow_unresolvable_mock=allow_mock)

        if check_robots and not self.is_allowed_by_robots(platform_key, current_url):
            raise PermissionError(f"Blocked by robots.txt for {current_url}")

        metrics = self._metrics_for(platform_key)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            hop_url = current_url
            hop_params = params
            try:
                for hop in range(max_redirects + 1):
                    validate_public_http_url(hop_url, allow_unresolvable_mock=allow_mock)
                    self._respect_rate_limit(platform_key)
                    metrics.requests_made += 1
                    response = self._client.get(
                        hop_url,
                        params=hop_params,
                        headers=headers,
                        follow_redirects=False,
                    )
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise SSRFBlockedError("Redirect response missing Location header.")
                        if hop >= max_redirects:
                            raise SSRFBlockedError("Exceeded maximum redirect hops.")
                        hop_url = validate_public_http_url(
                            urljoin(hop_url, location),
                            allow_unresolvable_mock=allow_mock,
                        )
                        hop_params = None
                        if check_robots and not self.is_allowed_by_robots(platform_key, hop_url):
                            raise PermissionError(f"Blocked by robots.txt for {hop_url}")
                        continue
                    break
            except SSRFBlockedError:
                metrics.errors += 1
                raise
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
        """Perform a rate-limited POST request with SSRF validation, retries, and metrics."""
        if not self.is_enabled(platform_key):
            raise RuntimeError(f"Platform '{platform_key}' is disabled in configuration.")

        allow_mock = self.transport is not None
        validated_url = validate_public_http_url(url, allow_unresolvable_mock=allow_mock)

        metrics = self._metrics_for(platform_key)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit(platform_key)
            metrics.requests_made += 1
            try:
                response = self._client.post(
                    validated_url,
                    data=data,
                    json=json,
                    auth=auth,
                    headers=headers,
                    follow_redirects=False,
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
