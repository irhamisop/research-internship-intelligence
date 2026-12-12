"""YouTube Data API v3 collector for research internship talks and application walkthroughs."""

from __future__ import annotations

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


class YouTubeCollector(BaseCollector):
    """Collects public video metadata via YouTube Data API v3 (requires YOUTUBE_API_KEY)."""

    platform_key = "youtube"

    def collect(
        self,
        query: DiscoveryQuery,
        *,
        page: int = 1,
        cursor: str | None = None,
        limit: int = 10,
    ) -> CollectionBatch:
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        api_key = self.config.settings.youtube_api_key.strip()
        if not api_key:
            return CollectionBatch(
                platform=self.platform_key,
                status="skipped_missing_credentials",
                status_reason=(
                    "YOUTUBE_API_KEY is not set. Configure YOUTUBE_API_KEY in .env "
                    "to enable YouTube Data API v3 collection."
                ),
                next_page=page,
                exhausted=True,
            )

        base_url = (
            self.source_manager.get_platform(self.platform_key).base_url
            or "https://www.googleapis.com/youtube/v3"
        )
        params: dict[str, object] = {
            "part": "snippet",
            "type": "video",
            "q": query.query_text,
            "maxResults": min(max(1, limit), 25),
            "key": api_key,
        }
        if cursor:
            params["pageToken"] = cursor

        try:
            resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/search",
                params=params,
                check_robots=False,
            )
            payload = resp.json()
        except httpx.HTTPError as exc:
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"YouTube API request failed: {exc}",
                next_page=page,
                next_cursor=cursor,
            )

        items = payload.get("items") or []
        next_token = payload.get("nextPageToken")
        artifacts: list[CollectedArtifact] = []

        for item in items:
            video_id = (item.get("id") or {}).get("videoId")
            if not video_id:
                continue
            source_url = f"https://www.youtube.com/watch?v={video_id}"
            if not self.source_manager.mark_seen_url(source_url):
                self.source_manager.record_deduplicated(self.platform_key)
                continue

            snippet = item.get("snippet") or {}
            title = snippet.get("title") or source_url
            description = snippet.get("description") or ""
            channel = snippet.get("channelTitle") or "unknown"

            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=source_url,
                    title=title,
                    supporting_text=f"YouTube ({channel}): {title} — {description[:300]}",
                    discipline=query.discipline,
                    artifact_kind="video",
                    confidence_level="medium",
                    verification_status="self_reported",
                    canonical_key=f"youtube:{video_id}",
                    raw_data={
                        "video_id": video_id,
                        "channel_title": channel,
                        "published_at": snippet.get("publishedAt"),
                        "title": title,
                        "description": description,
                    },
                )
            )

        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            next_cursor=next_token,
            exhausted=next_token is None,
        )
