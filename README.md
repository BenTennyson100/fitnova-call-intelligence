# FitNova · Call Intelligence

Automated QA for sales calls. Every call is transcribed, diarised, scored against
a rubric, and flagged for issues (over-promising, undisclosed costs, pressure
tactics, weak discovery…). Results roll up for a **Sales Director**, a **Team
Leader**, and each **Advisor**, who can contest unfair flags — closing a feedback
loop that turns overturned flags into evaluation data.

Built end to end: source-agnostic ingestion → transcription + diarisation → an
analysis engine with hallucination-proof flagging → MongoDB → a React dashboard.

---

## Quickstart (one command)

**Requires:** Python 3.11+ and a local MongoDB on `localhost:27017`. No ML
models needed for the default demo.

Install MongoDB Community Server if you don't have it — `winget install
MongoDB.Server` (Windows), `brew install mongodb-community` (macOS), or your
distro's package (Linux) — and make sure it's running. Any reachable MongoDB
works: set `MONGO_URI` to point somewhere else (e.g. an Atlas cluster).

```bash
make demo
```

That installs deps, checks MongoDB is reachable, seeds the org, generates
synthetic calls, runs the full pipeline, and serves the dashboard at
**http://localhost:8000**.

Prefer to run it by hand:

```bash
pip install -r requirements.txt      # MongoDB must be running on :27017
python scripts/init_db.py            # indexes + org/teams/advisors
python scripts/generate_synthetic_calls.py
TRANSCRIBER=mock ANALYZER=mock python scripts/run.py
uvicorn src.api:app --port 8000      # open http://localhost:8000
```

On Windows (PowerShell), set the env vars like this instead:

```powershell
$env:TRANSCRIBER='mock'; $env:ANALYZER='mock'; python scripts/run.py
```

---

## What is real vs mocked

The **entire system is real** — pipeline, idempotent status machine, PII
redaction, quote-grounding, the scoring rubric, the flag taxonomy, MongoDB
storage, roll-up aggregations, the API, the dashboard, and the contest/feedback
loop all run for real.

Two components are **swappable** so the demo runs with zero setup, and flip to
production models with one env var:

| Component | Default (`make demo`) | Real (opt-in) |
|---|---|---|
| Call audio | Synthetic stereo calls we generate (advisor = left channel, customer = right) | Drop your own WAVs + metadata into `data/calls/` |
| Transcription | `MockTranscriber` reads the ground-truth transcript written beside each call → no ASR model | `faster-whisper`, channel-based diarisation, mono fallback |
| Analysis | `MockAnalyzer`, a deterministic keyword baseline → no LLM | Local **Phi-3 14B** via Ollama, schema-constrained JSON |

Everything after transcription and analysis is identical in both modes: the same
grounding, the same storage, the same dashboard.

### Running the real models

```bash
# 1. Transcription: faster-whisper is already in requirements; it auto-detects GPU/CPU.
# 2. Analysis: install Ollama and pull the model
ollama pull phi3:14b
# 3. Run with real models
make real          # = TRANSCRIBER=whisper ANALYZER=ollama python scripts/run.py
```

The mock and real analyzers feed the **same** post-processing (severity from the
taxonomy, quote-grounding, rubric roll-up, critical-flag cap), so the trustworthy
parts are deterministic regardless of which analyzer produced the raw output.

---

## Uploading a call from the dashboard

Click **+ Upload call** in the dashboard, pick an advisor, drop an audio file
(`wav / mp3 / m4a / flac / ogg`), and hit **Analyze call**. The file runs the
exact same pipeline as a folder-dropped call — it's just a different ingestion
adapter (`UploadSource`), which is the whole point of the source-agnostic design.

- **Transcription always uses Whisper** for uploads: the `mock` transcriber reads
  *ground-truth* transcripts written beside synthetic calls, so it can't handle a
  real audio file. The endpoint forces `WhisperTranscriber` regardless of the
  server's `TRANSCRIBER` setting, and returns a clear `503` if `faster-whisper`
  isn't installed on the host. The analyzer follows config (Ollama if enabled,
  else the deterministic `MockAnalyzer`, which works on any transcript).
- **It's async.** Whisper on CPU is slow, so the endpoint returns `202` after
  ingest and processes in the background; the modal polls call status and steps
  through `INGESTED → TRANSCRIBED → STORED`, then opens the scored call.
- **Idempotent.** The dedup key is the audio content hash, so re-uploading the
  identical file returns the existing call instead of reprocessing.
- **Production note:** background work is in-process (`BackgroundTasks`); a real
  deployment swaps this for a queue (Celery/RQ/Arq). A restart mid-job leaves the
  call at its last written status, from which a re-run resumes.

To exercise it, run the server with Whisper available:

```bash
pip install -r requirements.txt      # faster-whisper is included
uvicorn src.api:app --port 8000      # open http://localhost:8000, click "+ Upload call"
```

---

## How it works

```
Ingestion → Transcribe + Diarise → PII redaction → Sales-call gate
          → Analysis (scores + grounded flags) → MongoDB → API → Dashboard → Feedback
```

- **Ingestion is source-agnostic.** Each source maps its payload into one
  canonical `RawCall`; a new telephony/dialer/CRM/file vendor is a new adapter
  subclass, not a pipeline change. The one real adapter is `FolderSource`.
- **Idempotency** is a unique `dedup_key` index plus a status enum
  (`INGESTED→TRANSCRIBED→ANALYZED→STORED`), so a failed call resumes from its last
  good stage and no call is processed twice.
- **Flags can't be hallucinated.** The model must quote the offending line; we
  fuzzy-match that quote back to the transcript and **drop any flag whose quote
  isn't there**. Severity comes from the taxonomy, timestamps from grounding —
  neither is left to the model.
- **A critical flag caps the score**, so a mis-selling call can't look "good" on
  the strength of other dimensions.
- **Edge cases handled:** mono / poor diarisation (low-confidence fallback),
  Hindi-English code-switching, non-sales calls (gated out, not scored), PII
  (redacted before storage and before the LLM), hallucinated flags (dropped),
  vendor/API failure (retries + resumable status machine).

See `WRITEUP.md` for the design narrative, the architecture diagram, the rubric
and taxonomy, the data-model rationale, and where the system would fail.

---

## Project structure

```
fitnova-call-intelligence/
├── Makefile                     # make demo
├── config.py                    # env-driven settings
├── requirements.txt
├── data/scripts/call_scripts.json   # synthetic call test matrix (+ ground truth)
├── scripts/
│   ├── init_db.py               # indexes + seed org hierarchy
│   ├── generate_synthetic_calls.py  # scripts -> stereo WAV + ground truth
│   └── run.py                   # run the pipeline over a source
├── src/
│   ├── models.py                # canonical RawCall / Transcript / Flag contracts
│   ├── ingestion/               # CallSource interface + FolderSource adapter
│   ├── transcription/           # Mock + faster-whisper (stereo/mono)
│   ├── redaction.py             # PII redaction
│   ├── analysis/                # taxonomy, rubric, grounding, prompts, LLM, engine
│   ├── db.py                    # MongoDB layer + roll-up aggregations
│   ├── pipeline.py              # the end-to-end loop
│   └── api.py                   # FastAPI: roll-ups, call detail, feedback
└── frontend/index.html          # React dashboard (Director / Lead / Advisor)
```

---

## Adding a new call source (no pipeline changes)

```python
# src/ingestion/twilio_source.py
class TwilioSource(CallSource):
    name = "twilio"
    def fetch(self):
        for rec in self._list_recordings():          # vendor call
            yield RawCall(external_id=rec.sid, dedup_key=rec.sid,
                          advisor_external_ref=rec.agent_id,
                          audio_path=self._download(rec), customer_phone=rec.from_,
                          started_at=rec.start, source_name=self.name)
```

Register it in `get_source()` and point `run.py` at it. Everything downstream is
unchanged.

---

## Configuration

All settings are env vars (see `.env.example`): `MONGO_URI`, `MONGO_DB`,
`TRANSCRIBER` (`mock`|`whisper`), `WHISPER_MODEL`, `WHISPER_DEVICE`,
`OLLAMA_HOST`, `LLM_MODEL`, `LLM_TEMPERATURE`, `QUOTE_MATCH_THRESHOLD`.
Set `MONGO_URI=mock` to run against an in-memory MongoDB (used by the tests).

---

## Tests

The pipeline, API, and dashboard were verified end to end against an in-memory
MongoDB (idempotency, grounding, roll-ups, PII redaction, the feedback loop),
every API endpoint, and a headless render of the React app. Reproduce the
pipeline check:

```bash
MONGO_URI=mock TRANSCRIBER=mock ANALYZER=mock python scripts/run.py
```
