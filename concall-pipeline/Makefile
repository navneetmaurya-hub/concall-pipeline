.PHONY: run test install samples
install:
	pip install -r requirements.txt
run:            ## one command: watcher + UI + WebSocket on :8000
	python -m app
test:
	pytest -q
samples:
	python -m app.cli export-samples --n 3
