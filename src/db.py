"""MongoDB storage layer.

Data model:
  - orgs / teams / advisors : small reference collections for the hierarchy.
  - calls : one rich document per call. Transcript, scores and flags are
            EMBEDDED, because they belong to the call and are read together.
            team_id / org_id are denormalised onto each call at ingest so
            roll-ups are single-collection $group pipelines (no $lookup).

Idempotency is a unique index on dedup_key: re-ingesting a call is a no-op and
the pipeline resumes from the stored status.
"""
from __future__ import annotations
from datetime import datetime, timezone

from pymongo import MongoClient, ASCENDING

import config
from src.models import RawCall, Transcript, CallAnalysis

_client = None


def get_client():
    """Cached singleton so all callers share one connection pool (and, for
    mongomock, one in-memory store)."""
    global _client
    if _client is None:
        if config.MONGO_URI == "mock":
            import mongomock
            _client = mongomock.MongoClient()
        else:
            _client = MongoClient(config.MONGO_URI)
    return _client


def get_db():
    return get_client()[config.MONGO_DB]


def now():
    return datetime.now(timezone.utc)


def ensure_indexes(db):
    db.calls.create_index([("dedup_key", ASCENDING)], unique=True)   # idempotency
    db.calls.create_index([("advisor_id", ASCENDING)])
    db.calls.create_index([("status", ASCENDING)])
    db.advisors.create_index([("external_ref", ASCENDING)], unique=True)


# -- ingest ------------------------------------------------------------------
def _advisor_context(db, external_ref: str):
    a = db.advisors.find_one({"external_ref": external_ref})
    if not a:
        return None, None, None
    return a["_id"], a.get("team_id"), a.get("org_id")


def upsert_call(db, raw: RawCall, customer_ref: str) -> tuple:
    """Idempotent. Returns (call_id, status). New calls start at INGESTED;
    existing calls return their current status so we can resume."""
    advisor_id, team_id, org_id = _advisor_context(db, raw.advisor_external_ref)
    db.calls.update_one(
        {"dedup_key": raw.dedup_key},
        {"$setOnInsert": {
            "external_id": raw.external_id,
            "dedup_key": raw.dedup_key,
            "source_name": raw.source_name,
            "advisor_id": advisor_id,
            "team_id": team_id,
            "org_id": org_id,
            "advisor_external_ref": raw.advisor_external_ref,
            "customer_ref": customer_ref,
            "started_at": raw.started_at,
            "duration_sec": raw.duration_sec,
            "audio_path": raw.audio_path,
            "language": raw.language,
            "status": "INGESTED",
            "is_sales_call": None,
            "error": None,
            "transcript": None,
            "scores": None,
            "flags": [],
            "created_at": now(),
            "updated_at": now(),
        }},
        upsert=True,
    )
    doc = db.calls.find_one({"dedup_key": raw.dedup_key}, {"status": 1})
    return doc["_id"], doc["status"]


def set_status(db, call_id, status: str, error: str | None = None):
    db.calls.update_one({"_id": call_id},
                        {"$set": {"status": status, "error": error, "updated_at": now()}})


def save_transcript(db, call_id, t: Transcript):
    db.calls.update_one({"_id": call_id}, {"$set": {
        "transcript": {
            "language": t.language,
            "diarization_confident": t.diarization_confident,
            "utterances": [
                {"idx": u.idx, "speaker": u.speaker.value, "start_sec": u.start_sec,
                 "end_sec": u.end_sec, "text": u.text}
                for u in t.utterances
            ],
        },
        "language": t.language,
        "updated_at": now(),
    }})


def save_analysis(db, call_id, a: CallAnalysis):
    scores = {d.dimension: {"score": d.score, "weight": d.weight, "rationale": d.rationale}
              for d in a.dimension_scores}
    scores["__overall__"] = a.overall_score      # flat number for easy $avg
    flags = [{
        "flag_index": i,
        "id": f"{call_id}#{i}",
        "tag": f.tag,
        "severity": f.severity.value,
        "utterance_idx": f.utterance_idx,
        "timestamp_sec": f.timestamp_sec,
        "quote": f.quote,
        "reason": f.reason,
        "grounded": f.grounded,
        "status": "ACTIVE",
        "disputes": [],
    } for i, f in enumerate(a.flags)]
    db.calls.update_one({"_id": call_id}, {"$set": {
        "is_sales_call": a.is_sales_call,
        "scores": scores,
        "flags": flags,
        "updated_at": now(),
    }})


# -- feedback loop -----------------------------------------------------------
def _mutate_flag(db, call_id, flag_index: int, fn):
    """Read-modify-write on one embedded flag. Portable and simple; disputes
    are human-paced so contention isn't a concern. (Production could use
    arrayFilters for a single atomic update.)"""
    doc = db.calls.find_one({"_id": call_id}, {"flags": 1})
    flags = doc["flags"]
    fn(flags[flag_index])
    db.calls.update_one({"_id": call_id},
                        {"$set": {"flags": flags, "updated_at": now()}})


def contest_flag(db, call_id, flag_index: int, note: str):
    def fn(f):
        f["status"] = "CONTESTED"
        f["disputes"].append({"advisor_note": note, "created_at": now(),
                              "resolution": None, "resolver": None, "resolved_at": None})
    _mutate_flag(db, call_id, flag_index, fn)


def resolve_flag(db, call_id, flag_index: int, resolution: str, resolver: str = "team_lead"):
    """resolution: 'UPHELD' or 'OVERTURNED'. Overturned flags become labelled
    data for prompt/threshold tuning."""
    def fn(f):
        f["status"] = resolution
        for d in reversed(f["disputes"]):
            if d.get("resolution") is None:
                d.update(resolution=resolution, resolver=resolver, resolved_at=now())
                break
    _mutate_flag(db, call_id, flag_index, fn)


# -- roll-ups (dashboard sources) --------------------------------------------
def _avg_by(db, key: str):
    pipe = [
        {"$match": {"status": "STORED", "scores.__overall__": {"$ne": None}}},
        {"$group": {"_id": f"${key}",
                    "avg_score": {"$avg": "$scores.__overall__"},
                    "n_calls": {"$sum": 1}}},
    ]
    return {r["_id"]: r for r in db.calls.aggregate(pipe)}


def advisor_stats(db) -> list:
    agg = _avg_by(db, "advisor_id")
    out = []
    for a in db.advisors.find():
        r = agg.get(a["_id"])
        out.append({"advisor_id": a["_id"], "name": a["name"], "team_id": a.get("team_id"),
                    "external_ref": a.get("external_ref"),
                    "avg_score": round(r["avg_score"], 1) if r else None,
                    "n_calls": r["n_calls"] if r else 0})
    return sorted(out, key=lambda x: (x["avg_score"] is None, -(x["avg_score"] or 0)))


def team_stats(db) -> list:
    agg = _avg_by(db, "team_id")
    out = []
    for t in db.teams.find():
        r = agg.get(t["_id"])
        out.append({"team_id": t["_id"], "name": t["name"], "org_id": t.get("org_id"),
                    "avg_score": round(r["avg_score"], 1) if r else None,
                    "n_calls": r["n_calls"] if r else 0})
    return out


def org_stats(db) -> list:
    agg = _avg_by(db, "org_id")
    out = []
    for o in db.orgs.find():
        r = agg.get(o["_id"])
        out.append({"org_id": o["_id"], "name": o["name"],
                    "avg_score": round(r["avg_score"], 1) if r else None,
                    "n_calls": r["n_calls"] if r else 0})
    return out
