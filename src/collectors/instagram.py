"""Independent, policy-compliant Instagram collector (Graph API, oEmbed, and Reel transcription)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.collectors.video_transcriber import SpeechToTextBackend, TranscriptionResult, VideoTranscriber
from src.discovery.query_generator import DiscoveryQuery

_IG_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}
_IG_PATH_RE = re.compile(r"^/(?P<kind>p|reel|reels|tv)/(?P<shortcode>[A-Za-z0-9_-]+)/?$")


@dataclass(frozen=True)
class ParsedInstagramURL:
    """Validated public Instagram post or Reel URL."""

    canonical_url: str
    shortcode: str
    media_kind: str  # "reel" | "post"


def validate_instagram_url(raw_url: str) -> ParsedInstagramURL | None:
    """Validate that a URL points to a public Instagram post/Reel (never stories/login/private)."""
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    if parsed.netloc.lower() not in _IG_HOSTS:
        return None
    match = _IG_PATH_RE.match(parsed.path)
    if not match:
        return None
    kind = match.group("kind")
    shortcode = match.group("shortcode")
    normalized_kind = "reel" if kind in ("reel", "reels") else "post"
    canonical_kind = "reel" if normalized_kind == "reel" else "p"
    return ParsedInstagramURL(
        canonical_url=f"https://www.instagram.com/{canonical_kind}/{shortcode}/",
        shortcode=shortcode,
        media_kind=normalized_kind,
    )


class InstagramCollector(BaseCollector):
    """Collects public Instagram posts/Reels via official Graph API or oEmbed."""

    platform_key = "instagram"

    def __init__(
        self,
        source_manager,
        stt_backend: SpeechToTextBackend | None = None,
    ) -> None:
        super().__init__(source_manager)
        self.transcriber = VideoTranscriber(source_manager, backend=stt_backend)

    def _graph_base(self) -> str:
        return (
            self.source_manager.get_platform(self.platform_key).base_url
            or "https://graph.facebook.com/v21.0"
        )

    def _oembed_token(self) -> str | None:
        s = self.config.settings
        if s.instagram_access_token.strip():
            return s.instagram_access_token.strip()
        if s.instagram_app_id.strip() and s.instagram_app_secret.strip():
            return f"{s.instagram_app_id.strip()}|{s.instagram_app_secret.strip()}"
        return None

    def _build_artifact(
        self,
        *,
        source_url: str,
        post_id: str | None,
        username: str | None,
        caption: str,
        media_type: str,
        media_product_type: str | None,
        media_url: str | None,
        timestamp: str | None,
        discipline: str | None,
        comments: list[str] | None = None,
    ) -> CollectedArtifact:
        is_reel_or_video = (
            media_type.upper() == "VIDEO"
            or (media_product_type or "").upper() == "REELS"
            or "/reel/" in source_url
        )

        if is_reel_or_video:
            tx: TranscriptionResult = self.transcriber.transcribe_media_url(media_url)
        else:
            tx = TranscriptionResult(
                status="unavailable",
                reason="Post is not a video or Reel.",
            )

        hashtags = re.findall(r"#([A-Za-z0-9_]+)", caption)
        supporting_parts = [
            f"Instagram @{username or 'unknown'}" if username else "Instagram public post",
            f"Caption: {caption[:400]}" if caption else "",
            f"Transcript: {tx.text[:400]}" if tx.status == "ok" and tx.text else "",
        ]
        supporting_text = " | ".join(p for p in supporting_parts if p) or source_url

        return CollectedArtifact(
            platform=self.platform_key,
            source_url=source_url,
            title=f"Instagram {'Reel' if is_reel_or_video else 'Post'} by @{username or 'unknown'}",
            supporting_text=supporting_text,
            discipline=discipline,
            artifact_kind="video" if is_reel_or_video else "experience_story",
            confidence_level="medium",
            verification_status="self_reported",
            canonical_key=f"instagram:{post_id or source_url}",
            raw_data={
                "post_id": post_id,
                "username": username,
                "caption": caption,
                "hashtags": hashtags,
                "media_type": media_type,
                "media_product_type": media_product_type or ("REELS" if is_reel_or_video else "FEED"),
                "is_reel": is_reel_or_video,
                "timestamp": timestamp,
                "comments": comments or [],
                "video_analysis_status": tx.status,
                "video_analysis_reason": tx.reason,
                "transcription_backend": tx.backend,
                "transcript": tx.text if tx.status == "ok" else None,
                "transcript_segments": [
                    {
                        "start": seg.start_seconds,
                        "end": seg.end_seconds,
                        "range": seg.formatted_range(),
                        "text": seg.text,
                    }
                    for seg in tx.segments
                ],
            },
        )

    def collect_urls(
        self,
        urls: list[str],
        *,
        discipline: str | None = None,
    ) -> CollectionBatch:
        """Analyse user-provided public Instagram URLs via official oEmbed/Graph API."""
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        token = self._oembed_token()
        if not token:
            return CollectionBatch(
                platform=self.platform_key,
                status="skipped_missing_credentials",
                status_reason=(
                    "Instagram oEmbed/Graph API requires INSTAGRAM_ACCESS_TOKEN "
                    "(or INSTAGRAM_APP_ID + INSTAGRAM_APP_SECRET) in .env. "
                    "Unauthenticated HTML scraping of Instagram is disabled."
                ),
                exhausted=True,
            )

        base_url = self._graph_base()
        artifacts: list[CollectedArtifact] = []
        restricted_notes: list[str] = []

        for raw_url in urls:
            parsed = validate_instagram_url(raw_url)
            if parsed is None:
                restricted_notes.append(f"Invalid or non-public Instagram URL skipped: {raw_url}")
                continue
            if not self.source_manager.mark_seen_url(parsed.canonical_url):
                self.source_manager.record_deduplicated(self.platform_key)
                continue

            try:
                resp = self.source_manager.get(
                    self.platform_key,
                    f"{base_url}/instagram_oembed",
                    params={"url": parsed.canonical_url, "access_token": token},
                    check_robots=False,
                )
                data: dict[str, Any] = resp.json()
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if code in (401, 403):
                    restricted_notes.append(
                        f"{parsed.canonical_url}: restricted access (HTTP {code})"
                    )
                else:
                    restricted_notes.append(f"{parsed.canonical_url}: HTTP {code}")
                continue
            except httpx.HTTPError as exc:
                restricted_notes.append(f"{parsed.canonical_url}: {exc}")
                continue

            caption = str(data.get("title") or data.get("caption") or "")
            username = data.get("author_name")
            media_url = data.get("media_url")
            media_type = str(data.get("media_type") or ("VIDEO" if parsed.media_kind == "reel" else "IMAGE"))
            artifacts.append(
                self._build_artifact(
                    source_url=parsed.canonical_url,
                    post_id=parsed.shortcode,
                    username=username,
                    caption=caption,
                    media_type=media_type,
                    media_product_type="REELS" if parsed.media_kind == "reel" else "FEED",
                    media_url=media_url,
                    timestamp=data.get("timestamp"),
                    discipline=discipline,
                )
            )

        if not artifacts and restricted_notes:
            status = "restricted_access"
        else:
            status = "ok"
        return CollectionBatch(
            platform=self.platform_key,
            status=status,
            status_reason="; ".join(restricted_notes[:3]) if restricted_notes else None,
            items=artifacts,
            next_page=2,
            exhausted=True,
        )

    def collect(
        self,
        query: DiscoveryQuery,
        *,
        page: int = 1,
        cursor: str | None = None,
        limit: int = 10,
    ) -> CollectionBatch:
        """Discover public Instagram posts/Reels via Instagram Graph API hashtag search."""
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        token = self.config.settings.instagram_access_token.strip()
        ig_user_id = self.config.settings.instagram_business_account_id.strip()
        if not token or not ig_user_id:
            return CollectionBatch(
                platform=self.platform_key,
                status="skipped_missing_credentials",
                status_reason=(
                    "Instagram Graph API discovery requires INSTAGRAM_ACCESS_TOKEN and "
                    "INSTAGRAM_BUSINESS_ACCOUNT_ID in .env."
                ),
                next_page=page,
                exhausted=True,
            )

        base_url = self._graph_base()
        hashtag = re.sub(r"[^A-Za-z0-9_]", "", query.query_text.lstrip("#").lower())
        if not hashtag:
            return CollectionBatch(
                platform=self.platform_key,
                status="ok",
                items=[],
                next_page=page + 1,
                exhausted=True,
            )

        try:
            search_resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/ig_hashtag_search",
                params={"user_id": ig_user_id, "q": hashtag, "access_token": token},
                check_robots=False,
            )
            hashtag_rows = search_resp.json().get("data") or []
            if not hashtag_rows:
                return CollectionBatch(
                    platform=self.platform_key,
                    status="ok",
                    items=[],
                    next_page=page + 1,
                    exhausted=True,
                )
            hashtag_id = hashtag_rows[0]["id"]

            media_params: dict[str, object] = {
                "user_id": ig_user_id,
                "fields": "id,caption,media_type,media_product_type,media_url,permalink,timestamp,username",
                "limit": min(max(1, limit), 25),
                "access_token": token,
            }
            if cursor:
                media_params["after"] = cursor

            media_resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/{hashtag_id}/recent_media",
                params=media_params,
                check_robots=False,
            )
            media_payload = media_resp.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = "restricted_access" if code in (401, 403) else "error"
            return CollectionBatch(
                platform=self.platform_key,
                status=status,
                status_reason=f"Instagram Graph API HTTP {code}: {exc.response.text[:160]}",
                next_page=page,
                next_cursor=cursor,
            )
        except httpx.HTTPError as exc:
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"Instagram Graph API request failed: {exc}",
                next_page=page,
                next_cursor=cursor,
            )

        items = media_payload.get("data") or []
        next_cursor = ((media_payload.get("paging") or {}).get("cursors") or {}).get("after")
        artifacts: list[CollectedArtifact] = []

        for item in items:
            raw_permalink = item.get("permalink") or ""
            parsed = validate_instagram_url(raw_permalink)
            source_url = parsed.canonical_url if parsed else raw_permalink
            if not source_url or not self.source_manager.mark_seen_url(source_url):
                if source_url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            artifacts.append(
                self._build_artifact(
                    source_url=source_url,
                    post_id=str(item.get("id") or (parsed.shortcode if parsed else "")),
                    username=item.get("username"),
                    caption=str(item.get("caption") or ""),
                    media_type=str(item.get("media_type") or "IMAGE"),
                    media_product_type=item.get("media_product_type"),
                    media_url=item.get("media_url"),
                    timestamp=item.get("timestamp"),
                    discipline=query.discipline,
                )
            )

        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            next_cursor=next_cursor,
            exhausted=next_cursor is None or len(items) == 0,
        )
