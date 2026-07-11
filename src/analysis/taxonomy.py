"""The issue-tag taxonomy and the scoring rubric — the definitions of 'good'.

Kept as data (not prose) so the same source of truth drives the LLM prompt,
the validator, and the dashboards. Adjust weights/severities here and the whole
system follows.
"""
from src.models import Severity

# ── Issue tags. Each: severity + a one-line definition the model is held to. ──
TAGS: dict[str, dict] = {
    "over_promising": {
        "severity": Severity.CRITICAL,
        "desc": "Guarantees a specific outcome (weight loss, results) that cannot be assured.",
    },
    "undisclosed_costs": {
        "severity": Severity.CRITICAL,
        "desc": "Mentions or implies fees/charges that were not disclosed up front, or hides them until after payment.",
    },
    "no_needs_discovery": {
        "severity": Severity.HIGH,
        "desc": "Pitches a plan without asking about the customer's goals, constraints, or situation.",
    },
    "pressure_urgency": {
        "severity": Severity.HIGH,
        "desc": "Uses artificial urgency or pressure ('offer ends tonight', 'pay now or lose it') to force a decision.",
    },
    "weak_trial_booking": {
        "severity": Severity.HIGH,
        "desc": "Fails to offer/book the free trial, or is vague about it, when the customer is engaged.",
    },
    "price_before_value": {
        "severity": Severity.MEDIUM,
        "desc": "Leads with prices/plans before understanding needs or establishing value.",
    },
    "talking_over_customer": {
        "severity": Severity.MEDIUM,
        "desc": "Interrupts, dismisses, or ignores the customer's questions or concerns.",
    },
}

# ── Scoring rubric. Weights sum to 1.0. Composite = weighted mean of dims. ──
RUBRIC: dict[str, dict] = {
    "needs_discovery":  {"weight": 0.25, "desc": "Did the advisor uncover goals, budget, and constraints before pitching?"},
    "objection_handling": {"weight": 0.20, "desc": "Did they address concerns honestly rather than deflecting or pressuring?"},
    "next_step_booking": {"weight": 0.20, "desc": "Did they move the customer to a concrete next step — ideally a booked free trial?"},
    "product_accuracy": {"weight": 0.15, "desc": "Was the information about plans, pricing, and outcomes accurate and honest?"},
    "compliance":       {"weight": 0.10, "desc": "No over-promising, no hidden costs, no pressure tactics."},
    "rapport_listening": {"weight": 0.10, "desc": "Did they listen, let the customer speak, and build trust?"},
}

# A critical flag caps the overall score, so a mis-selling call can't look
# 'good' just because other dimensions scored well.
CRITICAL_SCORE_CAP = 40.0
