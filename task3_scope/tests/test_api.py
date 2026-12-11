from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_pipeline import M1, M1_REQS, llm_for, pipe


def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOPE_DIR", str(tmp_path))
    monkeypatch.setenv("SCOPE_LLM", "fake")
    from scope import api

    c = TestClient(api.app)
    c.__enter__()
    api.s.pipe = pipe(llm_for(M1_REQS))   # swap in the scripted model after startup
    return c


def test_proposal_is_403_until_approved_then_200(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert c.post("/projects/demo/build", json={"meetings": {"m1": M1}}).status_code == 200
    assert c.get("/projects/demo/proposal").status_code == 403
    assert c.post("/projects/demo/approve", json={"approver": ""}).status_code == 409
    assert c.post("/projects/demo/approve", json={"approver": "Ravi"}).status_code == 200
    r = c.get("/projects/demo/proposal")
    assert r.status_code == 200 and "Proposal" in r.text


def test_bad_project_id_and_empty_transcript_rejected(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert c.post("/projects/..%2Fetc/build", json={"meetings": {"m": "x"}}).status_code in (400, 404)
    assert c.post("/projects/demo/build", json={"meetings": {"m": "   "}}).status_code == 422
    assert c.get("/projects/nope").status_code == 404
