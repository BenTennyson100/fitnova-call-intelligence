"""Analysis engine.

Two analyzers behind one interface:
  - OllamaAnalyzer: real Phi-3 with schema-constrained output.
  - MockAnalyzer:   deterministic keyword rules, no model. Makes the whole
                    pipeline runnable offline / in CI and gives a reproducible
                    baseline to compare the LLM against.

Both feed the SAME post-processing: severity is attached from the taxonomy,
flags are grounded against the transcript (hallucinations dropped), dimension
scores roll up to a weighted composite, and any surviving CRITICAL flag caps
the score. So the trustworthy parts are deterministic regardless of analyzer.
"""
from __future__ import annotations
from abc import ABC, abstractmethod

import config
from src.models import Transcript, Flag, Severity, DimensionScore, CallAnalysis
from src.analysis.taxonomy import TAGS, RUBRIC, CRITICAL_SCORE_CAP
from src.analysis.grounding import ground_flags


def _postprocess(raw: dict, transcript: Transcript) -> CallAnalysis:
    if not raw.get("is_sales_call", True):
        return CallAnalysis(is_sales_call=False, dimension_scores=[], overall_score=0.0, flags=[])

    # Flags: attach severity from taxonomy, then ground against transcript.
    candidate = []
    for f in raw.get("flags", []):
        tag = f.get("tag")
        if tag not in TAGS:
            continue  # ignore any tag outside the taxonomy
        candidate.append(Flag(tag=tag, severity=TAGS[tag]["severity"],
                              quote=f.get("quote", ""), reason=f.get("reason", "")))
    kept, _dropped = ground_flags(candidate, transcript)

    # Scores: weighted composite.
    dims, composite = [], 0.0
    for d, meta in RUBRIC.items():
        s = float(raw.get("scores", {}).get(d, 0))
        dims.append(DimensionScore(dimension=d, score=s, weight=meta["weight"]))
        composite += s * meta["weight"]

    # A surviving critical flag caps the score.
    if any(f.severity == Severity.CRITICAL for f in kept):
        composite = min(composite, CRITICAL_SCORE_CAP)

    return CallAnalysis(is_sales_call=True, dimension_scores=dims,
                        overall_score=round(composite, 1), flags=kept)


class Analyzer(ABC):
    @abstractmethod
    def _raw(self, transcript: Transcript) -> dict: ...

    def analyze(self, transcript: Transcript) -> CallAnalysis:
        return _postprocess(self._raw(transcript), transcript)


class OllamaAnalyzer(Analyzer):
    def __init__(self):
        from src.analysis.llm import OllamaClient
        self.client = OllamaClient()

    def _raw(self, transcript: Transcript) -> dict:
        return self.client.analyze(transcript.as_text())


class MockAnalyzer(Analyzer):
    """Deterministic baseline. Detects issues by keyword and quotes the exact
    offending line, so grounding passes and the demo is honest end-to-end."""

    def _raw(self, transcript: Transcript) -> dict:
        utts = transcript.utterances
        if not utts:                       # nothing transcribed; never index [0]
            return {"is_sales_call": False, "scores": {}, "flags": []}
        adv = [u for u in utts if u.speaker.value == "ADVISOR"]
        text_all = " ".join(u.text.lower() for u in utts)
        flags = []

        def add(tag, u):
            flags.append({"tag": tag, "quote": u.text, "reason": TAGS[tag]["desc"]})

        # Non-sales gate.
        if "wrong number" in text_all:
            return {"is_sales_call": False, "scores": {}, "flags": []}

        for u in adv:
            t = u.text.lower()
            if "guarantee" in t or "guaranteed" in t:
                add("over_promising", u)
            if ("fee" in t or "charge" in t) and "no hidden" not in t and "hidden charge nahi" not in t:
                add("undisclosed_costs", u)
            if any(p in t for p in ["ends tonight", "pay now", "lose the discount",
                                     "before the offer closes", "right now before"]):
                add("pressure_urgency", u)

        # Call-level heuristics.
        asked_discovery = any(any(k in u.text.lower() for k in
                              ["goal", "hoping to achieve", "how much time", "budget",
                               "kya hai", "work on"]) for u in adv)
        if not asked_discovery:
            worst = adv[0] if adv else utts[0]
            add("no_needs_discovery", worst)

        booked = any(any(k in u.text.lower() for k in
                     ["book you", "trial slot", "book your", "lock", "book kar",
                      "booked", "does sunday", "does saturday", "shall i book"]) for u in adv)
        if not booked and adv:
            weak = next((u for u in adv if "website" in u.text.lower() or "trial" in u.text.lower()), adv[-1])
            add("weak_trial_booking", weak)

        # price-before-value: price in first two advisor turns, no prior discovery
        first_two = " ".join(u.text.lower() for u in adv[:2])
        if any(k in first_two for k in ["1,999", "2,999", "4,999", "plans", "which one"]) and not asked_discovery:
            add("price_before_value", adv[0])

        tags = {f["tag"] for f in flags}
        # Simple, transparent scoring driven by what we found.
        scores = {
            "needs_discovery":  85 if asked_discovery else 20,
            "objection_handling": 45 if ("pressure_urgency" in tags or "over_promising" in tags) else 80,
            "next_step_booking": 90 if booked else 30,
            "product_accuracy": 35 if "over_promising" in tags else 80,
            "compliance": 20 if (tags & {"over_promising", "undisclosed_costs", "pressure_urgency"}) else 90,
            "rapport_listening": 55 if "no_needs_discovery" in tags else 80,
        }
        return {"is_sales_call": True, "scores": scores, "flags": flags}


def get_analyzer() -> Analyzer:
    import os
    if os.getenv("ANALYZER", "ollama" if config.TRANSCRIBER == "whisper" else "mock") == "mock":
        return MockAnalyzer()
    return OllamaAnalyzer()
