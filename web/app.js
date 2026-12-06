// Synapse web client: chat + quiz on the left, the live knowledge graph on the right.

const state = { student: "alex", session: null, history: [], cy: null, names: {}, lastSteps: [] };
const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function md(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
}
function toast(msg, ms = 3500) {
  const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {},
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}
const q = (p) => `${p}${p.includes("?") ? "&" : "?"}student=${encodeURIComponent(state.student)}`;

// ---------------------------------------------------------------- graph view

function colorFor(score) {
  if (score === null || score === undefined) return "#c3c8d4";
  if (score < 0.3) return "#e5484d";
  if (score < 0.6) return "#f5a524";
  return "#30a46c";
}

async function loadGraph(keepView = false) {
  const data = await api(q("/api/graph"));
  data.nodes.forEach((n) => (state.names[n.id] = n.name));
  const elements = [
    ...data.nodes.map((n) => ({ data: { id: n.id, label: n.name, score: n.score, color: colorFor(n.score) } })),
    ...data.edges.map((e) => ({ data: { id: `${e.source}->${e.target}`, source: e.source, target: e.target } })),
  ];
  if (state.cy && keepView) {
    data.nodes.forEach((n) => {
      const node = state.cy.getElementById(n.id);
      if (node.nonempty()) node.data({ score: n.score, color: colorFor(n.score) });
    });
    const missing = elements.filter((el) => state.cy.getElementById(el.data.id).empty());
    if (missing.length) { state.cy.add(missing); layout(); }
    return;
  }
  if (state.cy) state.cy.destroy();
  state.cy = cytoscape({
    container: $("cy"),
    elements,
    wheelSensitivity: 0.25,
    minZoom: 0.3,
    maxZoom: 1.4,
    style: [
      { selector: "node", style: {
        "background-color": "data(color)", label: "data(label)", "font-size": 10.5, color: "#1d2433", "text-background-color": "#ffffff", "text-background-opacity": 0.75, "text-background-padding": 1,
        "text-valign": "bottom", "text-margin-y": 4, width: 22, height: 22, "border-width": 2, "border-color": "#fff",
        "text-wrap": "wrap", "text-max-width": 80, "transition-property": "background-color, opacity, border-color",
        "transition-duration": "300ms" } },
      { selector: "edge", style: {
        width: 1.4, "line-color": "#cfd5e0", "target-arrow-color": "#cfd5e0", "target-arrow-shape": "triangle",
        "curve-style": "bezier", "arrow-scale": 0.8, "transition-property": "line-color, width, opacity", "transition-duration": "300ms" } },
      { selector: ".faded", style: { opacity: 0.18 } },
      { selector: "node.hl", style: { "border-color": "#4f46e5", "border-width": 4, width: 30, height: 30, "font-weight": 700 } },
      { selector: "node.root", style: { "border-color": "#e5484d", "border-width": 5, width: 38, height: 38 } },
      { selector: "edge.hl", style: { "line-color": "#4f46e5", "target-arrow-color": "#4f46e5", width: 3.5 } },
      { selector: "node:selected", style: { "border-color": "#1d2433", "border-width": 3 } },
    ],
  });
  layout(false);
  state.cy.on("tap", "node", (evt) => showDetail(evt.target.id()));
  state.cy.on("tap", (evt) => { if (evt.target === state.cy) $("detail").classList.add("hidden"); });
}

function layout(animate = true) {
  state.cy.layout({ name: "dagre", rankDir: "BT", nodeSep: 70, rankSep: 70, padding: 20, animate, animationDuration: 400 }).run();
}

function highlight(ids, rootId = null) {
  const cy = state.cy;
  cy.elements().removeClass("hl root faded");
  if (!ids || !ids.length) return;
  const set = new Set(ids);
  cy.elements().addClass("faded");
  ids.forEach((id) => cy.getElementById(id).removeClass("faded").addClass("hl"));
  cy.edges().forEach((e) => {
    if (set.has(e.source().id()) && set.has(e.target().id())) e.removeClass("faded").addClass("hl");
  });
  if (rootId) cy.getElementById(rootId).addClass("root");
  cy.animate({ fit: { eles: cy.elements(".hl"), padding: 90 }, duration: 500 });
}

function clearHighlight() {
  state.cy.elements().removeClass("hl root faded");
  state.cy.animate({ fit: { padding: 30 }, duration: 400 });
}

// ---------------------------------------------------------------- concept panel

async function showDetail(id) {
  const d = await api(q(`/api/concepts/${id}`));
  const pct = Math.round((d.score || 0) * 100);
  const chips = (list) => list.map((c) => `<span class="chip" data-id="${esc(c.id)}">${esc(c.name)}</span>`).join("") || '<span class="small">none</span>';
  const el = $("detail");
  el.innerHTML = `
    <button class="x" title="Close">×</button>
    <h3>${esc(d.name)}</h3>
    <div class="bar"><i style="width:${pct}%;background:${colorFor(d.score)}"></i></div>
    <div class="small">Mastery ${pct}% · difficulty ${esc(d.difficulty ?? "?")}/5 · ${d.questions} question(s)</div>
    <p>${esc(d.summary || "")}</p>
    <div class="small">Requires</div><div class="chips">${chips(d.requires)}</div>
    <div class="small" style="margin-top:6px">Needed for</div><div class="chips">${chips(d.required_by)}</div>
    ${d.notes && d.notes.length ? `<div class="small" style="margin-top:8px">From your notes${d.sources.length ? " (" + esc(d.sources.join(", ")) + ")" : ""}</div><p>${esc(d.notes[0].slice(0, 280))}${d.notes[0].length > 280 ? "…" : ""}</p>` : ""}
    <div class="actions">
      <button data-act="gap">Why am I stuck on this?</button>
      <button data-act="path">Learning path</button>
      <button data-act="quiz">Quiz me</button>
      <button data-act="impact">What it unlocks</button>
    </div>`;
  el.classList.remove("hidden");
  el.querySelector(".x").onclick = () => el.classList.add("hidden");
  el.querySelectorAll(".chip").forEach((c) => (c.onclick = () => { state.cy.getElementById(c.dataset.id).select(); showDetail(c.dataset.id); }));
  el.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => conceptAction(b.dataset.act, id)));
}

async function conceptAction(act, id) {
  const name = state.names[id] || id;
  if (act === "gap") {
    const r = await api(q(`/api/gap/${id}`));
    showCypher([{ tool: "find_root_gap", summary: name, cypher: r.cypher }]);
    if (!r.gaps.length) {
      highlight([id]);
      addMessage("assistant", `All of ${name}'s prerequisites are mastered, so the gap is in ${name} itself.`);
      return;
    }
    const g = r.gaps[0];
    highlight(g.path, g.id);
    addMessage("assistant", `Root gap for ${name}: **${g.name}** (mastery ${Math.round(g.score * 100)}%).\nChain: ${g.path.map((p) => state.names[p] || p).join(" → ")}` +
      (r.gaps.length > 1 ? `\nAlso weak: ${r.gaps.slice(1).map((x) => x.name).join(", ")}` : ""));
  } else if (act === "path") {
    const r = await api(q(`/api/path/${id}`));
    showCypher([{ tool: "learning_path", summary: name, cypher: r.cypher }]);
    highlight(r.steps.map((s) => s.id), r.steps[0]?.id);
    addMessage("assistant", r.steps.length ? `Study path to ${name}:\n${r.steps.map((s, i) => `${i + 1}. ${s.name} (${Math.round(s.score * 100)}%)`).join("\n")}` : `You've mastered ${name} and everything it needs.`);
  } else if (act === "impact") {
    const r = await api(q(`/api/impact/${id}`));
    showCypher([{ tool: "impact", summary: name, cypher: r.cypher }]);
    highlight([id, ...r.dependents.map((d) => d.id)], id);
    addMessage("assistant", `${r.dependents.length} concept(s) build on ${name}: ${r.dependents.slice(0, 10).map((d) => d.name).join(", ")}${r.dependents.length > 10 ? "…" : ""}`);
  } else if (act === "quiz") {
    try { showQuiz(await api(q(`/api/quiz/${id}`))); } catch (e) { toast(e.message); }
  }
}

// ---------------------------------------------------------------- cypher panel

function prettyCypher(c) {
  return esc(c)
    .replace(/\b(MATCH|OPTIONAL MATCH|WHERE|WITH|RETURN|ORDER BY|LIMIT|AND|OR|NOT|EXISTS|COUNT|ALL|IN|UNWIND|MERGE|CREATE|SET|DESC|ASC|DISTINCT|CASE|WHEN|THEN|ELSE|END|AS|coalesce|min|max|count|length|nodes)\b/g, '<span class="kw">$1</span>')
    .replace(/:([A-Z][A-Za-z]+)/g, ':<span class="lbl">$1</span>')
    .replace(/(\$[a-z_]+)/g, '<span class="prm">$1</span>');
}

function showCypher(steps) {
  state.lastSteps = steps.filter((s) => s.cypher);
  renderCypher();
}

function renderCypher() {
  const el = $("cypher");
  if (!$("show-cypher").checked || !state.lastSteps.length) { el.classList.add("hidden"); return; }
  el.innerHTML = state.lastSteps.map((s) => `<h4>${esc(s.tool)}${s.summary ? " · " + esc(s.summary) : ""}</h4><pre>${prettyCypher(s.cypher)}</pre>`).join("");
  el.classList.remove("hidden");
}

// ---------------------------------------------------------------- chat

function addMessage(role, text, extra = {}) {
  const div = document.createElement("div");
  div.className = `bubble ${role}${extra.cls ? " " + extra.cls : ""}`;
  div.innerHTML = md(text);
  if (extra.steps && extra.steps.length) {
    const s = document.createElement("div");
    s.className = "steps";
    s.innerHTML = extra.steps.map((st) => `<span class="step" title="Click to see the Cypher"><b>${esc(st.tool)}</b> ${esc(st.summary || "")}</span>`).join("");
    s.onclick = () => { $("show-cypher").checked = true; showCypher(extra.steps); };
    div.appendChild(s);
  }
  $("chat").appendChild(div);
  $("chat").scrollTop = $("chat").scrollHeight;
  if ((role === "user" || role === "assistant") && !extra.cls) state.history.push({ role, text });
  return div;
}

async function send(message) {
  if (!message.trim()) return;
  addMessage("user", message);
  $("msg").value = "";
  const wait = addMessage("assistant", "Looking at your graph…", { cls: "thinking" });
  try {
    const r = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, session: state.session, student: state.student, history: state.history.slice(0, -1) }),
    });
    wait.remove();
    addMessage("assistant", r.reply, { steps: r.steps });
    showCypher(r.steps);
    if (r.highlight && r.highlight.length) highlight(r.highlight, r.highlight[r.highlight.length - 1]);
    if (r.quiz) showQuiz(r.quiz);
  } catch (e) {
    wait.remove();
    addMessage("assistant", `Something went wrong: ${e.message}`, { cls: "thinking" });
  }
}

// ---------------------------------------------------------------- quiz

function showQuiz(question) {
  const el = $("quiz");
  el.innerHTML = `<button class="close" title="Close">×</button>
    <div class="label">Quiz · ${esc(question.concept_name)}</div>
    <div class="q">${md(question.text)}</div>
    ${question.options.map((o, i) => `<button class="opt" data-i="${i}">${md(o)}</button>`).join("")}
    <div class="why"></div>`;
  el.classList.remove("hidden");
  el.querySelector(".close").onclick = () => el.classList.add("hidden");
  el.querySelectorAll(".opt").forEach((b) => (b.onclick = () => answer(question, Number(b.dataset.i))));
}

async function answer(question, choice) {
  const el = $("quiz");
  el.querySelectorAll(".opt").forEach((b) => (b.disabled = true));
  const r = await api("/api/answer", { method: "POST", body: JSON.stringify({ question: question.id, choice, student: state.student, session: state.session }) });
  el.querySelectorAll(".opt").forEach((b, i) => {
    if (i === r.answer_index) b.classList.add("right");
    else if (i === choice) b.classList.add("wrong");
  });
  const before = Math.round(r.before * 100), after = Math.round(r.score * 100);
  el.querySelector(".why").innerHTML = `<b>${r.correct ? "Correct!" : "Not quite."}</b> ${md(r.explanation || "")}<br><span class="small">${esc(question.concept_name)} mastery ${before}% → ${after}%</span>`;
  await loadGraph(true);
  const msg = `${r.correct ? "✓" : "✗"} ${question.concept_name}: mastery ${before}% → ${after}%${r.mastered ? " (mastered)" : ""}`;
  if (!r.correct && r.root_gap && r.root_gap.gaps.length) {
    const g = r.root_gap.gaps[0];
    highlight(g.path, g.id);
    showCypher([{ tool: "find_root_gap", summary: question.concept_name, cypher: r.root_gap.cypher }]);
    addMessage("assistant", `${msg}\nThe graph traces this back to **${g.name}**: ${g.path.map((p) => state.names[p] || p).join(" → ")}. Work on that first.`, { steps: [{ tool: "find_root_gap", summary: "root gap: " + g.name, cypher: r.root_gap.cypher }] });
  } else {
    addMessage("assistant", msg, { cls: "memory" });
    state.history.push({ role: "user", text: `(I answered a quiz question on ${question.concept_name} ${r.correct ? "correctly" : "incorrectly"}; mastery is now ${after}%.)` });
  }
}

// ---------------------------------------------------------------- upload

async function upload(file) {
  const fd = new FormData();
  fd.append("file", file);
  toast(`Reading ${file.name} into your graph… this can take a minute.`, 60000);
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    await loadGraph(true);
    highlight(r.concepts);
    toast(`Added ${r.new_concepts.length} new concept(s), ${r.questions} question(s) from ${file.name}.`);
    addMessage("assistant", `I read **${file.name}**: ${r.concepts.length} concepts (${r.new_concepts.length} new), connected to what you already know. They're highlighted on the graph.`, { cls: "memory" });
  } catch (e) {
    toast(e.message, 6000);
  }
}

// ---------------------------------------------------------------- start

function daysAgo(ts) {
  const d = Math.round((Date.now() - ts) / 86400000);
  return d <= 0 ? "earlier today" : d === 1 ? "yesterday" : `${d} days ago`;
}

async function start() {
  const st = await api(q("/api/status"));
  $("stats").textContent = `${st.stats.concepts} concepts · ${st.stats.prerequisites} links · ${st.stats.questions} questions`;
  $("mode").textContent = st.claude ? "Claude tutor" : "Demo mode (no API key)";
  if (!st.claude) $("mode").classList.add("demo");
  $("student").textContent = st.student.name;
  await loadGraph();
  const s = await api("/api/session", { method: "POST", body: JSON.stringify({ student: state.student }) });
  state.session = s.session;
  const last = s.memory.sessions[0];
  if (last) {
    addMessage("assistant", `Welcome back, ${st.student.name}. Last session (${daysAgo(last.ts)}) we worked on ${last.discussed.join(", ") || "a few topics"}.` +
      (last.notes.length ? `\nMy note from then: "${last.notes[0]}"` : "") +
      `\nTell me what you're stuck on, or click a concept in the graph.`, { cls: "memory", steps: [{ tool: "recall_memory", summary: `${s.memory.sessions.length} past session(s)`, cypher: s.memory.cypher }] });
    if (last.discussed.length) {
      const ids = Object.entries(state.names).filter(([, n]) => last.discussed.includes(n)).map(([id]) => id);
      highlight(ids);
    }
  } else {
    addMessage("assistant", `Hi ${st.student.name}! Tell me what you're studying or stuck on, click any concept in the graph, or upload your notes.`, { cls: "memory" });
  }
}

$("ask").onsubmit = (e) => { e.preventDefault(); send($("msg").value); };
$("suggest").querySelectorAll("button").forEach((b) => (b.onclick = () => send(b.dataset.q)));
$("btn-reset").onclick = () => { clearHighlight(); $("detail").classList.add("hidden"); };
$("btn-ready").onclick = async () => {
  const r = await api(q("/api/frontier"));
  highlight(r.ready.map((x) => x.id));
  showCypher([{ tool: "ready_to_learn", summary: `${r.ready.length} ready`, cypher: r.cypher }]);
  addMessage("assistant", r.ready.length ? `Ready to learn now (all prerequisites mastered):\n${r.ready.map((x) => `• ${x.name} (unlocks ${x.unlocks})`).join("\n")}` : "Nothing is ready: either you've mastered everything or the graph is empty.");
};
$("show-cypher").onchange = renderCypher;
$("file").onchange = (e) => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ""; };
start().catch((e) => toast(`Couldn't start: ${e.message}`, 8000));
