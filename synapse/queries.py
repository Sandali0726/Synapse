"""Every Cypher query Synapse runs, in one file.

Each public function returns plain data plus the Cypher that produced it, so
the UI can show "the Cypher behind this" next to every answer.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from .db import Graph

MASTERED = 0.6  # a concept counts as mastered at or above this score


def slug(name: str) -> str:
    """A stable concept id from a human name: 'Dynamic Programming' -> 'dynamic_programming'."""
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return s or "concept"


def now_ms() -> int:
    return int(time.time() * 1000)


# --------------------------------------------------------------------------
# Multi-hop reasoning over the prerequisite graph
# --------------------------------------------------------------------------

ROOT_GAP = """
MATCH p = (t:Concept {id: $concept})-[:REQUIRES*1..8]->(g:Concept)
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(g)
WITH p, g, coalesce(m.score, 0.0) AS score
WHERE score < $threshold
  AND NOT EXISTS {
    MATCH (g)-[:REQUIRES]->(h:Concept)
    OPTIONAL MATCH (:Student {id: $student})-[m2:MASTERY]->(h)
    WITH h, coalesce(m2.score, 0.0) AS hs
    WHERE hs < $threshold
    RETURN h
  }
  AND ALL(n IN nodes(p)[1..] WHERE
        coalesce([(:Student {id: $student})-[x:MASTERY]->(n) | x.score][0], 0.0) < $threshold)
RETURN g.id AS id, g.name AS name, score,
       [n IN nodes(p) | n.id] AS path, length(p) AS depth
ORDER BY depth DESC, score ASC
"""


def root_gap(g: Graph, student: str, concept: str) -> dict[str, Any]:
    """Walk the prerequisite chain back from `concept` to the deepest weak foundations.

    A root gap is a prerequisite the student hasn't mastered whose own
    prerequisites are all mastered, reached through a chain of weak concepts.
    Fixing it is what actually unblocks the target.
    """
    params = {"concept": concept, "student": student, "threshold": MASTERED}
    rows = g.run(ROOT_GAP, params)
    gaps: dict[str, dict] = {}
    for r in rows:  # keep the longest chain per gap
        if r["id"] not in gaps:
            gaps[r["id"]] = r
    target = concept_brief(g, student, concept)
    return {"target": target, "gaps": list(gaps.values()), "cypher": ROOT_GAP.strip(), "params": params}


LEARNING_PATH = """
MATCH p = (goal:Concept {id: $concept})-[:REQUIRES*0..8]->(c:Concept)
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c)
WITH c, max(length(p)) AS depth, coalesce(max(m.score), 0.0) AS score
WHERE score < $threshold
RETURN c.id AS id, c.name AS name, c.summary AS summary, score, depth
ORDER BY depth DESC, c.name
"""


def learning_path(g: Graph, student: str, concept: str) -> dict[str, Any]:
    """Every unmastered concept on the way to `concept`, in an order you can study them.

    Sorting by the longest prerequisite chain below the goal is a valid
    topological order: if A requires B, B's chain is always at least one longer.
    """
    params = {"concept": concept, "student": student, "threshold": MASTERED}
    steps = g.run(LEARNING_PATH, params)
    return {"goal": concept, "steps": steps, "cypher": LEARNING_PATH.strip(), "params": params}


FRONTIER = """
MATCH (c:Concept)
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c)
WITH c, coalesce(m.score, 0.0) AS score
WHERE score < $threshold
  AND ALL(p IN [(c)-[:REQUIRES]->(pre:Concept) | pre] WHERE
        coalesce([(:Student {id: $student})-[x:MASTERY]->(p) | x.score][0], 0.0) >= $threshold)
RETURN c.id AS id, c.name AS name, c.summary AS summary, score,
       COUNT { (:Concept)-[:REQUIRES*1..8]->(c) } AS unlocks
ORDER BY unlocks DESC, c.name
"""


def frontier(g: Graph, student: str) -> dict[str, Any]:
    """Concepts the student is ready to learn now: every prerequisite is mastered."""
    params = {"student": student, "threshold": MASTERED}
    return {"ready": g.run(FRONTIER, params), "cypher": FRONTIER.strip(), "params": params}


IMPACT = """
MATCH p = (d:Concept)-[:REQUIRES*1..8]->(c:Concept {id: $concept})
WITH DISTINCT d, min(length(p)) AS distance
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(d)
RETURN d.id AS id, d.name AS name, distance, coalesce(m.score, 0.0) AS score
ORDER BY distance, d.name
"""


def impact(g: Graph, student: str, concept: str) -> dict[str, Any]:
    """Everything that depends on `concept`, directly or through other concepts."""
    params = {"concept": concept, "student": student}
    return {"concept": concept, "dependents": g.run(IMPACT, params), "cypher": IMPACT.strip(), "params": params}


# --------------------------------------------------------------------------
# Concepts and the whole-graph view
# --------------------------------------------------------------------------

CONCEPT_BRIEF = """
MATCH (c:Concept {id: $concept})
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c)
RETURN c.id AS id, c.name AS name, c.summary AS summary, c.difficulty AS difficulty,
       coalesce(m.score, 0.0) AS score, m.updated AS updated
"""


def concept_brief(g: Graph, student: str, concept: str) -> dict | None:
    return g.one(CONCEPT_BRIEF, {"concept": concept, "student": student})


CONCEPT_DETAILS = """
MATCH (c:Concept {id: $concept})
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c)
RETURN c.id AS id, c.name AS name, c.summary AS summary, c.difficulty AS difficulty,
       coalesce(m.score, 0.0) AS score,
       [(c)-[:REQUIRES]->(p:Concept) | {id: p.id, name: p.name}] AS requires,
       [(d:Concept)-[:REQUIRES]->(c) | {id: d.id, name: d.name}] AS required_by,
       [(ch:Chunk)-[:MENTIONS]->(c) | ch.text][0..3] AS notes,
       [(ch:Chunk)-[:MENTIONS]->(c) | [(ch)-[:FROM]->(s:Source) | s.title][0]] AS sources,
       COUNT { (q:Question)-[:TESTS]->(c) } AS questions
"""


def concept_details(g: Graph, student: str, concept: str) -> dict[str, Any] | None:
    row = g.one(CONCEPT_DETAILS, {"concept": concept, "student": student})
    if row:
        row["sources"] = sorted({s for s in row.get("sources") or [] if s})
        row["cypher"] = CONCEPT_DETAILS.strip()
    return row


SEARCH = """
MATCH (c:Concept)
WHERE toLower(c.name) CONTAINS $q OR c.id CONTAINS $qid OR toLower(coalesce(c.summary, '')) CONTAINS $q
RETURN c.id AS id, c.name AS name, c.summary AS summary
ORDER BY CASE WHEN toLower(c.name) = $q THEN 0 WHEN toLower(c.name) CONTAINS $q THEN 1 ELSE 2 END, c.name
LIMIT 8
"""


def search_concepts(g: Graph, text: str) -> list[dict]:
    q = text.strip().lower()
    if not q:
        return []
    return g.run(SEARCH, {"q": q, "qid": slug(q)})


ALL_CONCEPTS = "MATCH (c:Concept) RETURN c.id AS id, c.name AS name ORDER BY c.name"


def all_concepts(g: Graph) -> list[dict]:
    return g.run(ALL_CONCEPTS)


GRAPH_NODES = """
MATCH (c:Concept)
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c)
RETURN c.id AS id, c.name AS name, c.summary AS summary, c.difficulty AS difficulty,
       m.score AS score, [(co:Course)-[:COVERS]->(c) | co.name] AS courses
"""
GRAPH_EDGES = "MATCH (a:Concept)-[r:REQUIRES]->(b:Concept) RETURN a.id AS source, b.id AS target"


def graph_view(g: Graph, student: str) -> dict[str, Any]:
    nodes = g.run(GRAPH_NODES, {"student": student})
    edges = g.run(GRAPH_EDGES)
    return {"nodes": nodes, "edges": edges}


STATS = """
RETURN COUNT { (:Concept) } AS concepts,
       COUNT { ()-[:REQUIRES]->() } AS prerequisites,
       COUNT { (:Question) } AS questions,
       COUNT { (:Source) } AS sources,
       COUNT { (:Session) } AS sessions,
       COUNT { (:Attempt) } AS attempts
"""


def stats(g: Graph) -> dict:
    return g.one(STATS) or {}


# --------------------------------------------------------------------------
# Students, quizzes and mastery
# --------------------------------------------------------------------------


def ensure_student(g: Graph, student: str, name: str | None = None) -> dict:
    return g.one(
        "MERGE (s:Student {id: $id}) ON CREATE SET s.name = coalesce($name, $id), s.created = $ts "
        "RETURN s.id AS id, s.name AS name",
        {"id": student, "name": name, "ts": now_ms()},
    )


PICK_QUESTION = """
MATCH (q:Question)-[:TESTS]->(c:Concept {id: $concept})
OPTIONAL MATCH (:Student {id: $student})-[:MADE]->(a:Attempt)-[:ON]->(q)
WITH q, c, count(a) AS tries, max(a.ts) AS last
RETURN q.id AS id, q.text AS text, q.options AS options, c.id AS concept, c.name AS concept_name
ORDER BY tries, last, q.id
LIMIT 1
"""


def pick_question(g: Graph, student: str, concept: str) -> dict | None:
    """The question on `concept` the student has seen least (and least recently)."""
    return g.one(PICK_QUESTION, {"student": student, "concept": concept})


def add_questions(g: Graph, concept: str, questions: list[dict]) -> int:
    rows = []
    for q in questions:
        options = [str(o) for o in q.get("options", [])][:6]
        idx = int(q.get("answer_index", -1))
        if len(options) < 2 or not 0 <= idx < len(options) or not q.get("text"):
            continue
        rows.append({
            "id": q.get("id") or f"q_{uuid.uuid4().hex[:10]}",
            "text": q["text"], "options": options, "answer": idx,
            "explanation": q.get("explanation", ""),
        })
    if rows:
        g.run(
            "MATCH (c:Concept {id: $concept}) "
            "UNWIND $rows AS r "
            "MERGE (q:Question {id: r.id}) "
            "SET q.text = r.text, q.options = r.options, q.answer = r.answer, q.explanation = r.explanation "
            "MERGE (q)-[:TESTS]->(c)",
            {"concept": concept, "rows": rows},
        )
    return len(rows)


def update_score(old: float | None, correct: bool) -> float:
    """A small, explainable mastery model.

    A correct answer closes 35% of the distance to 1.0; a wrong one drops the
    score by 40%. A first attempt starts from a neutral 0.3.
    """
    s = 0.3 if old is None else float(old)
    s = s + 0.35 * (1.0 - s) if correct else s * 0.6
    return round(min(1.0, max(0.0, s)), 3)


RECORD_ATTEMPT = """
MATCH (s:Student {id: $student}), (q:Question {id: $question})-[:TESTS]->(c:Concept)
CREATE (s)-[:MADE]->(a:Attempt {id: $attempt, correct: $correct, choice: $choice, ts: $ts, session: $session})-[:ON]->(q)
MERGE (s)-[m:MASTERY]->(c)
SET m.score = $score, m.updated = $ts
RETURN c.id AS concept, c.name AS name, m.score AS score
"""


def answer_question(g: Graph, student: str, question: str, choice: int, session: str | None = None) -> dict:
    q = g.one(
        "MATCH (q:Question {id: $id})-[:TESTS]->(c:Concept) "
        "OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(c) "
        "RETURN q.answer AS answer, q.explanation AS explanation, q.options AS options, "
        "c.id AS concept, m.score AS score",
        {"id": question, "student": student},
    )
    if q is None:
        raise KeyError(f"unknown question {question}")
    correct = int(choice) == int(q["answer"])
    before = q["score"]
    score = update_score(before, correct)
    ts = now_ms()
    g.run(RECORD_ATTEMPT, {
        "student": student, "question": question, "attempt": f"a_{uuid.uuid4().hex[:12]}",
        "correct": correct, "choice": int(choice), "ts": ts, "score": score, "session": session or "",
    })
    if session:
        note_discussed(g, session, [q["concept"]])
    result = {
        "correct": correct, "answer_index": q["answer"], "explanation": q["explanation"],
        "concept": q["concept"], "before": before or 0.0, "score": score, "mastered": score >= MASTERED,
    }
    if not correct:  # a wrong answer is exactly when the graph should explain why
        result["root_gap"] = root_gap(g, student, q["concept"])
    return result


def set_mastery(g: Graph, student: str, scores: dict[str, float]) -> None:
    g.run(
        "MATCH (s:Student {id: $student}) UNWIND $rows AS r "
        "MATCH (c:Concept {id: r.id}) MERGE (s)-[m:MASTERY]->(c) SET m.score = r.score, m.updated = $ts",
        {"student": student, "rows": [{"id": k, "score": v} for k, v in scores.items()], "ts": now_ms()},
    )


# --------------------------------------------------------------------------
# Memory across sessions
# --------------------------------------------------------------------------


def start_session(g: Graph, student: str, ts: int | None = None) -> dict:
    sid = f"s_{uuid.uuid4().hex[:12]}"
    g.run(
        "MATCH (st:Student {id: $student}) CREATE (st)-[:HAD]->(:Session {id: $id, ts: $ts, summary: ''})",
        {"student": student, "id": sid, "ts": ts or now_ms()},
    )
    return {"id": sid}


def note_discussed(g: Graph, session: str, concepts: list[str]) -> None:
    if concepts:
        g.run(
            "MATCH (s:Session {id: $session}) UNWIND $ids AS cid "
            "MATCH (c:Concept {id: cid}) MERGE (s)-[:DISCUSSED]->(c)",
            {"session": session, "ids": list(dict.fromkeys(concepts))},
        )


def save_note(g: Graph, session: str, text: str, concepts: list[str], ts: int | None = None) -> dict:
    nid = f"n_{uuid.uuid4().hex[:10]}"
    g.run(
        "MATCH (s:Session {id: $session}) "
        "CREATE (s)-[:NOTED]->(n:Note {id: $id, text: $text, ts: $ts}) "
        "WITH n UNWIND $ids AS cid MATCH (c:Concept {id: cid}) MERGE (n)-[:ABOUT]->(c)",
        {"session": session, "id": nid, "text": text, "ts": ts or now_ms(), "ids": concepts or []},
    )
    # A note with no concepts still needs to exist: the UNWIND above yields no rows then.
    g.run(
        "MATCH (s:Session {id: $session}) WHERE NOT EXISTS { (s)-[:NOTED]->(:Note {id: $id}) } "
        "CREATE (s)-[:NOTED]->(:Note {id: $id, text: $text, ts: $ts})",
        {"session": session, "id": nid, "text": text, "ts": ts or now_ms()},
    )
    g.run("MATCH (s:Session {id: $session}) SET s.summary = $text", {"session": session, "text": text})
    note_discussed(g, session, concepts)
    return {"id": nid}


RECALL = """
MATCH (:Student {id: $student})-[:HAD]->(s:Session)
WHERE s.id <> $current AND (EXISTS { (s)-[:DISCUSSED]->() } OR EXISTS { (s)-[:NOTED]->() })
WITH s ORDER BY s.ts DESC LIMIT $limit
RETURN s.id AS id, s.ts AS ts, s.summary AS summary,
       [(s)-[:DISCUSSED]->(c:Concept) | c.name] AS discussed,
       [(s)-[:NOTED]->(n:Note) | n.text] AS notes,
       COUNT { (:Student {id: $student})-[:MADE]->(a:Attempt {session: s.id}) } AS attempts,
       COUNT { (:Student {id: $student})-[:MADE]->(a:Attempt {session: s.id, correct: true}) } AS correct
ORDER BY ts DESC
"""


def recall(g: Graph, student: str, current: str = "", limit: int = 5) -> dict[str, Any]:
    """What happened in the student's previous sessions: the agent's long-term memory."""
    params = {"student": student, "current": current or "", "limit": int(limit)}
    return {"sessions": g.run(RECALL, params), "cypher": RECALL.strip(), "params": params}


# --------------------------------------------------------------------------
# Writing new knowledge into the graph
# --------------------------------------------------------------------------


def upsert_concepts(g: Graph, concepts: list[dict], course: str | None = None) -> None:
    """MERGE concepts and their REQUIRES edges. Unknown prerequisites become concepts too.

    Names are matched against existing concepts first, so "the call stack" in new
    notes lands on the same node as "The Call Stack" from an earlier course.
    """
    known = {r["name"].strip().lower(): r["id"]
             for r in g.run("MATCH (c:Concept) RETURN c.id AS id, c.name AS name") if r["name"]}

    def resolve(name: str, explicit: str | None = None) -> str:
        if explicit:
            return explicit
        key = name.strip().lower()
        return known.get(key) or known.get(re.sub(r"^the\s+", "", key)) or slug(name)

    rows = []
    for c in concepts:
        if not c.get("name"):
            continue
        cid = resolve(c["name"], c.get("id"))
        known.setdefault(c["name"].strip().lower(), cid)
        rows.append({"id": cid, "name": c["name"].strip(), "summary": c.get("summary", ""),
                     "difficulty": int(c.get("difficulty", 2) or 2)})
    if not rows:
        return
    g.run(
        "UNWIND $rows AS r MERGE (c:Concept {id: r.id}) "
        "ON CREATE SET c.name = r.name, c.summary = r.summary, c.difficulty = r.difficulty "
        "ON MATCH SET c.summary = CASE WHEN coalesce(c.summary, '') = '' THEN r.summary ELSE c.summary END",
        {"rows": rows},
    )
    edges = []
    for c, row in zip([c for c in concepts if c.get("name")], rows):
        for pre in c.get("prerequisites", []) or []:
            pid = resolve(pre)
            if pid and pid != row["id"]:
                edges.append({"from": row["id"], "to": pid, "name": pre.strip()})
    if edges:
        g.run(
            "UNWIND $edges AS e MERGE (p:Concept {id: e.to}) ON CREATE SET p.name = e.name, p.summary = '', p.difficulty = 1",
            {"edges": edges},
        )
        g.run(
            "UNWIND $edges AS e MATCH (a:Concept {id: e.from}), (b:Concept {id: e.to}) "
            "WHERE NOT EXISTS { (b)-[:REQUIRES*1..8]->(a) } "  # never create a cycle
            "MERGE (a)-[:REQUIRES]->(b)",
            {"edges": edges},
        )
    if course:
        g.run(
            "MERGE (co:Course {id: $cid}) ON CREATE SET co.name = $name "
            "WITH co UNWIND $ids AS id MATCH (c:Concept {id: id}) MERGE (co)-[:COVERS]->(c)",
            {"cid": slug(course), "name": course, "ids": [r["id"] for r in rows]},
        )


def add_source(g: Graph, title: str, chunks: list[str], concept_names: dict[str, str]) -> dict:
    """Store a notes file as Source + Chunk nodes, linking each chunk to the concepts it mentions."""
    sid = f"src_{uuid.uuid4().hex[:10]}"
    g.run("CREATE (:Source {id: $id, title: $title, ts: $ts})", {"id": sid, "title": title, "ts": now_ms()})
    rows = []
    for i, text in enumerate(chunks):
        low = text.lower()
        mentions = [cid for cid, name in concept_names.items() if name.lower() in low]
        rows.append({"id": f"{sid}_{i}", "text": text, "mentions": mentions})
    g.run(
        "MATCH (s:Source {id: $sid}) UNWIND $rows AS r "
        "CREATE (ch:Chunk {id: r.id, text: r.text})-[:FROM]->(s) "
        "WITH ch, r UNWIND r.mentions AS cid MATCH (c:Concept {id: cid}) MERGE (ch)-[:MENTIONS]->(c)",
        {"sid": sid, "rows": rows},
    )
    return {"id": sid, "chunks": len(rows)}


# --------------------------------------------------------------------------
# Read-only Cypher for power users and MCP clients
# --------------------------------------------------------------------------

_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD|CALL|FOREACH|ALTER|IMPORT|COPY)\b", re.I)


def read_only_cypher(g: Graph, query: str, params: dict | None = None, limit: int = 200) -> list[dict]:
    if _WRITE.search(query):
        raise ValueError("Only read queries are allowed here (no CREATE/MERGE/SET/DELETE/...).")
    return g.run(query, params or {})[:limit]
