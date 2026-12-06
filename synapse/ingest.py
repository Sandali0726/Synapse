"""Turn a student's notes into concepts, prerequisites and quiz questions in the graph."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from . import llm
from . import queries as Q
from .db import Graph

MAX_CHARS = 400_000  # ~100k tokens; larger documents are rejected rather than silently cut

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "course": {"type": "string", "description": "Short name of the subject these notes cover"},
        "concepts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "summary": {"type": "string"},
                    "difficulty": {"type": "integer", "description": "1 (intro) to 5 (advanced)"},
                    "prerequisites": {"type": "array", "items": {"type": "string"}},
                    "questions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "options": {"type": "array", "items": {"type": "string"}},
                                "answer_index": {"type": "integer"},
                                "explanation": {"type": "string"},
                            },
                            "required": ["text", "options", "answer_index", "explanation"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["name", "summary", "difficulty", "prerequisites", "questions"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["course", "concepts"],
    "additionalProperties": False,
}

SYSTEM = """You build the knowledge graph behind a study companion. From a student's notes, \
extract the concepts they need to learn and the prerequisite relationships between them.

Rules:
- A concept is one teachable idea (e.g. "Recursion", "The Call Stack"), not a whole chapter.
- `prerequisites` lists the concepts a student must understand BEFORE this one. Only direct \
prerequisites: if A needs B and B needs C, list B under A, not C. Never create cycles.
- Reuse the exact name of an existing concept whenever the notes refer to the same idea, so the \
new notes connect to what the student has already studied. You may list an existing concept as \
a prerequisite without redefining it.
- `summary`: one or two sentences in plain language, based on the notes.
- `questions`: 1-2 multiple-choice questions per concept with exactly 4 options, one correct \
(`answer_index` is 0-based), and an `explanation` of why that answer is right. Questions should \
test understanding, not recall of wording.
- Typically 5-25 concepts, depending on how much the notes cover."""


def read_document(filename: str, data: bytes) -> str:
    """Extract text from an uploaded .txt / .md / .pdf file."""
    if filename.lower().endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return data.decode("utf-8", errors="replace")


def chunk(text: str, size: int = 1200) -> list[str]:
    """Split notes into paragraph-aligned chunks of roughly `size` characters."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if cur and len(cur) + len(p) > size:
            chunks.append(cur)
            cur = ""
        cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def extract(text: str, existing: list[dict]) -> dict:
    """Ask Claude for concepts, prerequisites and questions as schema-validated JSON."""
    known = "\n".join(f"- {c['name']}" for c in existing) or "(none yet)"
    response = llm.create(
        system=SYSTEM,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": EXTRACTION_SCHEMA}},
        messages=[{
            "role": "user",
            "content": f"Concepts already in the student's graph:\n{known}\n\n<notes>\n{text}\n</notes>",
        }],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to process these notes.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("These notes produced too much output; try uploading a smaller section.")
    return json.loads(llm.text_of(response))


def ingest(g: Graph, title: str, text: str, course: str | None = None) -> dict:
    """Read notes into the graph: concepts + REQUIRES edges + questions + source chunks."""
    text = text.strip()
    if not text:
        raise ValueError("The document is empty.")
    if len(text) > MAX_CHARS:
        raise ValueError(f"The document is {len(text):,} characters; the limit is {MAX_CHARS:,}. Split it into parts.")
    before = {c["id"] for c in Q.all_concepts(g)}
    data = extract(text, Q.all_concepts(g))
    concepts = data.get("concepts", [])
    Q.upsert_concepts(g, concepts, course=course or data.get("course") or title)
    questions = 0
    for c in concepts:
        cid = _resolve(g, c["name"])
        if cid:
            questions += Q.add_questions(g, cid, c.get("questions", []))
    names = {c["id"]: c["name"] for c in Q.all_concepts(g)}
    source = Q.add_source(g, title, chunk(text), names)
    after = {c["id"] for c in Q.all_concepts(g)}
    touched = sorted({_resolve(g, c["name"]) for c in concepts} - {None})
    return {
        "source": source, "course": data.get("course"), "concepts": touched,
        "new_concepts": sorted(after - before), "questions": questions,
    }


def _resolve(g: Graph, name: str) -> str | None:
    row = g.one(
        "MATCH (c:Concept) WHERE toLower(c.name) IN [$n, 'the ' + $n] OR c.id = $id RETURN c.id AS id LIMIT 1",
        {"n": re.sub(r"^the\s+", "", name.strip().lower()), "id": Q.slug(name)},
    )
    return row["id"] if row else None


def ingest_file(g: Graph, path: str | Path, course: str | None = None) -> dict:
    p = Path(path)
    return ingest(g, p.name, read_document(p.name, p.read_bytes()), course)
