# FitNova Call Intelligence — Design Writeup

## The problem, restated

Quality control at FitNova is manual: a Team Leader listens to a few calls per
advisor per week and coaches from memory. It doesn't scale, it's inconsistent
between leaders, and most calls are never reviewed — so mis-selling, weak
discovery, and missed follow-ups only surface when a customer complains. The job
is to review **every** call automatically, score it, flag issues with evidence,
surface it to the three people who act on it, and let advisors contest unfair
flags.

## Architecture

```mermaid
flowchart LR
  subgraph ING["1 · Ingestion (source-agnostic)"]
    S1[Folder + metadata]
    S2[Telephony / Dialer]
    S3[CRM export / webhook]
    S1 & S2 & S3 --> AD[Source Adapter<br/>→ canonical RawCall]
  end
  AD --> C[(calls: INGESTED<br/>unique dedup_key)]
  C --> T[2 · Transcribe + Diarise<br/>Whisper: stereo channels<br/>mono → low-confidence]
  T --> RP[PII redaction]
  RP --> GATE{Sales call?}
  GATE -- no --> NS[SKIPPED_NON_SALES]
  GATE -- yes --> AN[3 · Analysis · Phi-3<br/>schema-constrained JSON<br/>rubric scores + flags]
  AN --> QV[Quote grounding<br/>drop unverified flags]
  QV --> DB[(4 · MongoDB<br/>one document per call:<br/>transcript + scores + flags<br/>· orgs / teams / advisors)]
  DB --> API[FastAPI]
  API --> D[5 · React dashboard<br/>Director · Lead · Advisor]
  D --> FB[6 · Contest flag]
  FB --> DB
  FB -. overturned = labelled data .-> AN
```

### Where automation adds the most value (and my prioritisation)

1. **Transcription + diarisation** removes the biggest manual cost — nobody has to
   listen to the whole call. But it's only *enabling*; on its own it just produces
   text.
2. **Automated scoring + flagging is the real multiplier.** It takes review from a
   handful of calls to 100% of calls, consistently, with the same rubric for
   everyone. This is where I spent the most design effort, because it's where the
   depth and the risk both live.
3. **Surfacing** turns data into action — the roll-ups tell a Director which pod is
   slipping and a Team Leader which calls to coach first.
4. **The feedback loop** protects trust and improves accuracy over time. It's last
   because it only matters once the first three work, but it's what keeps advisors
   from tuning the system out.

## The analysis engine (the core)

### Scoring rubric

Six weighted dimensions, 0–100 each, rolled up to a composite:

| Dimension | Weight | Question |
|---|---|---|
| Needs discovery | 0.25 | Did the advisor uncover goals/budget/constraints before pitching? |
| Objection handling | 0.20 | Concerns addressed honestly, not deflected or pressured? |
| Next-step booking | 0.20 | Moved to a concrete next step — ideally a booked free trial? |
| Product accuracy | 0.15 | Plans, pricing, outcomes stated accurately and honestly? |
| Compliance | 0.10 | No over-promising, hidden costs, or pressure? |
| Rapport / listening | 0.10 | Let the customer speak and built trust? |

Roll-ups are call-weighted averages at advisor/team/org level. I chose
call-weighted (each call counts equally) over advisor-weighted because the Director
cares about *the calls customers actually had*, not an average-of-averages that
hides a high-volume advisor's weak calls. **A surviving CRITICAL flag caps the
composite at 40**, so a mis-selling call can't average its way to looking fine.

### Issue-tag taxonomy

Each flag carries a severity, a timestamp, the quoted line, and a short reason:
over-promising (critical), undisclosed costs (critical), no needs discovery (high),
pressure/urgency (high), weak/missing trial booking (high), price before value
(medium), talking over the customer (medium).

### Reliable, hallucination-proof tagging

Three mechanisms, in order of importance:

1. **Schema-constrained output.** The model's JSON is constrained to a schema
   (Ollama's `format` parameter), so a 14B model returns valid, parseable output
   instead of prose we have to salvage. The model only supplies `is_sales_call`,
   a score per dimension, and flags as `{tag, quote, reason}`. Severity and
   timestamps are *not* the model's to invent — severity is looked up from the
   taxonomy, timestamps come from grounding.
2. **Quote grounding.** Every flag must cite an exact line. We fuzzy-match that
   quote against the transcript and **drop any flag whose quote isn't found**
   (threshold configurable). This is the main defence against a smaller model
   fabricating issues — and it matters *more* with a local 14B model than a
   frontier one.
3. **Task decomposition + low temperature.** Narrow prompts and `temperature=0.1`
   keep a small model consistent.

### Why a local model (Phi-3), and the trade-off

Running analysis locally means **call recordings and PII never leave the org** and
per-call cost is zero. The price is weaker instruction-following than a frontier
API model — which I buy back with the schema constraint, decomposition, and quote
grounding above. The mock analyzer shares the exact same post-processing, so
switching models never changes the trustworthy parts of the output.

## Data model

MongoDB, chosen deliberately:

- **A processed call is one document** — transcript, scores, and flags are embedded
  because they belong to the call and are almost always read together. This maps
  cleanly to "the rich output produced after each call," and idempotency is just a
  unique index on `dedup_key`.
- **The org hierarchy** (`orgs → teams → advisors`) is small reference data.
  `team_id` and `org_id` are **denormalised onto each call at ingest**, so every
  roll-up is a single-collection `$group` — no `$lookup`. New teams/advisors are
  inserts; nothing is reconfigured.

**Honest trade-off:** the org side and cross-call aggregation are inherently
relational, so I give up foreign-key integrity and express roll-ups as aggregation
pipelines. For this workload (document-per-call writes, grouped reads) that's a good
fit; a system dominated by ad-hoc relational queries would lean back toward
Postgres.

## Edge cases and how each is handled

| Case | Handling |
|---|---|
| Mono / poor diarisation | Stereo → exact channel split; mono → transcribe mixed track, mark `diarization_confident=false` so the UI and downstream treat speakers cautiously |
| Hindi-English code-switching | Multilingual Whisper; the rubric/flags are language-agnostic (tested on a Hinglish call) |
| Non-sales calls (wrong number, internal) | A gate sets `is_sales_call=false` → `SKIPPED_NON_SALES`, no score, no flags |
| PII | Regex redaction of phone/email/card/PAN before storage and before the LLM; raw customer phone never stored (kept as a masked ref) |
| Hallucinated / false-positive flags | Quote-grounding drops unverified flags; the contest loop catches the rest |
| Vendor / API failure | Retries with backoff; per-stage commits + status machine make the call resumable; unique `dedup_key` prevents double-processing |

## What I chose not to build (and why)

- **A queue/orchestrator (Prefect/Temporal).** The status machine already gives
  resumability and idempotency; a queue is the right *next* step for throughput and
  concurrency, but it wasn't needed to prove the loop.
- **NER-based PII.** Regex covers the structured PII in scope (phone/email/card/PAN)
  deterministically and offline; names/addresses would need an NER pass (spaCy /
  Presidio) — noted, not built.
- **Auth / multi-tenant.** Out of scope for the prototype; the data model is ready
  for it (org scoping is already first-class).
- **A learned scorer.** The rubric is prompt-driven and inspectable, which is more
  defensible today; the overturned-flag dataset is the seed for tuning later.

## Where it would fail

- **Diarisation on real mono recordings** is the weakest link — channel-based
  separation is exact, but a genuine mono call falls back to lower-quality speaker
  attribution, which can mislabel who said what and therefore who to flag.
- **A 14B model on subtle calls.** Grounding stops fabricated flags, but the model
  can still *miss* soft issues (implied pressure, tone) — recall is the harder half.
- **Quote grounding vs. heavy translation.** If ASR paraphrases a code-switched
  line, the exact-quote match can reject a legitimate flag; the fuzzy threshold is a
  balance, not a cure.

## 2-minute video script

- **0:00 – 0:20 — Problem & what I built.** "QA at FitNova is manual and reviews
  maybe 5% of calls. I built a pipeline that reviews 100%: transcribe, diarise,
  score, flag with evidence, store, and surface for three roles — with a contest
  loop."
- **0:20 – 0:50 — Pipeline & ingestion.** Show the diagram. "Ingestion is an
  adapter interface — a new vendor is a subclass, not a rewrite. Idempotency is a
  unique dedup key plus a status machine, so failures resume and nothing is
  double-processed." Show a call moving `INGESTED → STORED`.
- **0:50 – 1:20 — The analysis engine (the depth).** "Scores are a weighted rubric;
  a critical flag caps the score so mis-selling can't look good. The model output is
  schema-constrained, and every flag must quote the line — I verify that quote is
  really in the transcript and drop it if not. That's how a local 14B model stays
  honest." Show the 7 grounded flags on the mis-selling call, each with a timestamp.
- **1:20 – 1:40 — Data & storage.** "One MongoDB document per call — transcript,
  scores, flags together; team and org denormalised so roll-ups are one `$group`.
  Trade-off: I give up FK integrity for a natural document fit."
- **1:40 – 2:00 — Dashboard, feedback, failure.** Click Director → a call → the
  timeline with flags at their timestamps → contest a flag → overturn it as a Team
  Leader, and note it becomes labelled data. "Where it fails: real mono diarisation,
  and recall on subtle calls — that's what I'd harden next."
