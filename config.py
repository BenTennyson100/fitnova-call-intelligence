"""Central config. Everything is env-overridable so the same code runs
locally or in CI without edits."""
import os
from dotenv import load_dotenv

load_dotenv()

# --- Database (MongoDB) ---
# Use "mock" to run against an in-memory mongomock instance (tests/CI).
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "fitnova")

# --- Transcription ---
# "mock" reads ground-truth transcripts (no models needed, fast offline demo).
# "whisper" runs faster-whisper on the real audio.
TRANSCRIBER = os.getenv("TRANSCRIBER", "mock")
# tiny|base|small|medium|large-v3. Default "base": ~3x faster than "small" on CPU
# and a much smaller download. WHISPER_MODEL=tiny for max speed; small+ for accuracy.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "auto")    # auto -> cuda if present else cpu

# --- Analysis (local Ollama + Phi-3) ---
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "phi3:14b")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.1"))

# --- Grounding ---
# Min fuzzy-match ratio for a flag's quote to count as present in the
# transcript. Below this, the flag is treated as hallucinated and dropped.
QUOTE_MATCH_THRESHOLD = float(os.getenv("QUOTE_MATCH_THRESHOLD", "0.82"))
