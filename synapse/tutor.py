"""The tutor agent: Claude reasoning over the Relate graph through tools.

The model never guesses what a student knows. It asks the graph: root gaps,
learning paths, the ready-to-learn frontier and past sessions are all
multi-hop Cypher queries (see queries.py). Every tool call is recorded so the
UI can highlight the path it found and show the Cypher behind it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from . import llm
from . import queries as Q
from .db import Graph

SYSTEM = """You are Synapse, a patient study companion. The student's knowledge lives in a \
graph: concepts connected by REQUIRES edges (prerequisites), plus the student's mastery score \
(0-1, mastered at >= 0.6) for each concept, their quiz history, and notes from past sessions.

How to help:
- Ground every claim about what the student knows in the graph. Use the tools; don't guess.
- When the student is stuck on something, call find_root_gap on that concept. The real problem \
is often several prerequisites earlier. Explain the chain ("DP builds on memoization, which \
builds on recursion, which builds on the call stack, and that's the weak link"), then teach the \
root gap first.
- Concept ids look like `dynamic_programming`. If you aren't sure of an id, call search_concepts.
- To check understanding, call start_quiz; the app shows the question to the student. Don't \
write your own multiple-choice question in the chat.
- At the start of a conversation, use recall_memory if the student refers to earlier work or \
asks what to do next.
- When you learn something worth remembering for next time (a misconception, what you \
recommended), call save_memory with a short note.
- Teach briefly: short paragraphs, one small example, plain language. End with one concrete \
next step."""

TOOLS = [
    {
        "name": "search_concepts",
        "description": "Find concepts in the graph by name or keyword. Returns ids, names and summaries.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                         "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "find_root_gap",
        "description": "Walk the prerequisite chain back from a concept the student is stuck on to the "
                       "deepest unmastered prerequisites (the root gaps), with the path to each.",
        "input_schema": {"type": "object", "properties": {"concept_id": {"type": "string"}},
                         "required": ["concept_id"], "additionalProperties": False},
    },
    {
        "name": "learning_path",
        "description": "Ordered list of unmastered concepts to study, prerequisites first, to reach a goal concept.",
        "input_schema": {"type": "object", "properties": {"concept_id": {"type": "string"}},
                         "required": ["concept_id"], "additionalProperties": False},
    },
    {
        "name": "ready_to_learn",
        "description": "Concepts the student can learn right now: not mastered, but every prerequisite is. "
                       "Sorted by how many later concepts each one unlocks.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "concept_details",
        "description": "Summary, mastery score, direct prerequisites, dependents and the student's own notes for one concept.",
        "input_schema": {"type": "object", "properties": {"concept_id": {"type": "string"}},
                         "required": ["concept_id"], "additionalProperties": False},
    },
    {
        "name": "recall_memory",
        "description": "The student's previous study sessions: what was discussed, quiz results and saved notes.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "start_quiz",
        "description": "Show the student a multiple-choice question on a concept. Their answer updates mastery.",
        "input_schema": {"type": "object", "properties": {"concept_id": {"type": "string"}},
                         "required": ["concept_id"], "additionalProperties": False},
    },
    {
        "name": "save_memory",
        "description": "Save a short note about this session for future sessions (misconceptions, progress, "
                       "what you recommended), linked to the concepts it is about.",
        "input_schema": {"type": "object", "properties": {
            "note": {"type": "string"},
            "concept_ids": {"type": "array", "items": {"type": "string"}},
        }, "required": ["note", "concept_ids"], "additionalProperties": False},
    },
]


@dataclass
class Turn:
    """Everything the UI needs from one tutor reply."""

    reply: str = ""
    steps: list[dict] = field(default_factory=list)  # tool calls with their Cypher
    highlight: list[str] = field(default_factory=list)  # concept ids on the path that matters
    quiz: dict | None = None
    discussed: list[str] = field(default_factory=list)
    mode: str = "claude"

    def as_dict(self) -> dict:
        return {"reply": self.reply, "steps": self.steps, "highlight": self.highlight,
                "quiz": self.quiz, "discussed": self.discussed, "mode": self.mode}


class Tools:
    """Executes tool calls against the graph and records what they found."""

    def __init__(self, g: Graph, student: str, session: str, turn: Turn):
        self.g, self.student, self.session, self.turn = g, student, session, turn

    def _known(self, cid: str) -> str:
        if Q.concept_brief(self.g, self.student, cid) is None:
            hits = Q.search_concepts(self.g, cid.replace("_", " "))
            if not hits:
                raise ValueError(f"No concept with id '{cid}'. Use search_concepts first.")
            cid = hits[0]["id"]
        if cid not in self.turn.discussed:
            self.turn.discussed.append(cid)
        return cid

    def run(self, name: str, args: dict) -> Any:
        fn = getattr(self, f"t_{name}", None)
        if fn is None:
            raise ValueError(f"unknown tool {name}")
        return fn(**args)

    def _step(self, name: str, args: dict, cypher: str | None, summary: str) -> None:
        self.turn.steps.append({"tool": name, "args": args, "cypher": cypher, "summary": summary})

    def t_search_concepts(self, query: str):
        hits = Q.search_concepts(self.g, query)
        self._step("search_concepts", {"query": query}, Q.SEARCH.strip(), f"{len(hits)} match(es)")
        return hits

    def t_find_root_gap(self, concept_id: str):
        cid = self._known(concept_id)
        res = Q.root_gap(self.g, self.student, cid)
        if res["gaps"]:
            self.turn.highlight = list(dict.fromkeys(res["gaps"][0]["path"]))
            summary = "root gap: " + ", ".join(gp["name"] for gp in res["gaps"])
        else:
            self.turn.highlight = [cid]
            summary = "no weak prerequisites"
        self._step("find_root_gap", {"concept_id": cid}, res["cypher"], summary)
        return {"target": res["target"], "gaps": res["gaps"]}

    def t_learning_path(self, concept_id: str):
        cid = self._known(concept_id)
        res = Q.learning_path(self.g, self.student, cid)
        self.turn.highlight = [s["id"] for s in res["steps"]]
        self._step("learning_path", {"concept_id": cid}, res["cypher"], f"{len(res['steps'])} step(s)")
        return res["steps"]

    def t_ready_to_learn(self):
        res = Q.frontier(self.g, self.student)
        self._step("ready_to_learn", {}, res["cypher"], f"{len(res['ready'])} ready")
        return res["ready"]

    def t_concept_details(self, concept_id: str):
        cid = self._known(concept_id)
        res = Q.concept_details(self.g, self.student, cid)
        cypher = res.pop("cypher", None)
        self._step("concept_details", {"concept_id": cid}, cypher, res["name"])
        return res

    def t_recall_memory(self):
        res = Q.recall(self.g, self.student, current=self.session)
        self._step("recall_memory", {}, res["cypher"], f"{len(res['sessions'])} past session(s)")
        return res["sessions"]

    def t_start_quiz(self, concept_id: str):
        cid = self._known(concept_id)
        q = Q.pick_question(self.g, self.student, cid)
        self._step("start_quiz", {"concept_id": cid}, Q.PICK_QUESTION.strip(), "question shown" if q else "no questions")
        if not q:
            return {"shown": False, "reason": "No questions exist for this concept yet."}
        self.turn.quiz = q
        return {"shown": True, "question": q["text"], "note": "The app is showing this to the student now; "
                "don't reveal the answer, and wait for their result."}

    def t_save_memory(self, note: str, concept_ids: list[str]):
        ids = []
        for c in concept_ids:
            try:
                ids.append(self._known(c))
            except ValueError:
                pass
        Q.save_note(self.g, self.session, note, ids)
        self._step("save_memory", {"note": note, "concept_ids": ids}, None, "saved to graph")
        return {"saved": True}


def history_to_messages(history: list[dict]) -> list[dict]:
    """The client keeps the visible transcript; only user/assistant text is replayed."""
    msgs = []
    for h in history[-20:]:
        role = h.get("role")
        text = (h.get("text") or "").strip()
        if role in ("user", "assistant") and text:
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n\n" + text
            else:
                msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def chat(g: Graph, student: str, session: str, message: str, history: list[dict] | None = None,
         max_rounds: int = 8) -> dict:
    turn = Turn()
    tools = Tools(g, student, session, turn)
    if not llm.available():
        offline_reply(g, student, message, tools)
    else:
        messages = history_to_messages(history or []) + [{"role": "user", "content": message}]
        if len(messages) > 1 and messages[-2]["role"] == "user":
            messages[-2:] = [{"role": "user", "content": messages[-2]["content"] + "\n\n" + message}]
        name = (g.one("MATCH (s:Student {id: $id}) RETURN s.name AS n", {"id": student}) or {}).get("n", student)
        system = SYSTEM + f"\n\nThe student's name is {name}."
        response = None
        for _ in range(max_rounds):
            response = llm.create(system=system, tools=TOOLS, messages=messages,
                                  output_config={"effort": "medium"})
            if response.stop_reason == "refusal":
                turn.reply = "Sorry, I can't help with that one. Let's get back to your studies."
                break
            if response.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": response.content})
                continue
            uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not uses:
                break
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for u in uses:
                try:
                    out = tools.run(u.name, dict(u.input or {}))
                    results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out, default=str)})
                except Exception as e:  # report the error to the model so it can recover
                    results.append({"type": "tool_result", "tool_use_id": u.id, "content": f"Error: {e}", "is_error": True})
            messages.append({"role": "user", "content": results})
        if not turn.reply:
            turn.reply = llm.text_of(response) if response is not None else ""
            if not turn.reply:
                turn.reply = "I looked at your graph; see the highlighted concepts."
    Q.note_discussed(g, session, turn.discussed)
    _auto_note(g, session, turn)
    return turn.as_dict()


def _auto_note(g: Graph, session: str, turn: Turn) -> None:
    """Remember every root gap found, even if the model didn't call save_memory itself."""
    if any(st["tool"] == "save_memory" for st in turn.steps):
        return
    for st in turn.steps:
        if st["tool"] == "find_root_gap" and st["summary"].startswith("root gap:") and turn.highlight:
            names = {c["id"]: c["name"] for c in Q.all_concepts(g)}
            path = [names.get(x, x) for x in turn.highlight]
            note = (f"Stuck on {path[0]}. The graph traced it back to {st['summary'][len('root gap: '):]} "
                    f"({' -> '.join(path)}). Review that first.")
            Q.save_note(g, session, note, [turn.highlight[0], turn.highlight[-1]])
            return


# ----------------------------------------------------------------------------
# Demo mode: no API key. A small rule-based tutor over the same graph tools.
# ----------------------------------------------------------------------------


def _find_concept(g: Graph, text: str) -> dict | None:
    low = text.lower()
    best = None
    for c in Q.all_concepts(g):
        names = {c["name"].lower(), c["id"].replace("_", " ")}
        names |= {n.replace("the ", "", 1) for n in names}
        initials = "".join(w[0] for w in c["name"].lower().split() if w[0].isalnum())
        if len(initials) >= 2:
            names.add(initials)
        for n in names:
            if len(n) >= 2 and f" {n} " in f" {low} ".replace("?", " ").replace(".", " ").replace(",", " "):
                if best is None or len(n) > best[1]:
                    best = (c, len(n))
    return best[0] if best else None


def offline_reply(g: Graph, student: str, message: str, tools: Tools) -> None:
    turn = tools.turn
    turn.mode = "demo"
    low = message.lower()
    concept = _find_concept(g, message)
    if any(w in low for w in ("last time", "remember", "previous", "yesterday", "welcome")):
        sessions = tools.t_recall_memory()
        if sessions:
            s = sessions[0]
            turn.reply = (f"Last time we worked on {', '.join(s['discussed']) or 'a few topics'}. "
                          f"My note from then: \"{s['summary']}\"")
        else:
            turn.reply = "This is our first session; there's nothing in memory yet."
        return
    if concept is None:
        ready = tools.t_ready_to_learn()
        if ready:
            names = ", ".join(r["name"] for r in ready[:3])
            turn.highlight = [r["id"] for r in ready[:3]]
            turn.reply = (f"You're ready to learn: {names}. {ready[0]['name']} unlocks "
                          f"{ready[0]['unlocks']} later concepts, so I'd start there. "
                          "Tell me a topic you're stuck on and I'll trace it back to the real gap.")
        else:
            turn.reply = "You've mastered everything in your graph. Upload new notes to keep going."
        return
    cid = concept["id"]
    if any(w in low for w in ("quiz", "test me", "question")):
        tools.t_start_quiz(cid)
        turn.reply = f"Here's a question on {concept['name']}." if turn.quiz else f"I don't have questions on {concept['name']} yet."
        return
    if any(w in low for w in ("path", "plan", "learn", "order", "roadmap")) and "stuck" not in low:
        steps = tools.t_learning_path(cid)
        if steps:
            turn.reply = f"To reach {concept['name']}, study in this order: " + " → ".join(s["name"] for s in steps) + "."
        else:
            turn.reply = f"You've already mastered {concept['name']} and everything it needs."
        return
    res = tools.t_find_root_gap(cid)
    if not res["gaps"]:
        d = tools.t_concept_details(cid)
        turn.reply = (f"All the prerequisites of {concept['name']} look solid, so the gap is in {concept['name']} itself. "
                      f"{d.get('summary') or ''} Want a quick quiz on it?")
        return
    gap = res["gaps"][0]
    names = {c["id"]: c["name"] for c in Q.all_concepts(g)}
    chain = " → ".join(names.get(x, x) for x in gap["path"])
    details = tools.t_concept_details(gap["id"])
    turn.reply = (f"You're stuck on {concept['name']} because of something earlier in the chain: {chain}. "
                  f"Your weakest foundation is **{gap['name']}** (mastery {gap['score']:.0%}). "
                  f"{details.get('summary') or ''} Fix that first and the rest gets much easier. "
                  f"Let's check it with a question.")
    tools.t_start_quiz(gap["id"])
    turn.highlight = list(dict.fromkeys(gap["path"]))
