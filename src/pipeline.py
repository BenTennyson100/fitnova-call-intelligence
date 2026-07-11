"""End-to-end pipeline for a single call.

Each stage writes immediately (single-document atomic updates in Mongo), so a
failure in analysis doesn't lose the transcript, and a re-run resumes from the
last good status. Combined with the unique dedup_key index, a call is never
double-processed.
"""
from __future__ import annotations
import logging

from src.db import (get_db, upsert_call, set_status, save_transcript, save_analysis)
from src.models import RawCall
from src.redaction import redact, redact_phone

log = logging.getLogger("pipeline")


def process_call(raw: RawCall, transcriber, analyzer, force: bool = False) -> str:
    db = get_db()
    customer_ref = redact_phone(raw.customer_phone)

    # 1. Ingest (idempotent). Resume from wherever this call already is.
    call_id, status = upsert_call(db, raw, customer_ref)
    if status in ("STORED", "SKIPPED_NON_SALES") and not force:
        log.info(f"{raw.external_id}: already {status}, skipping")
        return status

    try:
        # 2. Transcribe + diarise.
        transcript = transcriber.transcribe(raw.audio_path)
        # 3. Redact PII before anything is stored or sent onward.
        for u in transcript.utterances:
            u.text = redact(u.text)
        save_transcript(db, call_id, transcript)
        set_status(db, call_id, "TRANSCRIBED")

        # 3b. Empty transcript = nothing to score. Whisper returns no utterances
        # for silence, music/tones, or audio with no intelligible speech. Fail
        # with a clear, human reason instead of crashing downstream.
        if not transcript.utterances:
            msg = ("No speech detected in the recording. The audio may be silent, "
                   "music or tones, in an unsupported format, or too noisy to transcribe.")
            set_status(db, call_id, "FAILED", error=msg)
            log.info(f"{raw.external_id}: empty transcript -> FAILED")
            return "FAILED"

        # 4. Analyse (scores + grounded flags).
        analysis = analyzer.analyze(transcript)
        save_analysis(db, call_id, analysis)
        if not analysis.is_sales_call:
            set_status(db, call_id, "SKIPPED_NON_SALES")
            log.info(f"{raw.external_id}: non-sales call, skipped scoring")
            return "SKIPPED_NON_SALES"
        set_status(db, call_id, "STORED")
        log.info(f"{raw.external_id}: STORED score={analysis.overall_score} flags={len(analysis.flags)}")
        return "STORED"

    except Exception as e:  # noqa: BLE001
        log.exception(f"{raw.external_id}: failed")
        set_status(db, call_id, "FAILED", error=str(e))
        return "FAILED"
