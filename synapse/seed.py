"""Load a course JSON file (concepts, prerequisites, questions) into the graph."""

from __future__ import annotations

import json
from pathlib import Path

from . import queries as Q
from .db import Graph

SEED_DIR = Path(__file__).resolve().parent.parent / "seed"
DEFAULT_COURSE = SEED_DIR / "algorithms.json"


def load_course(g: Graph, path: Path = DEFAULT_COURSE, with_demo_student: bool = True) -> dict:
    data = json.loads(Path(path).read_text())
    concepts = data["concepts"]
    Q.upsert_concepts(g, concepts, course=data.get("course"))
    questions = 0
    for c in concepts:
        qs = [dict(q, id=f"seed_{c['id']}_{i}") for i, q in enumerate(c.get("questions", []))]
        questions += Q.add_questions(g, c["id"], qs)
    demo = data.get("demo_student")
    if with_demo_student and demo:
        Q.ensure_student(g, demo["id"], demo.get("name"))
        Q.set_mastery(g, demo["id"], demo.get("mastery", {}))
        past = demo.get("past_session")
        if past and not g.one("MATCH (:Student {id: $id})-[:HAD]->(s:Session) RETURN s.id AS id LIMIT 1", {"id": demo["id"]}):
            ts = Q.now_ms() - int(past.get("days_ago", 1) * 86_400_000)
            sess = Q.start_session(g, demo["id"], ts=ts)
            Q.save_note(g, sess["id"], past["note"], past.get("discussed", []), ts=ts)
    return {"concepts": len(concepts), "questions": questions}


def is_empty(g: Graph) -> bool:
    return (g.one("RETURN COUNT { (:Concept) } AS n") or {}).get("n", 0) == 0
