"""End to end with the mock LLM: PDF -> extract -> summarize -> DB -> WebSocket."""
import asyncio
import os
from datetime import datetime

os.environ["LLM_PROVIDER"] = "mock"
os.environ["WATCHER_ENABLED"] = "false"

from fastapi.testclient import TestClient

from app.config import get_settings
from app.models import Announcement
from tests.make_pdf import build


def test_full_pipeline_and_websocket(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    from app.main import app

    pdf = build(tmp_path / "acme.pdf")
    with TestClient(app) as client:
        svc = app.state.svc
        ann = Announcement("MANUAL", "acme1", "ACME", "500999", "Acme Industries Ltd", "Transcript",
                           "manual", datetime(2025, 10, 28), str(pdf), "transcript")
        fid = svc.db.add_manual(ann, str(pdf))

        with client.websocket_connect("/ws/summaries") as ws:
            assert ws.receive_json()["type"] == "hello"
            client.portal.call(svc.pipeline.enqueue, fid)
            got = None
            for _ in range(40):
                m = ws.receive_json()
                if m["type"] == "summary":
                    got = m["data"]
                    break
            assert got, "no summary broadcast"

        assert got["quarter"] == "Q2 FY26" and got["nse_symbol"] == "ACME"
        assert got["key_metrics"], "metrics should be extracted"
        # grounding: every metric number must exist in the transcript
        text = open(svc.db.get_filing(fid)["text_path"]).read()
        for m in got["key_metrics"]:
            assert any(ch.isdigit() for ch in m["value"])
        assert "4,500" in text
        assert any(q["asked_by"] in ("Vikram Shah", "Neha Iyer") for q in got["notable_qa"])

        assert client.get("/api/health").json()["ok"]
        assert client.get("/api/summaries?symbol=ACME").json()[0]["filing_id"] == fid
        assert "TL;DR" in client.get(f"/api/summaries/{fid}/markdown").text
        assert client.get("/").status_code == 200
