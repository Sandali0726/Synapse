"""FastAPI app: the web UI and a small JSON API over the graph."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ingest, llm, tutor
from . import queries as Q
from .db import DEFAULT_STORE, Graph
from .seed import is_empty, load_course

WEB = Path(__file__).resolve().parent.parent / "web"
DEFAULT_STUDENT = os.environ.get("SYNAPSE_STUDENT", "alex")

state: dict = {}


def graph() -> Graph:
    return state["graph"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = os.environ.get("SYNAPSE_DB", str(DEFAULT_STORE))
    g = Graph(store)
    if is_empty(g):
        load_course(g)
    Q.ensure_student(g, DEFAULT_STUDENT, DEFAULT_STUDENT.title())
    state["graph"], state["store"] = g, store
    yield
    g.close()


app = FastAPI(title="Synapse", lifespan=lifespan)


def _concept(cid: str, student: str) -> dict:
    c = Q.concept_brief(graph(), student, cid)
    if c is None:
        raise HTTPException(404, f"Unknown concept '{cid}'")
    return c


@app.get("/api/status")
def status(student: str = DEFAULT_STUDENT):
    return {
        "claude": llm.available(), "model": llm.MODEL, "store": state["store"],
        "stats": Q.stats(graph()), "student": Q.ensure_student(graph(), student),
    }


@app.get("/api/graph")
def get_graph(student: str = DEFAULT_STUDENT):
    return Q.graph_view(graph(), student)


@app.get("/api/concepts")
def search(q: str = ""):
    return Q.search_concepts(graph(), q) if q else Q.all_concepts(graph())


@app.get("/api/concepts/{cid}")
def concept(cid: str, student: str = DEFAULT_STUDENT):
    _concept(cid, student)
    return Q.concept_details(graph(), student, cid)


@app.get("/api/gap/{cid}")
def gap(cid: str, student: str = DEFAULT_STUDENT):
    _concept(cid, student)
    return Q.root_gap(graph(), student, cid)


@app.get("/api/path/{cid}")
def path(cid: str, student: str = DEFAULT_STUDENT):
    _concept(cid, student)
    return Q.learning_path(graph(), student, cid)


@app.get("/api/frontier")
def ready(student: str = DEFAULT_STUDENT):
    return Q.frontier(graph(), student)


@app.get("/api/impact/{cid}")
def impact(cid: str, student: str = DEFAULT_STUDENT):
    _concept(cid, student)
    return Q.impact(graph(), student, cid)


@app.get("/api/quiz/{cid}")
def quiz(cid: str, student: str = DEFAULT_STUDENT):
    _concept(cid, student)
    q = Q.pick_question(graph(), student, cid)
    if q is None:
        raise HTTPException(404, "No questions for this concept yet")
    return q


class Answer(BaseModel):
    question: str
    choice: int
    student: str = DEFAULT_STUDENT
    session: str | None = None


@app.post("/api/answer")
def answer(a: Answer):
    try:
        return Q.answer_question(graph(), a.student, a.question, a.choice, a.session)
    except KeyError as e:
        raise HTTPException(404, str(e))


class SessionIn(BaseModel):
    student: str = DEFAULT_STUDENT


@app.post("/api/session")
def new_session(s: SessionIn):
    Q.ensure_student(graph(), s.student)
    memory = Q.recall(graph(), s.student)  # read before creating the new session
    sess = Q.start_session(graph(), s.student)
    return {"session": sess["id"], "memory": memory}


@app.get("/api/memory")
def memory(student: str = DEFAULT_STUDENT, current: str = ""):
    return Q.recall(graph(), student, current=current)


class ChatIn(BaseModel):
    message: str
    session: str
    student: str = DEFAULT_STUDENT
    history: list[dict] = []


@app.post("/api/chat")
def chat(c: ChatIn):
    import anthropic

    try:
        return tutor.chat(graph(), c.student, c.session, c.message, c.history)
    except anthropic.AuthenticationError:
        raise HTTPException(401, "The Claude API key was rejected. Check ANTHROPIC_API_KEY.")
    except anthropic.RateLimitError:
        raise HTTPException(429, "Claude is rate limited right now. Try again in a minute.")
    except anthropic.APIConnectionError:
        raise HTTPException(503, "Couldn't reach the Claude API. Check your connection.")
    except anthropic.APIStatusError as e:
        raise HTTPException(502, f"Claude API error: {e.message}")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), course: str = Form("")):
    if not llm.available():
        raise HTTPException(400, "Reading new notes needs Claude. Set ANTHROPIC_API_KEY and restart.")
    data = await file.read()
    try:
        text = ingest.read_document(file.filename or "notes.txt", data)
        return ingest.ingest(graph(), file.filename or "notes", text, course or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))


class CypherIn(BaseModel):
    query: str
    params: dict = {}


@app.post("/api/cypher")
def cypher(c: CypherIn):
    try:
        return {"rows": Q.read_only_cypher(graph(), c.query, c.params)}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Query failed: {e}")


class NoteIn(BaseModel):
    text: str
    concepts: list[str] = []
    student: str = DEFAULT_STUDENT
    session: str | None = None


@app.post("/api/note")
def note(n: NoteIn):
    session = n.session or Q.start_session(graph(), n.student)["id"]
    return Q.save_note(graph(), session, n.text, n.concepts) | {"session": session}


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")
