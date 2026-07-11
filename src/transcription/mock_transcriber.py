"""Reads the ground-truth transcript written by the call generator.
Lets the whole pipeline run end-to-end with zero models — ideal for a fast
demo and for CI. README marks this as the 'mocked' component."""
from __future__ import annotations
import json
from src.transcription.base import Transcriber
from src.models import Transcript, Utterance, Speaker


class MockTranscriber(Transcriber):
    def transcribe(self, audio_path: str, ground_truth_path: str | None = None) -> Transcript:
        gt_path = ground_truth_path or audio_path.rsplit(".", 1)[0] + ".json"
        m = json.load(open(gt_path))
        utts = [
            Utterance(idx=u["idx"], speaker=Speaker(u["speaker"]),
                      text=u["text"], start_sec=u["start_sec"], end_sec=u["end_sec"])
            for u in m["ground_truth"]["utterances"]
        ]
        return Transcript(utterances=utts, language=m.get("language"), diarization_confident=True)
