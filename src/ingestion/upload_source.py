"""Ingestion adapter for a single file uploaded from the dashboard.

Same contract as every other source: it yields RawCall objects, so the pipeline
neither knows nor cares that this call arrived over HTTP instead of a folder
drop or a telephony webhook. The uploaded bytes are persisted to data/uploads/
and the call is deduped on the audio content hash, so re-uploading the identical
file is a no-op (idempotency for free via the unique dedup_key index).
"""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import soundfile as sf

from src.ingestion.base import CallSource
from src.models import RawCall

UPLOAD_DIR = Path("data/uploads")
ALLOWED_EXT = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}


class UploadSource(CallSource):
    name = "dashboard-upload"

    def __init__(self, saved_path: str, advisor_external_ref: str,
                 customer_phone: Optional[str] = None,
                 language: Optional[str] = None):
        self.saved_path = str(saved_path)
        self.advisor_external_ref = advisor_external_ref
        self.customer_phone = customer_phone
        self.language = language

    @classmethod
    def save_bytes(cls, data: bytes, suffix: str) -> str:
        """Persist uploaded bytes to a unique file, return its path."""
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        ext = suffix.lower() if suffix.lower() in ALLOWED_EXT else ".wav"
        path = UPLOAD_DIR / f"{uuid.uuid4().hex}{ext}"
        path.write_bytes(data)
        return str(path)

    def _duration(self) -> Optional[float]:
        try:
            info = sf.info(self.saved_path)
            return round(info.frames / info.samplerate, 2) if info.samplerate else None
        except Exception:
            return None

    def fetch(self) -> Iterator[RawCall]:
        dedup = self.audio_hash(self.saved_path)   # content hash -> idempotent
        yield RawCall(
            external_id=f"UP-{dedup[:12]}",
            dedup_key=dedup,
            advisor_external_ref=self.advisor_external_ref,
            audio_path=self.saved_path,
            customer_phone=self.customer_phone,
            started_at=datetime.now(timezone.utc),
            duration_sec=self._duration(),
            language=self.language,
            source_name=self.name,
        )
