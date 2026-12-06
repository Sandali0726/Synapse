from synapse import queries as Q


def chain(g):
    """a <- b <- c <- d  (d requires c requires b requires a), plus d requires x."""
    Q.upsert_concepts(g, [
        {"id": "a", "name": "A"}, {"id": "b", "name": "B", "prerequisites": ["A"]},
        {"id": "c", "name": "C", "prerequisites": ["B"]}, {"id": "d", "name": "D", "prerequisites": ["C", "X"]},
    ])
    Q.ensure_student(g, "s")


def test_root_gap_finds_deepest_weak_prerequisite(g):
    chain(g)
    Q.set_mastery(g, "s", {"a": 0.9, "b": 0.2, "c": 0.3, "x": 0.95})
    gaps = Q.root_gap(g, "s", "d")["gaps"]
    assert [x["id"] for x in gaps] == ["b"]
    assert gaps[0]["path"] == ["d", "c", "b"]


def test_root_gap_ignores_weak_concepts_behind_mastered_ones(g):
    chain(g)
    # b is weak but c is mastered, so b doesn't explain being stuck on d
    Q.set_mastery(g, "s", {"a": 0.9, "b": 0.2, "c": 0.9, "x": 0.1})
    assert [x["id"] for x in Q.root_gap(g, "s", "d")["gaps"]] == ["x"]


def test_untested_concepts_count_as_gaps(g):
    chain(g)
    assert {x["id"] for x in Q.root_gap(g, "s", "d")["gaps"]} == {"a", "x"}


def test_learning_path_is_topological(g):
    chain(g)
    Q.set_mastery(g, "s", {"a": 0.9})
    order = [s["id"] for s in Q.learning_path(g, "s", "d")["steps"]]
    assert set(order) == {"b", "c", "d", "x"}
    assert order.index("b") < order.index("c") < order.index("d")
    assert order.index("x") < order.index("d")


def test_frontier_only_has_concepts_with_mastered_prerequisites(g):
    chain(g)
    Q.set_mastery(g, "s", {"a": 0.9, "x": 0.9})
    assert {r["id"] for r in Q.frontier(g, "s")["ready"]} == {"b"}


def test_impact_lists_transitive_dependents(g):
    chain(g)
    deps = {d["id"]: d["distance"] for d in Q.impact(g, "s", "a")["dependents"]}
    assert deps == {"b": 1, "c": 2, "d": 3}


def test_upsert_reuses_concepts_by_name_and_never_makes_cycles(g):
    chain(g)
    Q.upsert_concepts(g, [{"name": "a", "prerequisites": ["d"]}, {"name": "The B", "prerequisites": []}])
    assert Q.stats(g)["concepts"] == 5  # "a" matched A and "The B" matched B by name: nothing new
    assert g.one("MATCH (:Concept {id: 'a'})-[r:REQUIRES]->(:Concept {id: 'd'}) RETURN count(r) AS n")["n"] == 0


def test_answers_update_mastery_and_explain_wrong_answers(seeded):
    g = seeded
    sess = Q.start_session(g, "alex")["id"]
    q = Q.pick_question(g, "alex", "dynamic_programming")
    wrong = Q.answer_question(g, "alex", q["id"], 0, sess)  # option 0 is wrong for both DP questions
    assert not wrong["correct"] and wrong["score"] < wrong["before"]
    assert wrong["root_gap"]["gaps"][0]["id"] == "call_stack"
    q2 = Q.pick_question(g, "alex", "dynamic_programming")
    assert q2["id"] != q["id"]  # least-seen question comes next
    right = Q.answer_question(g, "alex", q2["id"], 1, sess)
    assert right["correct"] and right["score"] > right["before"]


def test_update_score():
    assert Q.update_score(None, True) > 0.3 > Q.update_score(None, False)
    s = 0.0
    for _ in range(4):
        s = Q.update_score(s, True)
    assert s >= Q.MASTERED


def test_memory_persists_across_sessions(seeded):
    g = seeded
    first = Q.recall(g, "alex")["sessions"]
    assert first and "call stack" in first[0]["summary"]
    s = Q.start_session(g, "alex")["id"]
    Q.save_note(g, s, "Recursion clicked after the stack-frame drawing.", ["recursion"])
    later = Q.recall(g, "alex")["sessions"]
    assert later[0]["id"] == s and "Recursion" in later[0]["discussed"]
    assert Q.recall(g, "alex", current=s)["sessions"][0]["id"] != s


def test_read_only_cypher_rejects_writes(seeded):
    assert Q.read_only_cypher(seeded, "MATCH (c:Concept) RETURN count(c) AS n")[0]["n"] == 30
    for bad in ["CREATE (:X)", "MATCH (c) DETACH DELETE c", "MATCH (c) SET c.x = 1"]:
        try:
            Q.read_only_cypher(seeded, bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_store_persists_to_disk(tmp_path):
    from synapse.db import Graph

    path = tmp_path / "t.rl"
    with Graph(path) as g:
        Q.upsert_concepts(g, [{"id": "a", "name": "A"}])
    with Graph(path, read_only=True) as g:
        assert g.one("MATCH (c:Concept) RETURN c.name AS n")["n"] == "A"
