import os

from fastapi.testclient import TestClient


def test_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNAPSE_DB", str(tmp_path / "app.rl"))
    from synapse.app import app

    with TestClient(app) as c:
        st = c.get("/api/status").json()
        assert st["stats"]["concepts"] == 30 and st["claude"] is False
        assert len(c.get("/api/graph").json()["nodes"]) == 30
        sess = c.post("/api/session", json={}).json()
        assert sess["memory"]["sessions"]
        gap = c.get("/api/gap/dynamic_programming").json()
        assert gap["gaps"][0]["id"] == "call_stack" and "REQUIRES" in gap["cypher"]
        q = c.get("/api/quiz/call_stack").json()
        r = c.post("/api/answer", json={"question": q["id"], "choice": 1, "session": sess["session"]}).json()
        assert r["correct"] and r["score"] > 0.3
        chat = c.post("/api/chat", json={"message": "stuck on dp", "session": sess["session"]}).json()
        assert chat["highlight"][-1] == "call_stack"
        assert c.post("/api/cypher", json={"query": "CREATE (:X)"}).status_code == 400
        assert c.get("/api/gap/nope").status_code == 404
        assert c.post("/api/upload", files={"file": ("n.md", b"# notes")}).status_code == 400
        assert c.get("/").status_code == 200
