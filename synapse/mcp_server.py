"""MCP server: the same study memory, inside Claude Desktop, Claude Code or any MCP client.

Relate allows one writer per store, and the web app keeps the store open. So
this server never holds the store lock. If the web app is running it calls the
app's API; otherwise it opens the store only for the length of each call.

Run it with `synapse mcp` (stdio transport).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any

import httpx
from mcp.server import MCPServer

from . import queries as Q
from .db import DEFAULT_STORE, Graph

API = os.environ.get("SYNAPSE_API", "http://127.0.0.1:8000")
STORE = os.environ.get("SYNAPSE_DB", str(DEFAULT_STORE))
STUDENT = os.environ.get("SYNAPSE_STUDENT", "alex")

server = MCPServer(
    name="synapse",
    instructions=(
        "Synapse is a student's study memory: a graph of concepts linked by prerequisites "
        "(REQUIRES), with the student's mastery score per concept (mastered at >= 0.6) and "
        "notes from past study sessions. When the student is stuck on a topic, call "
        "find_root_gap to trace it back to the weakest foundation. Concept ids look like "
        "`dynamic_programming`; use search_concepts when unsure."
    ),
)


def _api(method: str, path: str, **kw) -> Any | None:
    """Call the running web app, or return None when it isn't running."""
    try:
        r = httpx.request(method, API + path, timeout=30, **kw)
    except httpx.TransportError:
        return None
    if r.status_code >= 400:
        raise ValueError(r.json().get("detail", r.text))
    return r.json()


@contextmanager
def _store(write: bool = False):
    g = Graph(STORE, read_only=not write)
    try:
        yield g
    finally:
        g.close()


@server.tool()
def search_concepts(query: str) -> list[dict]:
    """Find concepts in the student's graph by name or keyword."""
    res = _api("GET", "/api/concepts", params={"q": query})
    if res is None:
        with _store() as g:
            res = Q.search_concepts(g, query)
    return res


@server.tool()
def find_root_gap(concept_id: str, student: str = STUDENT) -> dict:
    """Trace why a student is stuck: walk the prerequisite chain back from a concept to the
    deepest unmastered prerequisites (root gaps). Returns each gap with its path."""
    res = _api("GET", f"/api/gap/{concept_id}", params={"student": student})
    if res is None:
        with _store() as g:
            res = Q.root_gap(g, student, concept_id)
    return res


@server.tool()
def learning_path(concept_id: str, student: str = STUDENT) -> dict:
    """Unmastered concepts to study, prerequisites first, to reach a goal concept."""
    res = _api("GET", f"/api/path/{concept_id}", params={"student": student})
    if res is None:
        with _store() as g:
            res = Q.learning_path(g, student, concept_id)
    return res


@server.tool()
def ready_to_learn(student: str = STUDENT) -> dict:
    """Concepts the student can learn now: every prerequisite mastered, the concept itself not yet."""
    res = _api("GET", "/api/frontier", params={"student": student})
    if res is None:
        with _store() as g:
            res = Q.frontier(g, student)
    return res


@server.tool()
def concept_details(concept_id: str, student: str = STUDENT) -> dict:
    """Summary, mastery, prerequisites, dependents and the student's own notes for one concept."""
    res = _api("GET", f"/api/concepts/{concept_id}", params={"student": student})
    if res is None:
        with _store() as g:
            res = Q.concept_details(g, student, concept_id) or {"error": f"unknown concept {concept_id}"}
    return res


@server.tool()
def recall_memory(student: str = STUDENT) -> dict:
    """The student's recent study sessions: what was discussed, quiz results and saved notes."""
    res = _api("GET", "/api/memory", params={"student": student})
    if res is None:
        with _store() as g:
            res = Q.recall(g, student)
    return res


@server.tool()
def save_memory(note: str, concept_ids: list[str], student: str = STUDENT) -> dict:
    """Save a note about the student's learning (e.g. a misconception) for future sessions."""
    res = _api("POST", "/api/note", json={"text": note, "concepts": concept_ids, "student": student})
    if res is None:
        with _store(write=True) as g:
            sess = Q.start_session(g, student)
            res = Q.save_note(g, sess["id"], note, concept_ids) | {"session": sess["id"]}
    return res


@server.tool()
def run_cypher(query: str) -> list[dict]:
    """Run a read-only Cypher query on the study graph. Labels: Concept, Student, Question,
    Attempt, Session, Note, Source, Chunk, Course. Relationships: REQUIRES, MASTERY {score},
    TESTS, MADE, ON, HAD, DISCUSSED, NOTED, ABOUT, MENTIONS, FROM, COVERS."""
    res = _api("POST", "/api/cypher", json={"query": query})
    if res is None:
        with _store() as g:
            return Q.read_only_cypher(g, query)
    return res["rows"]


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
