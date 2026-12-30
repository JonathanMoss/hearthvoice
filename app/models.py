"""Pydantic schemas for API requests and responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

AudioFormat = Literal["mp3", "wav"]
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
EngineState = Literal["ready", "downloading", "not_downloaded", "error"]


class VoiceSchema(BaseModel):
    """Metadata describing an available TTS voice."""

    id: str
    name: str
    gender: Literal["female", "male"]
    accent: str
    lang: str
    description: str


class SynthesizeRequest(BaseModel):
    """Request payload to enqueue a text-to-speech synthesis job."""

    text: str = Field(..., min_length=1, description="Text to synthesize into speech.")
    voice_id: str = Field(default="bm_lewis", min_length=1, max_length=64)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    format: AudioFormat = Field(default="mp3")
    title: str | None = Field(default=None, max_length=120)
    source_filename: str | None = Field(default=None, max_length=255)

    @field_validator("text")
    @classmethod
    def text_must_have_content(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Text must contain at least one non-whitespace character.")
        return value

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split()).strip()
        return cleaned or None


class ClipSummary(BaseModel):
    """Compact clip representation for library lists and player loading."""

    id: str
    title: str
    excerpt: str
    voice_id: str
    voice_name: str
    speed: float
    format: AudioFormat
    file_size_bytes: int
    duration_seconds: float
    word_count: int
    peaks: list[float]
    source_filename: str | None = None
    created_at: str
    audio_url: str
    download_url: str


class ClipDetail(ClipSummary):
    """Full clip representation including complete source text."""

    text: str


class ClipUpdateRequest(BaseModel):
    """Request payload to update a saved clip's metadata."""

    title: str = Field(..., min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Title cannot be blank.")
        return cleaned


class JobSchema(BaseModel):
    """Current state and progress of a synthesis job."""

    id: str
    status: JobStatus
    progress: float = Field(ge=0.0, le=1.0)
    completed_chunks: int = Field(ge=0)
    total_chunks: int = Field(ge=0)
    ready_chunks: int = Field(default=0, ge=0)
    chunk_durations: list[float] = Field(default_factory=list)
    message: str
    voice_id: str
    voice_name: str = ""
    format: AudioFormat
    title: str
    clip_id: str | None = None
    clip: ClipSummary | None = None
    error: str | None = None
    created_at: str
    updated_at: str


class HistoryListResponse(BaseModel):
    """Paginated response of saved clips."""

    items: list[ClipSummary]
    total: int
    limit: int
    offset: int


class ExtractResponse(BaseModel):
    """Text extracted from an uploaded document."""

    text: str
    suggested_title: str
    source_filename: str
    file_type: str
    word_count: int
    char_count: int
    estimated_seconds: float


class StatsResponse(BaseModel):
    """Library storage and usage statistics."""

    total_clips: int
    total_duration_seconds: float
    total_size_bytes: int
    active_jobs: int


class EngineStatusSchema(BaseModel):
    """Status details for the active TTS engine."""

    engine: str
    state: EngineState
    detail: str
    ffmpeg_available: bool
    default_voice: str
    default_format: AudioFormat
    max_text_chars: int
    max_upload_bytes: int


class HealthResponse(BaseModel):
    """Health check response for Docker and monitoring."""

    status: Literal["ok", "degraded"]
    version: str
    engine: EngineStatusSchema
