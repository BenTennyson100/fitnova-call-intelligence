"""Ollama client. Uses schema-constrained output (`format=<json schema>`) so a
14B model returns valid JSON instead of prose we have to salvage. Includes
retries with backoff for transient local-server hiccups."""
from __future__ import annotations
import json, time

import config
from src.analysis.prompts import build_messages, json_schema


class OllamaClient:
    def __init__(self):
        import ollama
        self._client = ollama.Client(host=config.OLLAMA_HOST)

    def analyze(self, transcript_text: str, retries: int = 3) -> dict:
        messages = build_messages(transcript_text)
        schema = json_schema()
        last = None
        for attempt in range(retries):
            try:
                resp = self._client.chat(
                    model=config.LLM_MODEL,
                    messages=messages,
                    format=schema,                       # <- constrains generation
                    options={"temperature": config.LLM_TEMPERATURE},
                )
                return json.loads(resp["message"]["content"])
            except Exception as e:                       # noqa: BLE001
                last = e
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Ollama analyze failed after {retries} tries: {last}")
