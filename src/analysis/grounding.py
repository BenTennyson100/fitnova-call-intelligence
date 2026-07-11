"""Quote grounding — the anti-hallucination gate.

Every flag must cite an exact line from the transcript. We verify that the
cited quote actually appears (fuzzy match, to tolerate minor whitespace/case).
A flag whose quote isn't found is treated as invented and dropped. This is the
core defence against a small model fabricating issues.
"""
from __future__ import annotations
from rapidfuzz import fuzz

import config
from src.models import Transcript, Flag


def ground_flags(flags: list[Flag], transcript: Transcript) -> tuple[list[Flag], list[Flag]]:
    """Returns (kept, dropped). Kept flags are annotated with the matched
    utterance idx and timestamp so the dashboard can jump to the moment."""
    kept, dropped = [], []
    for f in flags:
        best_idx, best_score, best_u = None, 0.0, None
        for u in transcript.utterances:
            score = fuzz.partial_ratio(f.quote.lower(), u.text.lower()) / 100.0
            if score > best_score:
                best_idx, best_score, best_u = u.idx, score, u
        if best_score >= config.QUOTE_MATCH_THRESHOLD:
            f.grounded = True
            f.utterance_idx = best_idx
            f.timestamp_sec = best_u.start_sec
            kept.append(f)
        else:
            f.grounded = False
            dropped.append(f)
    return kept, dropped
