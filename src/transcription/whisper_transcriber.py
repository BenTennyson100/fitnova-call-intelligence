"""Real ASR with faster-whisper. Uses channel-based diarisation when the
recording is stereo (advisor=L, customer=R) — exact, no acoustic guessing.
Falls back to mono: transcribe the mixed track and mark diarisation as
low-confidence so downstream can treat speaker labels cautiously."""
from __future__ import annotations
import numpy as np
import soundfile as sf

import config
from src.transcription.base import Transcriber
from src.models import Transcript, Utterance, Speaker


class WhisperTranscriber(Transcriber):
    def __init__(self):
        from faster_whisper import WhisperModel
        device = config.WHISPER_DEVICE
        if device == "auto":
            try:
                import torch
                device = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception:
                device = "cpu"
        compute = "float16" if device == "cuda" else "int8"
        self.model = WhisperModel(config.WHISPER_MODEL, device=device, compute_type=compute)

    def _segments(self, samples, sr, speaker):
        segs, _ = self.model.transcribe(samples, language=None, vad_filter=True)
        for s in segs:
            yield (s.start, s.end, s.text.strip(), speaker)

    def transcribe(self, audio_path: str, ground_truth_path: str | None = None) -> Transcript:
        audio, sr = sf.read(audio_path, dtype="float32")
        confident = True
        collected = []
        if audio.ndim == 2 and audio.shape[1] == 2:
            # dual-channel: transcribe each side independently
            for (a, b, txt, spk) in self._segments(audio[:, 0], sr, Speaker.ADVISOR):
                collected.append((a, b, txt, spk))
            for (a, b, txt, spk) in self._segments(audio[:, 1], sr, Speaker.CUSTOMER):
                collected.append((a, b, txt, spk))
        else:
            # mono fallback: cannot separate speakers acoustically here
            confident = False
            mono = audio if audio.ndim == 1 else audio.mean(axis=1)
            for (a, b, txt, spk) in self._segments(mono, sr, Speaker.ADVISOR):
                collected.append((a, b, txt, Speaker.ADVISOR))  # placeholder role
        collected.sort(key=lambda x: x[0])
        utts = [Utterance(idx=i, speaker=spk, text=txt, start_sec=round(a, 2), end_sec=round(b, 2))
                for i, (a, b, txt, spk) in enumerate(collected) if txt]
        return Transcript(utterances=utts, language=None, diarization_confident=confident)


def get_transcriber():
    if config.TRANSCRIBER == "whisper":
        return WhisperTranscriber()
    from src.transcription.mock_transcriber import MockTranscriber
    return MockTranscriber()
