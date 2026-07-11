from __future__ import annotations
from abc import ABC, abstractmethod
from src.models import Transcript


class Transcriber(ABC):
    @abstractmethod
    def transcribe(self, audio_path: str, ground_truth_path: str | None = None) -> Transcript:
        ...
