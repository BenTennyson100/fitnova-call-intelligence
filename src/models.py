"""Canonical data contracts.

Every ingestion source maps its vendor payload into RawCall, and every
transcriber emits Utterances. Nothing downstream knows or cares which
vendor a call came from — that is the whole point of the abstraction.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Speaker(str, Enum):
    ADVISOR = "ADVISOR"
    CUSTOMER = "CUSTOMER"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass
class RawCall:
    """The canonical shape every source normalises into."""
    external_id: str                 # vendor's own call id
    dedup_key: str                   # idempotency key (external_id or audio hash)
    advisor_external_ref: str        # matches advisors.external_ref
    audio_path: str
    customer_phone: Optional[str] = None   # raw; redacted before storage
    started_at: Optional[datetime] = None
    duration_sec: Optional[float] = None
    language: Optional[str] = None
    source_name: str = "local-folder"


@dataclass
class Utterance:
    idx: int
    speaker: Speaker
    text: str
    start_sec: Optional[float] = None
    end_sec: Optional[float] = None


@dataclass
class Transcript:
    utterances: list[Utterance] = field(default_factory=list)
    language: Optional[str] = None
    diarization_confident: bool = True   # False when we fell back (mono, etc.)

    def as_text(self) -> str:
        """Speaker-labelled, timestamped text for the LLM prompt."""
        lines = []
        for u in self.utterances:
            ts = f"[{u.start_sec:.0f}s]" if u.start_sec is not None else ""
            lines.append(f"{ts} {u.speaker.value}: {u.text}".strip())
        return "\n".join(lines)


@dataclass
class DimensionScore:
    dimension: str
    score: float          # 0..100
    weight: float
    rationale: str = ""


@dataclass
class Flag:
    tag: str
    severity: Severity
    quote: str
    reason: str
    utterance_idx: Optional[int] = None
    timestamp_sec: Optional[float] = None
    grounded: bool = False    # set True once the quote is verified in transcript


@dataclass
class CallAnalysis:
    is_sales_call: bool
    dimension_scores: list[DimensionScore] = field(default_factory=list)
    overall_score: float = 0.0
    flags: list[Flag] = field(default_factory=list)
