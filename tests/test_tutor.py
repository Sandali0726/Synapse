"""The tutor without Claude (demo mode) and its tool layer."""

from synapse import queries as Q
from synapse import tutor


def test_demo_tutor_traces_dp_to_the_call_stack(seeded):
    s = Q.start_session(seeded, "alex")["id"]
    r = tutor.chat(seeded, "alex", s, "I'm stuck on dynamic programming")
    assert r["mode"] == "demo"
    assert "The Call Stack" in r["reply"]
    assert r["highlight"] == ["dynamic_programming", "memoization", "recursion", "call_stack"]
    assert r["quiz"]["concept"] == "call_stack"
    assert any(st["tool"] == "find_root_gap" and "MATCH" in st["cypher"] for st in r["steps"])
    # the finding is remembered for the next session
    nxt = Q.start_session(seeded, "alex")["id"]
    last = Q.recall(seeded, "alex", current=nxt)["sessions"][0]
    assert last["id"] == s and "The Call Stack" in last["notes"][0]


def test_demo_tutor_recalls_last_session(seeded):
    s = Q.start_session(seeded, "alex")["id"]
    r = tutor.chat(seeded, "alex", s, "What did we do last time?")
    assert "Memoization" in r["reply"]


def test_demo_tutor_suggests_frontier(seeded):
    s = Q.start_session(seeded, "alex")["id"]
    r = tutor.chat(seeded, "alex", s, "What should I learn next?")
    assert "The Call Stack" in r["reply"]


def test_tools_resolve_fuzzy_ids_and_save_memory(seeded):
    s = Q.start_session(seeded, "alex")["id"]
    turn = tutor.Turn()
    tools = tutor.Tools(seeded, "alex", s, turn)
    res = tools.run("find_root_gap", {"concept_id": "dynamic programming"})
    assert res["gaps"][0]["id"] == "call_stack"
    tools.run("save_memory", {"note": "Confuses frames with variables", "concept_ids": ["call_stack"]})
    sessions = Q.recall(seeded, "alex")["sessions"]
    assert sessions[0]["notes"] == ["Confuses frames with variables"]


def test_history_is_trimmed_to_valid_turns():
    msgs = tutor.history_to_messages([
        {"role": "assistant", "text": "welcome"}, {"role": "user", "text": "hi"},
        {"role": "user", "text": "again"}, {"role": "assistant", "text": "ok"},
    ])
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "hi\n\nagain"
