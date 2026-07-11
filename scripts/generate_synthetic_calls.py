"""Render call scripts into stereo call recordings + ground-truth metadata.

Why stereo: real dialer/telephony recordings are very often dual-channel
(agent on one channel, customer on the other). We mirror that — advisor on
the LEFT channel, customer on the RIGHT — so diarisation is channel-based and
exact. The "mono / poor diarisation" edge case is handled separately in the
transcription layer by downmixing and inferring turns.

Speech: uses Piper TTS if installed (two voices). If Piper isn't available,
falls back to distinct tones per speaker so a valid stereo WAV still exists
and the pipeline is fully testable — the ground-truth transcript is written
either way, so the mock transcriber gives a real end-to-end demo with no models.

Run:  python scripts/generate_synthetic_calls.py
"""
from __future__ import annotations
import json, os, shutil, subprocess, sys, wave
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "data" / "scripts" / "call_scripts.json"
OUT = ROOT / "data" / "calls"
SR = 16000                      # 16 kHz — what Whisper wants
GAP = 0.35                      # silence between turns (seconds)


def _piper_available() -> bool:
    return shutil.which("piper") is not None and bool(os.getenv("PIPER_VOICE_ADVISOR"))


def _speak_piper(text: str, voice_model: str) -> np.ndarray:
    """Synthesize one turn with Piper, return mono float32 @ SR."""
    proc = subprocess.run(
        ["piper", "--model", voice_model, "--output_file", "-"],
        input=text.encode(), capture_output=True, check=True,
    )
    with wave.open(_BytesWav(proc.stdout), "rb") as w:
        raw = w.readframes(w.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        src_sr = w.getframerate()
    if src_sr != SR:
        n = int(len(audio) * SR / src_sr)
        audio = np.interp(np.linspace(0, len(audio), n), np.arange(len(audio)), audio)
    return audio


class _BytesWav:
    """Tiny file-like wrapper so wave can read Piper's stdout bytes."""
    def __init__(self, data): import io; self._b = io.BytesIO(data)
    def read(self, n=-1): return self._b.read(n)
    def seek(self, *a): return self._b.seek(*a)
    def tell(self): return self._b.tell()


def _tone(text: str, speaker: str) -> np.ndarray:
    """Fallback: a speaker-specific tone whose length scales with word count."""
    dur = max(1.4, 0.38 * len(text.split()))
    t = np.linspace(0, dur, int(dur * SR), endpoint=False)
    freq = 200.0 if speaker == "ADVISOR" else 320.0
    env = np.minimum(1.0, np.minimum(t / 0.05, (dur - t) / 0.05))  # fade in/out
    return (0.2 * np.sin(2 * np.pi * freq * t) * env).astype(np.float32)


def render_call(call: dict, use_piper: bool) -> dict:
    left, right = [], []           # advisor channel, customer channel
    utterances, cursor = [], 0.0
    for idx, turn in enumerate(call["turns"]):
        spk = turn["speaker"]
        if use_piper:
            voice = os.getenv("PIPER_VOICE_ADVISOR") if spk == "ADVISOR" else os.getenv("PIPER_VOICE_CUSTOMER")
            seg = _speak_piper(turn["text"], voice)
        else:
            seg = _tone(turn["text"], spk)
        dur = len(seg) / SR
        gap = np.zeros(int(GAP * SR), dtype=np.float32)
        active, silent = np.concatenate([seg, gap]), np.zeros(len(seg) + len(gap), dtype=np.float32)
        if spk == "ADVISOR":
            left.append(active);  right.append(silent)
        else:
            left.append(silent);  right.append(active)
        utterances.append({
            "idx": idx, "speaker": spk,
            "start_sec": round(cursor, 2), "end_sec": round(cursor + dur, 2),
            "text": turn["text"],
        })
        cursor += dur + GAP

    stereo = np.stack([np.concatenate(left), np.concatenate(right)], axis=1)
    wav_path = OUT / f"{call['external_id']}.wav"
    sf.write(wav_path, stereo, SR, subtype="PCM_16")

    started = datetime(2026, 7, 1, 10, 0, 0) + timedelta(minutes=7 * int(call["external_id"][-2:]))
    meta = {
        "external_id": call["external_id"],
        "advisor_external_ref": call["advisor_external_ref"],
        "customer_phone": call["customer_phone"],
        "language": call["language"],
        "started_at": started.isoformat(),
        "duration_sec": round(cursor, 2),
        "audio_file": wav_path.name,
        "category": call["category"],
        "ground_truth": {"expected": call["expected"], "utterances": utterances},
    }
    (OUT / f"{call['external_id']}.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    return meta


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    calls = json.loads(SCRIPTS.read_text())
    use_piper = _piper_available()
    mode = "Piper speech" if use_piper else "tone fallback (set PIPER_VOICE_ADVISOR/CUSTOMER for real speech)"
    print(f"Rendering {len(calls)} calls with {mode}...")
    index = [render_call(c, use_piper) for c in calls]
    (OUT / "index.json").write_text(json.dumps(
        [{k: m[k] for k in ("external_id", "advisor_external_ref", "language", "category")} for m in index],
        indent=2))
    total = sum(m["duration_sec"] for m in index)
    print(f"Done. {len(index)} stereo WAVs in {OUT} ({total:.0f}s of audio).")


if __name__ == "__main__":
    main()
