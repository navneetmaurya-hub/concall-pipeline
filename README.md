# Concall Pipeline

Real-time pipeline that fetches NSE/BSE earnings concall transcripts, summarizes them with AI, and shows the results live in a UI over WebSocket.

## Approach

1. **Ingest**: poll NSE/BSE for new concall transcripts and skip any already processed.
2. **Clean**: extract text from the transcript (PDF to text) and split it into chunks.
3. **Summarize**: send chunks to an LLM with a fixed prompt (key numbers, guidance, risks, management tone), then merge them into one summary.
4. **Serve**: backend exposes a REST API and pushes new summaries over WebSocket.
5. **UI**: frontend connects to the WebSocket and shows summaries as they arrive.

## Tech Stack

- Python, (FastAPI / Flask: whichever you used)
- (LLM provider you used)
- WebSocket for live updates
- (Frontend: HTML/JS or React)

## Setup

```bash
git clone https://github.com/navneetmaurya-hub/concall-pipeline.git
cd concall-pipeline
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements.txt
```

Create a `.env` file:

```
API_KEY=your_key_here
```

## Run

```bash
python main.py   # replace with your actual entry command
```

Then open `http://localhost:8000` (change if different).

## Project Structure

```
concall-pipeline/
├── ...      # paste output of `tree` or list your main files
```

## Design Decisions

- Why chunking: transcripts are long, so chunking avoids token limits.
- Why WebSocket: summaries show up instantly without refreshing.
- Duplicate handling: how you avoid re-processing the same transcript.

## Limitations and Future Work

- What does not work yet or is simplified.
- What you would add with more time (retries, database, caching, tests).
