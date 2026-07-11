"""Builds the analysis prompt and the JSON schema that constrains the model.

The model only ever supplies: is_sales_call, a score per rubric dimension, and
flags as {tag, quote, reason}. Severity comes from the taxonomy (not the model)
and timestamps come from grounding — so those can't be hallucinated. The schema
is passed to Ollama's `format` param, forcing structurally valid JSON.
"""
from src.analysis.taxonomy import TAGS, RUBRIC


def json_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "is_sales_call": {"type": "boolean"},
            "scores": {
                "type": "object",
                "properties": {d: {"type": "integer", "minimum": 0, "maximum": 100} for d in RUBRIC},
                "required": list(RUBRIC),
            },
            "flags": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "tag": {"type": "string", "enum": list(TAGS)},
                        "quote": {"type": "string"},
                        "reason": {"type": "string"},
                    },
                    "required": ["tag", "quote", "reason"],
                },
            },
        },
        "required": ["is_sales_call", "scores", "flags"],
    }


def build_messages(transcript_text: str) -> list[dict]:
    rubric_lines = "\n".join(f"- {d}: {v['desc']}" for d, v in RUBRIC.items())
    tag_lines = "\n".join(f"- {t}: {v['desc']}" for t, v in TAGS.items())
    system = (
        "You are a strict, fair QA reviewer for FitNova sales calls. You score "
        "advisor performance and flag issues. You are grounded and conservative: "
        "you NEVER invent a flag. Every flag's `quote` MUST be copied verbatim "
        "from a line in the transcript. If you are not sure an issue occurred, do "
        "not flag it. First decide if this is a genuine sales conversation; if it "
        "is a wrong number, internal, or non-sales call, set is_sales_call=false "
        "and return empty flags and neutral scores.\n\n"
        f"Score each dimension 0-100:\n{rubric_lines}\n\n"
        f"Flag only these issues, using the exact tag:\n{tag_lines}"
    )
    user = (
        "Review this transcript. Return JSON matching the schema. For each flag, "
        "copy the offending line into `quote` exactly.\n\n"
        f"TRANSCRIPT:\n{transcript_text}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
