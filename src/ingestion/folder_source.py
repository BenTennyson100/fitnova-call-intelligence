"""The one real adapter: a folder of WAVs, each with a sibling <id>.json of
metadata. Mirrors a 'dump call recordings to a share' workflow. Swapping in a
Twilio/Exotel/CRM source means another subclass, not a pipeline change."""
from __future__ import annotations
import json
from datetime import datetime
from pathlib import Path
from typing import Iterator

from src.ingestion.base import CallSource
from src.models import RawCall


class FolderSource(CallSource):
    name = "local-folder"

    def __init__(self, folder: str = "data/calls"):
        self.folder = Path(folder)

    def fetch(self) -> Iterator[RawCall]:
        for meta_path in sorted(self.folder.glob("*.json")):
            if meta_path.name == "index.json":
                continue
            m = json.loads(meta_path.read_text())
            audio = str(self.folder / m["audio_file"])
            # dedup_key: prefer stable vendor id, fall back to audio content hash
            dedup = m.get("external_id") or self.audio_hash(audio)
            yield RawCall(
                external_id=m["external_id"],
                dedup_key=dedup,
                advisor_external_ref=m["advisor_external_ref"],
                audio_path=audio,
                customer_phone=m.get("customer_phone"),
                started_at=datetime.fromisoformat(m["started_at"]) if m.get("started_at") else None,
                duration_sec=m.get("duration_sec"),
                language=m.get("language"),
                source_name=self.name,
            )


def get_source(kind: str = "folder", **cfg) -> CallSource:
    if kind == "folder":
        return FolderSource(**cfg)
    if kind == "upload":
        from src.ingestion.upload_source import UploadSource
        return UploadSource(**cfg)
    raise ValueError(f"Unknown source kind: {kind}. Add an adapter in ingestion/.")
