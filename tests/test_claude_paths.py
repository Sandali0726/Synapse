"""Claude code paths, exercised with a fake client (no network, no API key)."""

import json
from types import SimpleNamespace as NS

from synapse import ingest, llm, tutor
from synapse import queries as Q


def tool_use(id, name, **inp):
    return NS(type="tool_use", id=id, name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


def test_tutor_tool_loop(seeded, monkeypatch):
    replies = iter([
        NS(stop_reason="tool_use", content=[text("Let me check."), tool_use("t1", "find_root_gap", concept_id="dynamic_programming")]),
        NS(stop_reason="tool_use", content=[tool_use("t2", "start_quiz", concept_id="call_stack"),
                                            tool_use("t3", "concept_details", concept_id="nonexistent_xyz")]),
        NS(stop_reason="end_turn", content=[text("Your weak link is **the call stack**.")]),
    ])
    calls = []

    def fake_create(**kw):
        calls.append(json.loads(json.dumps(kw["messages"], default=lambda o: o.__dict__)))
        return next(replies)

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "create", fake_create)
    s = Q.start_session(seeded, "alex")["id"]
    r = tutor.chat(seeded, "alex", s, "I'm stuck on DP", history=[{"role": "assistant", "text": "welcome"}])
    assert r["mode"] == "claude" and "call stack" in r["reply"]
    assert r["quiz"]["concept"] == "call_stack"
    assert r["highlight"][-1] == "call_stack"
    last = calls[-1][-1]["content"]  # results of the second round, sent back together
    assert [b["tool_use_id"] for b in last] == ["t2", "t3"] and last[1]["is_error"] is True
    assert calls[0][0] == {"role": "user", "content": "I'm stuck on DP"}  # leading assistant turn dropped
    assert "The Call Stack" in Q.recall(seeded, "alex")["sessions"][0]["notes"][0]  # auto memory


def test_ingest_connects_new_notes_to_existing_graph(seeded, monkeypatch):
    extracted = {"course": "DP notes", "concepts": [
        {"name": "Longest Common Subsequence", "summary": "LCS of two strings via a 2D table.", "difficulty": 4,
         "prerequisites": ["Dynamic Programming", "Strings"],
         "questions": [{"text": "LCS of 'abc' and 'ac'?", "options": ["1", "2", "3", "0"], "answer_index": 1, "explanation": "'ac'"}]},
        {"name": "The Call Stack", "summary": "dup", "difficulty": 2, "prerequisites": [], "questions": []},
    ]}
    seen = {}

    def fake_create(**kw):
        seen.update(kw)
        return NS(stop_reason="end_turn", content=[text(json.dumps(extracted))])

    monkeypatch.setattr(llm, "create", fake_create)
    notes = "Longest Common Subsequence builds on dynamic programming.\n\nIt compares strings character by character."
    r = ingest.ingest(seeded, "lcs.md", notes)
    assert r["new_concepts"] == ["longest_common_subsequence"]
    assert set(r["concepts"]) == {"longest_common_subsequence", "call_stack"} and r["questions"] == 1
    assert "Dynamic Programming" in seen["messages"][0]["content"]  # existing concepts are offered for reuse
    assert seen["output_config"]["format"]["type"] == "json_schema"
    gap = Q.root_gap(seeded, "alex", "longest_common_subsequence")["gaps"][0]
    assert gap["id"] == "call_stack"  # the new note is wired into the existing prerequisite chain
    d = Q.concept_details(seeded, "alex", "longest_common_subsequence")
    assert d["sources"] == ["lcs.md"] and d["notes"]


def test_chunking_and_limits(g):
    assert ingest.chunk("a\n\nb\n\nc", size=3) == ["a\n\nb", "c"]
    try:
        ingest.ingest(g, "big.txt", "x" * (ingest.MAX_CHARS + 1))
    except ValueError as e:
        assert "limit" in str(e)
    else:
        raise AssertionError("expected ValueError")
