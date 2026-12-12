"""Reddit collector for first-hand internship experiences, outreach stories, and funding notes."""

from __future__ import annotations

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


class RedditCollector(BaseCollector):
    """Collects public Reddit discussions via OAuth (if configured) or public JSON endpoints."""

    platform_key = "reddit"

    def _get_oauth_token(self) -> str | None:
        client_id = self.config.settings.reddit_client_id.strip()
        client_secret = self.config.settings.reddit_client_secret.strip()
        if not client_id or not client_secret:
            return None
        try:
            resp = self.source_manager.post(
                self.platform_key,
                "https://www.reddit.com/api/v1/access_token",
                auth=(client_id, client_secret),
                data={"grant_type": "client_credentials"},
                headers={"User-Agent": self.config.settings.reddit_user_agent},
            )
            if resp.status_code == 200:
                return resp.json().get("access_token")
        except (httpx.HTTPError, ValueError):
            return None
        return None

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

        token = self._get_oauth_token()
        if token:
            base = "https://oauth.reddit.com"
            headers = {
                "Authorization": f"Bearer {token}",
                "User-Agent": self.config.settings.reddit_user_agent,
            }
        else:
            base = (
                self.source_manager.get_platform(self.platform_key).base_url
                or "https://www.reddit.com"
            )
            headers = {"User-Agent": self.config.settings.reddit_user_agent}

        if query.subreddit:
            url = f"{base}/r/{query.subreddit}/search.json"
            params: dict[str, object] = {
                "q": query.query_text,
                "restrict_sr": "on",
                "sort": "relevance",
                "limit": min(max(1, limit), 25),
            }
        else:
            url = f"{base}/search.json"
            params = {
                "q": query.query_text,
                "sort": "relevance",
                "limit": min(max(1, limit), 25),
            }

        if cursor:
            params["after"] = cursor

        try:
            resp = self.source_manager.get(
                self.platform_key,
                url,
                params=params,
                headers=headers,
                check_robots=False,
            )
            payload = resp.json()
        except httpx.HTTPError as exc:
            hint = ""
            if "403" in str(exc) and not token:
                hint = " (Reddit blocked unauthenticated JSON access; configure REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in .env)"
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"Reddit request failed: {exc}{hint}",
                next_page=page,
                next_cursor=cursor,
            )

        data = payload.get("data") or {}
        children = data.get("children") or []
        after = data.get("after")
        artifacts: list[CollectedArtifact] = []

        for child in children:
            post = child.get("data") or {}
            permalink = post.get("permalink")
            source_url = (
                f"https://www.reddit.com{permalink}"
                if permalink
                else (post.get("url") or "")
            )
            if not source_url or not self.source_manager.mark_seen_url(source_url):
                if source_url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            title = post.get("title") or source_url
            selftext = (post.get("selftext") or "").strip()
            subreddit = post.get("subreddit") or query.subreddit or "unknown"
            author = post.get("author") or "[deleted]"
            supporting = f"r/{subreddit}: {title}"
            if selftext:
                supporting = f"{supporting} — {selftext[:400]}"

            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=source_url,
                    title=title,
                    supporting_text=supporting,
                    discipline=query.discipline,
                    artifact_kind="experience_story",
                    confidence_level="medium",
                    verification_status="self_reported",
                    canonical_key=f"reddit:{post.get('id', source_url)}",
                    raw_data={
                        "id": post.get("id"),
                        "subreddit": subreddit,
                        "author": author if author != "[deleted]" else None,
                        "title": title,
                        "selftext": selftext,
                        "score": post.get("score", 0),
                        "num_comments": post.get("num_comments", 0),
                        "created_utc": post.get("created_utc"),
                    },
                )
            )

        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            next_cursor=after,
            exhausted=after is None or len(children) == 0,
        )
