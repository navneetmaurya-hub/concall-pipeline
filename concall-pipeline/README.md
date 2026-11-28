# Concall Pipeline

Real-time pipeline for NSE/BSE earnings-call transcripts:
**Watch & Ingest -> Extract -> Summarize -> Serve & Stream** (UI + WebSocket).

```
 NSE + BSE pollers --> classifier --> dedupe --> download PDF (cache)
        |                                              |
        v                                              v
   SQLite (status machine) <-- worker: extract -> map-reduce LLM -> grounding checks
        |                                              |
        +-----------> REST API + UI <---- WebSocket hub (/ws/summaries)
```

## Setup

```bash
cp .env.example .env          # add GEMINI_API_KEY (free key: aistudio.google.com) or GROQ_API_KEY
pip install -r requirements.txt
```

## Run (one command)

```bash
python -m app            # or: make run        or: docker compose up --build
```

Open http://localhost:8000. The watcher starts polling immediately, processes every transcript it finds
(first poll looks back 45 days to catch the latest quarter), and pushes results to the UI and WebSocket.
With no API key set, `LLM_PROVIDER=mock` runs a crude extractive stand-in so you can test the plumbing.

### WebSocket feed
```bash
pip install websockets && python -m websockets ws://localhost:8000/ws/summaries?replay=3
```
Messages: `{"type":"summary","data":{...full JSON...}}` and `{"type":"status",...}` (pipeline progress).
`?replay=N` replays the last N summaries on connect.

### Other commands
```bash
python -m app.cli backfill --symbol TCS --days 365          # historical concalls (also POST /api/backfill)
python -m app.cli process-file x.pdf --symbol TCS            # run one PDF you downloaded by hand
python -m app.cli export-samples --n 3                       # writes samples/<co>/{transcript.txt,summary.json,summary.md}
pytest -q                                                    # tests (no network / API key needed)
```

## Layout
| Path | Stage |
|---|---|
| `app/ingest/` | NSE + BSE clients, classifier, de-dupe, downloader, watcher loop |
| `app/extract/` | PDF text, header/footer cleaning, speaker turns, quarter/date metadata, OCR fallback |
| `app/summarize/` | LLM providers, chunker, map-reduce, grounding checks, Markdown renderer |
| `app/serve/` | REST API, WebSocket hub, static UI |
| `app/pipeline.py` | worker that moves a filing through the stages |

## Design decisions & trade-offs
- **One process, asyncio tasks, SQLite.** Unattended and one command. Trade-off: not horizontally scalable (see "more time").
- **Scraping friction:** NSE session warm-up + browser headers, one shared rate limiter for all exchange calls,
  exponential backoff (honours `Retry-After`), session rebuild on 401/403, poll jitter.
- **Finding transcripts:** keyword classifier on subject/category ("transcript"); needs a PDF. Audio-only filings are stored
  as `awaiting_transcript` and automatically `superseded` when the real transcript shows up (bonus).
- **De-duplication in 3 layers:** exact exchange id; same company + kind within 3 days (NSE vs BSE copies);
  identical PDF SHA-256 after download.
- **Long transcripts:** speaker-turn-aware chunking (never cuts a Q->A pair; 1-turn overlap) -> MAP extracts facts each with a
  verbatim quote -> REDUCE merges -> VERIFY against the full text.
- **No hallucination, enforced in code (not just by prompt):** temperature 0; MAP items are dropped unless their quote is found in
  the chunk; every number in metrics/guidance/risks/Q&A answers must exist in the transcript or the item is dropped
  (TL;DR gets a warning); `asked_by` is checked against parsed analyst names; every drop is recorded in `warnings`.
- **Schema improvements:** added `filing_id`, `pdf_sha256`, `evidence_quote` per metric (verifiability), `sentiment` (bonus),
  `warnings` (quality transparency), `model`, `processed_at`, `ocr_used`.
- **Provider-agnostic LLM layer:** Gemini (REST), Groq/any OpenAI-compatible API, or mock. Chunk size/pacing tuned per provider for free-tier limits.
- **UI uses `textContent` only**, so transcript text can't inject HTML.

## Limitations / known issues
- NSE/BSE endpoints and parameters were written from their public site behaviour and **must be verified against the live
  sites** (DevTools -> Network). They change without notice, and the exchanges may block datacentre IPs.
- Keyword classification can miss unusually-worded filings or flag odd ones; BSE scrip codes in `config.yaml` should be double-checked.
- Speaker parsing relies on `Name:` labels; transcripts with other layouts fall back to one "Unknown" turn (summary still works, Q&A attribution is weaker).
- Numeric grounding catches invented numbers but not wrong *interpretations*; unit differences (e.g. "4,500 crore" vs "45 billion") are not reconciled.
- OCR needs the tesseract binary (included in the Docker image) and can misread digits.
- Quarter is inferred from the filing date when the text doesn't state it (flagged in `warnings`).
- No auth on the API/WebSocket.

## What I'd do with more time
- Postgres + a real queue (Redis/RQ) and separate worker containers; Alembic migrations.
- Use NSE/BSE XBRL metadata for exact quarter/date/ISIN instead of heuristics; ISIN-based NSE<->BSE mapping.
- Human-review UI for summaries with warnings; eval set comparing summaries against analyst-written notes.
- Auth + per-subscriber filters on the WebSocket (e.g. only certain symbols).
- Better layout handling (pdfplumber/Docling) and a table-aware extractor for numbers.
