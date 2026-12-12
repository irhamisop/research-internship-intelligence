"""Authorised video/audio retrieval and speech-to-text transcription for Instagram Reels."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from src.discovery.source_manager import SourceManager


@dataclass
class TranscriptSegment:
    """Timestamped spoken segment from a Reel or video."""

    start_seconds: float
    end_seconds: float
    text: str

    def formatted_range(self) -> str:
        s_min, s_sec = divmod(int(self.start_seconds), 60)
        e_min, e_sec = divmod(int(self.end_seconds), 60)
        return f"[{s_min:02d}:{s_sec:02d}-{e_min:02d}:{e_sec:02d}]"


@dataclass
class TranscriptionResult:
    """Outcome of attempting to transcribe an authorised video/audio stream."""

    status: str  # "ok" | "unavailable"
    text: str = ""
    segments: list[TranscriptSegment] = field(default_factory=list)
    backend: str = "none"
    reason: str | None = None


class SpeechToTextBackend(Protocol):
    """Protocol for pluggable speech-to-text backends."""

    name: str

    def transcribe(self, media_bytes: bytes, filename: str) -> TranscriptionResult:
        """Transcribe audio/video bytes into text with optional timestamps."""


class OpenAIWhisperAPIBackend:
    """OpenAI Audio Transcriptions API backend (requires OPENAI_API_KEY)."""

    name = "openai_whisper_api"

    def __init__(self, api_key: str, model: str = "whisper-1") -> None:
        self.api_key = api_key
        self.model = model

    def transcribe(self, media_bytes: bytes, filename: str) -> TranscriptionResult:
        if not self.api_key.strip():
            return TranscriptionResult(
                status="unavailable",
                backend=self.name,
                reason="OPENAI_API_KEY is not configured.",
            )
        try:
            resp = httpx.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                data={"model": self.model, "response_format": "verbose_json"},
                files={"file": (filename, media_bytes, "video/mp4")},
                timeout=60.0,
            )
            resp.raise_for_status()
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            return TranscriptionResult(
                status="unavailable",
                backend=self.name,
                reason=f"OpenAI Whisper API request failed: {exc}",
            )

        segments = [
            TranscriptSegment(
                start_seconds=float(seg.get("start", 0.0)),
                end_seconds=float(seg.get("end", 0.0)),
                text=str(seg.get("text", "")).strip(),
            )
            for seg in (payload.get("segments") or [])
            if str(seg.get("text", "")).strip()
        ]
        full_text = str(payload.get("text") or "").strip() or " ".join(
            s.text for s in segments
        )
        return TranscriptionResult(
            status="ok" if full_text else "unavailable",
            text=full_text,
            segments=segments,
            backend=self.name,
            reason=None if full_text else "Empty transcript returned.",
        )


class LocalWhisperBackend:
    """Optional local faster-whisper backend when installed."""

    name = "faster_whisper_local"

    def __init__(self, model_size: str = "base") -> None:
        self.model_size = model_size

    def transcribe(self, media_bytes: bytes, filename: str) -> TranscriptionResult:
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError:
            return TranscriptionResult(
                status="unavailable",
                backend=self.name,
                reason="faster-whisper package is not installed and OPENAI_API_KEY is unset.",
            )

        suffix = Path(filename).suffix or ".mp4"
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        tmp_path = Path(tmp.name)
        try:
            tmp.write(media_bytes)
            tmp.close()
            model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            raw_segments, _info = model.transcribe(str(tmp_path))
            segments = [
                TranscriptSegment(
                    start_seconds=float(seg.start),
                    end_seconds=float(seg.end),
                    text=seg.text.strip(),
                )
                for seg in raw_segments
                if seg.text.strip()
            ]
        finally:
            tmp_path.unlink(missing_ok=True)
        full_text = " ".join(s.text for s in segments)
        return TranscriptionResult(
            status="ok" if full_text else "unavailable",
            text=full_text,
            segments=segments,
            backend=self.name,
            reason=None if full_text else "No speech detected in stream.",
        )


class VideoTranscriber:
    """Fetches authorised video/audio streams and runs speech-to-text transcription."""

    def __init__(
        self,
        source_manager: SourceManager,
        backend: SpeechToTextBackend | None = None,
    ) -> None:
        self.source_manager = source_manager
        self.config = source_manager.config
        self.backend = backend or self._default_backend()

    def _default_backend(self) -> SpeechToTextBackend:
        openai_key = self.config.settings.openai_api_key.strip()
        if openai_key:
            return OpenAIWhisperAPIBackend(
                api_key=openai_key,
                model=self.config.instagram.transcription.openai_stt_model,
            )
        return LocalWhisperBackend(
            model_size=self.config.instagram.transcription.local_whisper_model
        )

    def transcribe_media_url(
        self,
        media_url: str | None,
        *,
        platform_key: str = "instagram",
    ) -> TranscriptionResult:
        """Download an authorised media stream and transcribe it, preserving timestamps."""
        if not self.config.instagram.transcription.enabled:
            return TranscriptionResult(
                status="unavailable",
                reason="Video transcription is disabled in config/instagram.yaml.",
            )
        if not media_url:
            return TranscriptionResult(
                status="unavailable",
                reason="No authorised media_url available for this post/Reel.",
            )

        max_bytes = self.config.instagram.transcription.max_video_mb * 1024 * 1024
        try:
            resp = self.source_manager.get(platform_key, media_url, check_robots=False)
        except (PermissionError, httpx.HTTPError) as exc:
            return TranscriptionResult(
                status="unavailable",
                reason=f"Unable to retrieve authorised media stream: {exc}",
            )

        media_bytes = resp.content
        if not media_bytes:
            return TranscriptionResult(
                status="unavailable",
                reason="Empty media stream returned.",
            )
        if len(media_bytes) > max_bytes:
            return TranscriptionResult(
                status="unavailable",
                reason=f"Media stream exceeds max_video_mb ({self.config.instagram.transcription.max_video_mb} MB).",
            )

        return self.backend.transcribe(media_bytes, "reel.mp4")
