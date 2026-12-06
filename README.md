# Synapse: find the real reason you're stuck

Synapse is a study companion that remembers what you know as a **knowledge graph** in [Relate](https://relatedb.ai), Neo4j's embedded graph database. When you're stuck on a topic, it walks the prerequisite chain backwards to the concept that is actually missing.

> "You're stuck on **Dynamic Programming** because of something earlier in the chain:
> Dynamic Programming → Memoization → Recursion → **The Call Stack**.
> Fix that first and the rest gets much easier."

![Synapse tracing Dynamic Programming back to the call stack, with the Cypher behind it](docs/root-gap.png)

Students usually re-read the chapter they're stuck on, but the real gap is often two or three topics earlier. Finding it means following prerequisites several steps back while checking what this particular student has mastered. That is a graph traversal, so the memory is a graph.

## How Synapse uses Relate, and why

**The whole memory is one Relate store, `data/synapse.rl`.** It holds the concepts and their prerequisites, the student's mastery of each concept, every quiz attempt, the notes they uploaded and what happened in each study session. There's no database server to run. Relate is embedded in the Python process (`pip install relate-db`), and the store is a single file you can commit, copy or open from the CLI.

### The graph

```mermaid
graph LR
  Course -- COVERS --> Concept
  Concept -- "REQUIRES (prerequisite)" --> Concept
  Student -- "MASTERY {score}" --> Concept
  Question -- TESTS --> Concept
  Student -- MADE --> Attempt -- ON --> Question
  Student -- HAD --> Session -- DISCUSSED --> Concept
  Session -- NOTED --> Note -- ABOUT --> Concept
  Chunk -- FROM --> Source
  Chunk -- MENTIONS --> Concept
```

### Questions only a graph answers well

Every query is in [`synapse/queries.py`](synapse/queries.py), and the UI shows the Cypher behind each answer ("Show Cypher").

| Question | How the graph answers it |
|---|---|
| **Why am I stuck on X?** (root gap) | Follow `REQUIRES*1..8` from X. Keep the paths made only of concepts the student hasn't mastered, and return the deepest ones whose own prerequisites *are* mastered. This is a variable-length path match combined with an `EXISTS {}` subquery over the student's `MASTERY` edges. |
| **What order should I study in?** | Every unmastered concept below a goal, sorted by its longest prerequisite chain. That sort is a valid topological order. |
| **What am I ready to learn?** | Concepts whose prerequisites are all mastered (`ALL(... [(c)-[:REQUIRES]->(p) \| p] ...)`), ranked by how many later concepts they unlock (`COUNT { (:Concept)-[:REQUIRES*]->(c) }`). |
| **What does this unlock?** | The same traversal in reverse: everything that transitively depends on a concept. |
| **What did we do last time?** | `Session` nodes with `DISCUSSED` concepts, `Note`s and attempts. The tutor reads them at the start of the next session. |

The root-gap query, as Synapse runs it:

```cypher
MATCH p = (t:Concept {id: $concept})-[:REQUIRES*1..8]->(g:Concept)
OPTIONAL MATCH (:Student {id: $student})-[m:MASTERY]->(g)
WITH p, g, coalesce(m.score, 0.0) AS score
WHERE score < $threshold
  AND NOT EXISTS {                       -- g's own prerequisites are fine
    MATCH (g)-[:REQUIRES]->(h:Concept)
    OPTIONAL MATCH (:Student {id: $student})-[m2:MASTERY]->(h)
    WITH h, coalesce(m2.score, 0.0) AS hs WHERE hs < $threshold
    RETURN h }
  AND ALL(n IN nodes(p)[1..] WHERE       -- reached through a chain of weak concepts
        coalesce([(:Student {id: $student})-[x:MASTERY]->(n) | x.score][0], 0.0) < $threshold)
RETURN g.id AS id, g.name AS name, score, [n IN nodes(p) | n.id] AS path, length(p) AS depth
ORDER BY depth DESC, score ASC
```

### Why Relate in particular

- **Agent memory that survives sessions.** The tutor writes what it learned (misconceptions, root gaps it found, what it recommended) into the graph. The next session starts by recalling it, so recall is a `MATCH`.
- **Private and local.** A student's notes and quiz history stay in one file on their laptop. Apart from the optional calls to Claude, everything runs offline, and the graph-drawing libraries are vendored too.
- **New notes join the existing graph.** When you upload notes, concepts you already have are matched by name, so a new lecture on Longest Common Subsequence immediately links into *Dynamic Programming* and *Strings*. The root-gap finder then works across both courses.
- **The same memory in any agent, over MCP.** `synapse mcp` exposes the graph to Claude Desktop, Claude Code or any MCP client.

## Quick start

You need Python 3.10 or later.

```bash
git clone https://github.com/Sandali0726/Synapse.git
```

```bash
cd Synapse && python -m venv .venv && . .venv/bin/activate
```

```bash
pip install -e .
```

```bash
synapse
```

Open http://127.0.0.1:8000. The committed store `data/synapse.rl` already contains an **Intro to Algorithms** course (30 concepts, 46 prerequisites, 35 questions) and a demo student, Alex, partway through learning. Alex had trouble with DP yesterday. Try these:

1. Click **Stuck on DP**. The graph highlights Dynamic Programming → Memoization → Recursion → **The Call Stack**, and a quiz on the call stack appears.
2. Answer the quiz. Mastery updates and the node changes colour. A wrong answer traces its own root gap.
3. Tick **Show Cypher** to see the query behind each answer.
4. Reload the page. Synapse welcomes Alex back with what it remembered from the session you just had.

![The next session starts from memory](docs/memory.png)

### With Claude (recommended)

Without credentials, Synapse runs in **demo mode**: every graph feature works, and a simple rule-based tutor answers in chat. With Claude you get a conversational tutor that decides which graph tools to call, and you can **upload your own notes** (`.md`, `.txt` or `.pdf`). Sign in with `ant auth login`, or set an API key:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

Then restart `synapse`. The badge in the header changes to **Claude tutor**. The model defaults to `claude-opus-5-5`; set `SYNAPSE_MODEL` to change it. To try uploading notes, use `seed/sample-notes.md`.

Two things happen with Claude:

- **Reading notes** ([`synapse/ingest.py`](synapse/ingest.py)): Claude extracts concepts, direct prerequisites and multiple-choice questions as schema-validated JSON. Synapse then `MERGE`s them into the graph, reuses existing concepts by name, refuses edges that would create a cycle, and links each note chunk to the concepts it mentions.
- **Tutoring** ([`synapse/tutor.py`](synapse/tutor.py)): a tool-use loop where Claude calls `find_root_gap`, `learning_path`, `ready_to_learn`, `concept_details`, `recall_memory`, `start_quiz` and `save_memory`. Each of these is a Cypher query or write on the store. The model never guesses what the student knows.

## Use the same memory from Claude Desktop (MCP)

Add this to Claude Desktop's `claude_desktop_config.json`, using the absolute path to your clone:

```json
{
  "mcpServers": {
    "synapse": {
      "command": "/path/to/Synapse/.venv/bin/synapse",
      "args": ["mcp"]
    }
  }
}
```

For Claude Code, run this instead:

```bash
claude mcp add synapse -- /path/to/Synapse/.venv/bin/synapse mcp
```

Then ask something like *"Why is Alex stuck on Dijkstra's algorithm?"* The tools are `find_root_gap`, `learning_path`, `ready_to_learn`, `concept_details`, `search_concepts`, `recall_memory`, `save_memory` and a read-only `run_cypher`.

Relate allows one writer per store. So the MCP server never holds the store lock: if the web app is running it goes through the app's API (`SYNAPSE_API`, default `http://127.0.0.1:8000`), and otherwise it opens the store only for the duration of each call.

## Query the store yourself

From Python:

```python
import relate
conn = relate.connect("data/synapse.rl", read_only=True)
for row in conn.execute("""
    MATCH (s:Student {id: 'alex'})-[m:MASTERY]->(c:Concept)
    WHERE m.score < 0.6 RETURN c.name AS concept, m.score AS score ORDER BY score"""):
    print(row.concept, row.score)
```

With the [Relate CLI](https://github.com/relatedb/relate#install) (installed separately from the Python package):

```bash
relate -d data/synapse.rl "MATCH (c:Concept)-[:REQUIRES]->(p:Concept) RETURN c.name, p.name LIMIT 10"
```

Stop the web app first: a running app holds the store's write lock.

## Commands

| Command | What it does |
|---|---|
| `synapse` / `synapse serve [--port 8000] [--open]` | Start the web app |
| `synapse ingest notes.md [--course "Algorithms"]` | Read a notes file into the graph (needs Claude) |
| `synapse seed` | Load the sample course and demo student into the store |
| `synapse mcp` | Run the MCP server on stdio |
| `synapse --db path/to/other.rl ...` | Use a different store |
| `python scripts/seed.py --fresh` | Rebuild `data/synapse.rl` from `seed/` |

## Project layout

```
synapse/
  db.py          Relate connection, owned by one thread (Relate connections are thread-bound)
  queries.py     every Cypher query: root gap, learning path, frontier, impact, mastery, memory
  tutor.py       Claude tool-use loop over the graph, plus the demo-mode tutor
  ingest.py      notes / PDF -> concepts, prerequisites and questions -> graph
  app.py         FastAPI: web UI and JSON API
  mcp_server.py  MCP server over stdio
web/             one page: chat, quiz, Cytoscape graph view (libraries vendored)
seed/            sample course (algorithms.json) and sample notes
data/synapse.rl  the committed demo store
tests/           pytest, on in-memory Relate graphs; Claude calls are faked
```

## Tests

```bash
pip install -e ".[dev]" && pytest
```

The tests cover the graph reasoning (root gaps, topological order, the frontier, impact, cycle prevention), mastery updates, memory across sessions, persistence to a `.rl` file, the API, the demo tutor, and the Claude tool loop and note ingestion with a fake client.

## How mastery works

Each correct answer closes 35% of the gap to 1.0, and each wrong answer cuts the score by 40%. A first attempt starts from 0.3. A concept counts as mastered at 0.6. The model is deliberately simple and explainable, so the interesting part is the graph: a wrong answer on DP lowers DP's score, and then the traversal explains *which foundation* to fix.

## License

Apache-2.0
