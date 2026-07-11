# Plan — Upload a Call Recording from the Dashboard

Goal: let a user drop an audio file into the dashboard, have it run the full
existing pipeline (ingest → transcribe → diarise → redact → score → flag → store),
and land on the call-detail view when it's done — no CLI, no folder drop.

This reuses everything already built. We are adding **one ingestion adapter, one
API endpoint, and one modal**. The pipeline, storage, scoring, and grounding are
untouched.

---

## 1. What already exists (and stays as-is)

- `process_call(raw, transcriber, analyzer)` in [src/pipeline.py](../src/pipeline.py) — the whole loop, idempotent, resumable, status-per-stage.
- `RawCall` contract in [src/models.py](../src/models.py) — every source normalises into this.
- `upsert_call` dedup on `dedup_key` (unique index) in [src/db.py](../src/db.py) — a call is never double-processed.
- `WhisperTranscriber` in [src/transcription/whisper_transcriber.py](../src/transcription/whisper_transcriber.py) — real ASR + channel diarisation, mono fallback.
- Read/act API + static host in [src/api.py](../src/api.py); dashboard in [frontend/index.html](../frontend/index.html).

The upload path is just a **new way to produce a `RawCall`** plus a trigger to
run `process_call` on it. That's the point of the source-agnostic design.

---

## 2. Key design decision: transcriber mode

The demo default is `TRANSCRIBER=mock`, which reads *ground-truth* transcripts and
**cannot transcribe a real uploaded audio file** (there is no ground truth for it).

**Decision:** an uploaded call is always processed with the **Whisper** transcriber,
regardless of the server's `TRANSCRIBER` env, and the **Ollama** analyzer if
available, else the deterministic `MockAnalyzer` (which works on any transcript).

- The endpoint constructs `WhisperTranscriber()` on demand (lazy import already in place).
- If `faster-whisper` / model weights are missing, return a clear 503 ("real transcription not available on this host") rather than a stack trace.
- Trade-off to note in the writeup: Whisper on CPU is slow (tens of seconds to minutes for `small`). That drives the async decision below.

---

## 3. Backend

### 3a. New ingestion adapter — `UploadSource`
File: `src/ingestion/upload_source.py`

A tiny `CallSource` subclass (mirrors `FolderSource`) that turns one saved upload
+ its form metadata into a single `RawCall`:

- Save the uploaded bytes to `data/uploads/<uuid>.<ext>`.
- `dedup_key = audio_hash(path)` (reuse `CallSource.audio_hash`) so re-uploading the identical file is a no-op — idempotency for free.
- `external_id = "UP-" + dedup_key[:12]` (stable, human-visible, unique).
- `advisor_external_ref` from the form (dropdown value).
- `started_at = now()`, `duration_sec` read from the file via `soundfile`, `language` optional (let Whisper auto-detect → leave `None`).
- Register it in `get_source()` as `kind="upload"` for symmetry.

### 3b. New endpoint — `POST /api/calls/upload`
In [src/api.py](../src/api.py), accept `multipart/form-data`:

| field | required | notes |
|---|---|---|
| `file` | yes | `UploadFile`; validate extension in `.wav/.mp3/.m4a/.flac` and size cap (e.g. 50 MB) |
| `advisor_external_ref` | yes | must exist in `advisors`; else 400 |
| `customer_phone` | no | redacted before storage (existing `redact_phone`) |
| `language` | no | hint; default auto-detect |

Flow:
1. Validate file type/size and advisor. Save bytes via `UploadSource`.
2. `raw = next(UploadSource(...).fetch())`.
3. Kick off `process_call(raw, WhisperTranscriber(), get_analyzer())` in a **FastAPI `BackgroundTasks`** (see §4).
4. Return `202 { "external_id": raw.external_id, "status": "INGESTED" }` immediately.

Because `upsert_call` runs first and writes `INGESTED`, the frontend can poll
`GET /api/calls/{external_id}` right away and watch the status advance.

### 3c. Status is already surfaced
No schema change. `status` moves `INGESTED → TRANSCRIBED → STORED`
(or `SKIPPED_NON_SALES` / `FAILED`) exactly as the batch path. `api_call_detail`
already returns `status`, so polling needs no new endpoint.

---

## 4. Sync vs async — go async

Whisper is too slow to block an HTTP request cleanly. Use `BackgroundTasks`:

- Endpoint returns `202` after ingest; processing continues in-process.
- Frontend polls `/api/calls/{external_id}` every ~2 s until `status ∈ {STORED, SKIPPED_NON_SALES, FAILED}`.
- On `FAILED`, `error` is already stored and returned — show it.

> Note for the writeup: `BackgroundTasks` is in-process, so a server restart mid-job
> loses the job (call stays at its last written status and can be re-run — resume
> is already supported). A production version swaps this for a real queue
> (Celery/RQ/Arq). Calling this out is honest and cheap.

---

## 5. Frontend (`frontend/index.html`)

Single React file, no build step — keep it that way.

- **Trigger:** an "Upload call" button in the top bar (visible to all personas, or gate to Advisor/Lead).
- **Modal `UploadModal`:**
  - File input (drag-or-pick), advisor `<select>` populated from `GET /api/advisors`, optional customer phone + language.
  - Submit → `fetch("/api/calls/upload", {method:"POST", body: FormData})`.
  - On `202`, switch to a **processing state**: poll `/api/calls/{external_id}`, show a stepper reflecting `INGESTED → TRANSCRIBED → STORED`.
  - On terminal status: close modal and `open(external_id, role)` to reuse the existing `CallDetail` view. On `FAILED`, show `error`.
- Reuse existing styles (`.nav-item`, chips, `QualityBar`); add ~1 modal block. No new deps.

---

## 6. Edge cases to handle (maps to the assignment's edge-case list)

| Case | Handling |
|---|---|
| Non-audio / bad extension | 400 before saving |
| Oversized file | 413 / size cap |
| Duplicate upload (same bytes) | `dedup_key` hash → `upsert_call` no-op, returns existing call |
| Mono recording | Whisper mono fallback → `diarization_confident=false` (already shown in detail view) |
| Hindi-English code-switch | Whisper auto-detect language; grounding is language-agnostic (fuzzy quote match) |
| Non-sales call | Analyzer sets `is_sales_call=false` → `SKIPPED_NON_SALES` |
| PII | `redact()` runs in pipeline before any storage — unchanged |
| Whisper unavailable | 503 with a clear message |
| Processing crash | `FAILED` + stored `error`, surfaced in UI; re-run resumes |

---

## 7. Files touched

- **New:** `src/ingestion/upload_source.py`
- **Edit:** `src/api.py` (endpoint + `BackgroundTasks`), `src/ingestion/folder_source.py` (`get_source` gains `"upload"`)
- **Edit:** `frontend/index.html` (button + `UploadModal` + polling)
- **New dir:** `data/uploads/` (gitignored)
- **Edit:** `README.md` (document upload flow + that it forces Whisper), `.gitignore`

No changes to `models.py`, `db.py`, `pipeline.py`, `analysis/*` — the whole value
of the abstraction.

---

## 8. Build order

1. `UploadSource` + register in `get_source`.
2. `POST /api/calls/upload` (sync first, `mock`/small file, to prove the wire).
3. Switch endpoint to `BackgroundTasks` + force Whisper.
4. `UploadModal` + polling in the dashboard.
5. Edge-case guards (validation, 503, dedup) + README.

**Definition of done:** pick an audio file in the dashboard → watch the stepper →
land on its scored, flagged call-detail page, with the row also visible in the
advisor/team/org roll-ups. One real call, full loop, from the browser.
