# Sample outputs

Generate real samples after the pipeline has processed a few companies:

    python -m app.cli export-samples --n 3

Each folder gets `transcript.txt` (cleaned raw text), `summary.json`, `summary.md`.
Or process a transcript you downloaded manually:

    python -m app.cli process-file ~/Downloads/tcs_q2.pdf --symbol TCS --company "Tata Consultancy Services"
