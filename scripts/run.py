"""Run the whole loop: ingest a source, process every call, print a summary.

    python scripts/run.py                 # process all calls in data/calls
    TRANSCRIBER=whisper ANALYZER=ollama python scripts/run.py   # real models
"""
from __future__ import annotations
import logging, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingestion.folder_source import get_source
from src.transcription.whisper_transcriber import get_transcriber
from src.analysis.engine import get_analyzer
from src.pipeline import process_call

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main():
    source = get_source("folder", folder="data/calls")
    transcriber = get_transcriber()
    analyzer = get_analyzer()
    print(f"Transcriber={type(transcriber).__name__}  Analyzer={type(analyzer).__name__}\n")

    counts = {}
    for raw in source.fetch():
        status = process_call(raw, transcriber, analyzer)
        counts[status] = counts.get(status, 0) + 1
    print("\nSummary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    main()
