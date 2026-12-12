"""Base collector protocol and standardized collection artifacts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.discovery.query_generator import DiscoveryQuery
from src.discovery.source_manager import SourceManager


@dataclass
class CollectedArtifact:
    """Normalized record emitted by any compliant data collector."""

    platform: str
    source_url: str
    title: str
    supporting_text: str
    retrieved_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    discipline: str | None = None
    artifact_kind: str = "generic"
    confidence_level: str = "medium"
    verification_status: str = "unknown"
    canonical_key: str | None = None
    raw_data: dict[str, Any] = field(default_factory=dict)


@dataclass
class CollectionBatch:
    """Result of executing one paginated collector step for a query."""

    platform: str
    status: str = "ok"  # ok | skipped_missing_credentials | disabled | error
    status_reason: str | None = None
    items: list[CollectedArtifact] = field(default_factory=list)
    next_page: int = 1
    next_cursor: str | None = None
    exhausted: bool = False


class BaseCollector(ABC):
    """Abstract base class for all public platform collectors."""

    platform_key: str = ""

    def __init__(self, source_manager: SourceManager) -> None:
        self.source_manager = source_manager
        self.config = source_manager.config

    @abstractmethod
    def collect(
        self,
        query: DiscoveryQuery,
        *,
        page: int = 1,
        cursor: str | None = None,
        limit: int = 10,
    ) -> CollectionBatch:
        """Collect one page of public results for a given DiscoveryQuery."""
