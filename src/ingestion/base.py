"""Source-agnostic ingestion contract.

A new telephony / dialer / CRM / file vendor is added by writing a subclass
that yields RawCall objects. Nothing downstream changes. Register it in
get_source() and (optionally) add a row to the `sources` table for config.
"""
from __future__ import annotations
import hashlib
from abc import ABC, abstractmethod
from typing import Iterator
from src.models import RawCall


class CallSource(ABC):
    name: str = "abstract"

    @abstractmethod
    def fetch(self) -> Iterator[RawCall]:
        ...

    @staticmethod
    def audio_hash(path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:32]
