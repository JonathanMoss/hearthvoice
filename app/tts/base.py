"""Abstract base interface and voice catalog for TTS providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np

if TYPE_CHECKING:
    from app.markup import PhonemeSpan


class TTSProviderError(RuntimeError):
    """Raised when a TTS engine cannot initialize or synthesize audio."""


@dataclass(frozen=True)
class VoiceInfo:
    """Descriptor for an available TTS voice."""

    id: str
    name: str
    gender: Literal["female", "male"]
    accent: str
    lang: str
    description: str
    sample_text: str


@dataclass(frozen=True)
class EngineStatus:
    """Snapshot of the TTS provider's readiness state."""

    engine: str
    state: Literal["ready", "downloading", "not_downloaded", "error"]
    detail: str


# Curated set of Kokoro v1.0 English voices (British voices first, Lewis default).
KOKORO_VOICE_CATALOG: tuple[VoiceInfo, ...] = (
    VoiceInfo(
        id="bm_lewis",
        name="Lewis",
        gender="male",
        accent="British",
        lang="en-gb",
        description="Warm, steady British voice for everyday and long listening sessions",
        sample_text="Hello, I am Lewis. Easy to listen to, whether for a quick note or a full chapter.",
    ),
    VoiceInfo(
        id="bf_emma",
        name="Emma",
        gender="female",
        accent="British",
        lang="en-gb",
        description="Polished, natural British narrator — flagship UK female voice",
        sample_text="Hello, I am Emma. Paste an article or drop in a PDF, and I will read it aloud for you.",
    ),
    VoiceInfo(
        id="bm_george",
        name="George",
        gender="male",
        accent="British",
        lang="en-gb",
        description="Classic, authoritative British documentary narrator",
        sample_text="Good day, I am George. Clear, composed British narration running locally at home.",
    ),
    VoiceInfo(
        id="bf_isabella",
        name="Isabella",
        gender="female",
        accent="British",
        lang="en-gb",
        description="Warm, literary British tone for essays and fiction",
        sample_text="Good day! I am Isabella, ideal for essays, novels, and quiet afternoon listening.",
    ),
    VoiceInfo(
        id="bm_daniel",
        name="Daniel",
        gender="male",
        accent="British",
        lang="en-gb",
        description="Smooth, contemporary British reading voice",
        sample_text="Hello, I am Daniel. Paste your notes or upload a document and press generate.",
    ),
    VoiceInfo(
        id="bf_alice",
        name="Alice",
        gender="female",
        accent="British",
        lang="en-gb",
        description="Crisp, lively British delivery",
        sample_text="Hello there, I am Alice. Ready to read whatever you have queued up today.",
    ),
    VoiceInfo(
        id="bm_fable",
        name="Fable",
        gender="male",
        accent="British",
        lang="en-gb",
        description="Expressive, theatrical British storytelling voice",
        sample_text="Greetings! I am Fable — always eager to read a memorable tale aloud.",
    ),
    VoiceInfo(
        id="bf_lily",
        name="Lily",
        gender="female",
        accent="British",
        lang="en-gb",
        description="Gentle, storybook British narration",
        sample_text="Hi, I am Lily. Let us turn your favorite stories into cozy audio clips.",
    ),
    VoiceInfo(
        id="af_heart",
        name="Heart",
        gender="female",
        accent="American",
        lang="en-us",
        description="Warm, expressive American voice — great for stories and articles",
        sample_text="Hello from HearthVoice. Paste any article or story, and I will read it aloud clearly.",
    ),
    VoiceInfo(
        id="af_bella",
        name="Bella",
        gender="female",
        accent="American",
        lang="en-us",
        description="Friendly, conversational tone for everyday reading",
        sample_text="Good afternoon! I am Bella, ready to read your notes, recipes, or bedtime stories.",
    ),
    VoiceInfo(
        id="af_sarah",
        name="Sarah",
        gender="female",
        accent="American",
        lang="en-us",
        description="Clear, calm newsroom clarity for long-form essays",
        sample_text="This is Sarah. I specialize in calm, steady narration for long articles and study notes.",
    ),
    VoiceInfo(
        id="af_nicole",
        name="Nicole",
        gender="female",
        accent="American",
        lang="en-us",
        description="Soft, soothing voice well-suited for evening listening",
        sample_text="Settle in and relax. I am Nicole, here whenever you want to listen instead of read.",
    ),
    VoiceInfo(
        id="af_nova",
        name="Nova",
        gender="female",
        accent="American",
        lang="en-us",
        description="Bright, energetic delivery with crisp articulation",
        sample_text="Hi there! I am Nova — upbeat, crisp, and ready to bring your text to life.",
    ),
    VoiceInfo(
        id="af_sky",
        name="Sky",
        gender="female",
        accent="American",
        lang="en-us",
        description="Light, airy conversational cadence",
        sample_text="Hello! My name is Sky. Upload a document or paste a paragraph to get started.",
    ),
    VoiceInfo(
        id="am_michael",
        name="Michael",
        gender="male",
        accent="American",
        lang="en-us",
        description="Grounded, natural narrator with balanced pacing",
        sample_text="Hello, I am Michael. Whether it is a newsletter or a PDF chapter, I have got you covered.",
    ),
    VoiceInfo(
        id="am_adam",
        name="Adam",
        gender="male",
        accent="American",
        lang="en-us",
        description="Rich, resonant voice ideal for podcasts and audiobooks",
        sample_text="This is Adam. Sit back and let me turn your reading list into an effortless listen.",
    ),
    VoiceInfo(
        id="am_fenrir",
        name="Fenrir",
        gender="male",
        accent="American",
        lang="en-us",
        description="Deep, confident tone with dramatic storytelling presence",
        sample_text="I am Fenrir. Bring me epic stories, history essays, or anything worth hearing aloud.",
    ),
    VoiceInfo(
        id="am_eric",
        name="Eric",
        gender="male",
        accent="American",
        lang="en-us",
        description="Approachable, clear everyday American voice",
        sample_text="Hey there, I am Eric. Paste your text into the editor and hit generate whenever you are ready.",
    ),
    VoiceInfo(
        id="am_liam",
        name="Liam",
        gender="male",
        accent="American",
        lang="en-us",
        description="Measured, articulate voice for guides and study materials",
        sample_text="Hello, I am Liam. I keep a steady, clear pace so complex topics are easy to follow.",
    ),
    VoiceInfo(
        id="am_onyx",
        name="Onyx",
        gender="male",
        accent="American",
        lang="en-us",
        description="Smooth, low-register voice for calm narration",
        sample_text="This is Onyx. Smooth, unhurried narration right from your home server.",
    ),
)

VOICE_BY_ID: dict[str, VoiceInfo] = {v.id: v for v in KOKORO_VOICE_CATALOG}


class TTSProvider(ABC):
    """Abstract interface for text-to-speech engines."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable engine identifier."""

    @abstractmethod
    def status(self) -> EngineStatus:
        """Return current readiness status without blocking."""

    def list_voices(self) -> list[VoiceInfo]:
        """Return available voices."""
        return list(KOKORO_VOICE_CATALOG)

    def get_voice(self, voice_id: str) -> VoiceInfo | None:
        """Look up voice metadata by ID."""
        return VOICE_BY_ID.get(voice_id)

    @abstractmethod
    def ensure_ready(self) -> None:
        """Download/load required model assets so synthesis can proceed."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        """Synthesize a single chunk of text into (mono float32 samples, sample_rate)."""

    def synthesize_spans(
        self,
        spans: Sequence[PhonemeSpan],
        voice_id: str,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        """Synthesize mixed plain-text and IPA phoneme spans seamlessly."""
        combined = "".join(span.text for span in spans).strip()
        return self.synthesize(combined, voice_id, speed)
