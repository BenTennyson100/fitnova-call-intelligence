"""Read/act API over the Mongo data, and static host for the dashboard.

Endpoints are shaped for the three personas:
  /api/org, /api/teams, /api/advisors   -> roll-ups (Director / Team Lead)
  /api/flag-distribution                -> what's going wrong org-wide
  /api/calls[?advisor_id&team_id]       -> call list (filtered per persona)
  /api/calls/{external_id}              -> full call (transcript + flags)
  POST .../flags/{i}/contest|resolve    -> the feedback loop
"""
from __future__ import annotations
from pathlib import Path

from fastapi import (FastAPI, HTTPException, UploadFile, File, Form,
                     BackgroundTasks)
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from src.db import (get_db, advisor_stats, team_stats, org_stats,
                    contest_flag, resolve_flag)
from src.ingestion.upload_source import UploadSource, ALLOWED_EXT

app = FastAPI(title="FitNova Call Intelligence")
FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "index.html"


def _advisors_map(db):
    return {a["_id"]: a for a in db.advisors.find()}


def _call_summary(c, amap):
    adv = amap.get(c.get("advisor_id"), {})
    flags = c.get("flags", [])
    sev_rank = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}
    top = max((f["severity"] for f in flags), key=lambda s: sev_rank.get(s, 0), default=None)
    return {
        "external_id": c["external_id"],
        "advisor_id": c.get("advisor_id"),
        "advisor_name": adv.get("name"),
        "team_id": c.get("team_id"),
        "started_at": c["started_at"].isoformat() if c.get("started_at") else None,
        "duration_sec": c.get("duration_sec"),
        "status": c["status"],
        "language": c.get("language"),
        "overall": (c.get("scores") or {}).get("__overall__"),
        "n_flags": len(flags),
        "top_severity": top,
    }


@app.get("/api/org")
def api_org():
    return org_stats(get_db())[0]


@app.get("/api/teams")
def api_teams():
    return team_stats(get_db())


@app.get("/api/advisors")
def api_advisors():
    return advisor_stats(get_db())


@app.get("/api/flag-distribution")
def api_flag_distribution():
    db = get_db()
    pipe = [
        {"$match": {"status": "STORED"}},
        {"$unwind": "$flags"},
        {"$group": {"_id": {"tag": "$flags.tag", "severity": "$flags.severity"},
                    "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
    ]
    return [{"tag": r["_id"]["tag"], "severity": r["_id"]["severity"], "count": r["count"]}
            for r in db.calls.aggregate(pipe)]


@app.get("/api/calls")
def api_calls(advisor_id: int | None = None, team_id: int | None = None):
    db = get_db()
    q = {}
    if advisor_id is not None:
        q["advisor_id"] = advisor_id
    if team_id is not None:
        q["team_id"] = team_id
    amap = _advisors_map(db)
    calls = db.calls.find(q).sort("started_at", 1)
    return [_call_summary(c, amap) for c in calls]


@app.get("/api/calls/{external_id}/status")
def api_call_status(external_id: str):
    """Tiny payload for polling — just the fields the upload modal watches, so a
    2-second poll doesn't refetch the whole transcript each time."""
    db = get_db()
    c = db.calls.find_one({"external_id": external_id}, {"status": 1, "error": 1})
    if not c:
        raise HTTPException(404, "call not found")
    return {"external_id": external_id, "status": c["status"], "error": c.get("error")}


@app.get("/api/calls/{external_id}")
def api_call_detail(external_id: str):
    db = get_db()
    c = db.calls.find_one({"external_id": external_id})
    if not c:
        raise HTTPException(404, "call not found")
    amap = _advisors_map(db)
    adv = amap.get(c.get("advisor_id"), {})
    return {
        "external_id": c["external_id"],
        "advisor_name": adv.get("name"),
        "team_id": c.get("team_id"),
        "status": c["status"],
        "error": c.get("error"),
        "language": c.get("language"),
        "duration_sec": c.get("duration_sec"),
        "is_sales_call": c.get("is_sales_call"),
        "customer_ref": c.get("customer_ref"),
        "diarization_confident": (c.get("transcript") or {}).get("diarization_confident"),
        "scores": c.get("scores") or {},
        "flags": c.get("flags", []),
        "utterances": (c.get("transcript") or {}).get("utterances", []),
    }


class ContestBody(BaseModel):
    note: str


class ResolveBody(BaseModel):
    resolution: str   # UPHELD | OVERTURNED


def _call_id(db, external_id: str):
    c = db.calls.find_one({"external_id": external_id}, {"_id": 1})
    if not c:
        raise HTTPException(404, "call not found")
    return c["_id"]


@app.post("/api/calls/{external_id}/flags/{flag_index}/contest")
def api_contest(external_id: str, flag_index: int, body: ContestBody):
    db = get_db()
    contest_flag(db, _call_id(db, external_id), flag_index, body.note)
    return {"ok": True}


@app.post("/api/calls/{external_id}/flags/{flag_index}/resolve")
def api_resolve(external_id: str, flag_index: int, body: ResolveBody):
    if body.resolution not in ("UPHELD", "OVERTURNED"):
        raise HTTPException(400, "resolution must be UPHELD or OVERTURNED")
    db = get_db()
    resolve_flag(db, _call_id(db, external_id), flag_index, body.resolution)
    return {"ok": True}


MAX_UPLOAD_BYTES = 50 * 1024 * 1024   # 50 MB


_upload_transcriber = None


def _get_upload_transcriber():
    """Load the Whisper model once and reuse it. Constructing WhisperTranscriber
    reloads the model from disk (seconds), so caching turns every upload after
    the first into transcription-only latency."""
    global _upload_transcriber
    if _upload_transcriber is None:
        from src.transcription.whisper_transcriber import WhisperTranscriber
        _upload_transcriber = WhisperTranscriber()
    return _upload_transcriber


def _process_upload(raw):
    """Background job: run the full pipeline. Uploads always use Whisper — the
    `mock` transcriber reads ground-truth transcripts and cannot handle real
    audio. Analyzer follows the server's config (Ollama if enabled, else the
    deterministic MockAnalyzer, which works on any transcript)."""
    from src.analysis.engine import get_analyzer
    from src.pipeline import process_call
    process_call(raw, _get_upload_transcriber(), get_analyzer())


@app.post("/api/calls/upload", status_code=202)
async def api_upload(background: BackgroundTasks,
                     file: UploadFile = File(...),
                     advisor_external_ref: str = Form(...),
                     customer_phone: str | None = Form(None),
                     language: str | None = Form(None)):
    db = get_db()

    # 1. Validate advisor exists (else the call has no team/org to roll up into).
    if not db.advisors.find_one({"external_ref": advisor_external_ref}):
        raise HTTPException(400, f"unknown advisor '{advisor_external_ref}'")

    # 2. Validate file type.
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXT)}")

    # 3. Read with a size cap.
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"file exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")
    if not data:
        raise HTTPException(400, "empty file")

    # 4. Fail fast if real transcription isn't available on this host. Use
    #    find_spec (not import) — importing faster-whisper pulls in heavy native
    #    libs (~seconds) and would block the event loop on the request path; the
    #    real import happens in the background task, where slowness is expected.
    import importlib.util
    if importlib.util.find_spec("faster_whisper") is None:
        raise HTTPException(503, "real transcription (faster-whisper) is not installed on this host")

    # 5. Persist + normalise into a RawCall.
    saved = UploadSource.save_bytes(data, ext)
    raw = next(UploadSource(saved, advisor_external_ref,
                            customer_phone=customer_phone or None,
                            language=language or None).fetch())

    # 6. Ingest synchronously so the row exists for immediate polling; if this
    #    exact audio was already uploaded, dedup returns the existing call.
    from src.db import upsert_call
    from src.redaction import redact_phone
    _id, status = upsert_call(db, raw, redact_phone(raw.customer_phone))
    if status in ("STORED", "SKIPPED_NON_SALES"):
        return {"external_id": raw.external_id, "status": status, "duplicate": True}

    # 7. Run transcription + analysis in the background; frontend polls status.
    background.add_task(_process_upload, raw)
    return {"external_id": raw.external_id, "status": "INGESTED"}


@app.get("/", response_class=HTMLResponse)
def index():
    if FRONTEND.exists():
        return FRONTEND.read_text(encoding="utf-8")
    return "<h1>Frontend not built yet.</h1>"
