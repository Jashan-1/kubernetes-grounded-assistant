"use strict";
// Everything from a question, an answer or a file reaches the page as a text node. No HTML is ever built from text.

const $ = (id) => document.getElementById(id);
const PEEK = 3; // lines shown around a quote on a card
const EXAMPLES = {
  kubernetes: ["What is the difference between a Deployment and a StatefulSet?", "How do init containers differ from sidecar containers?",
    "How do I restrict traffic between two namespaces?", "What does a headless Service return in DNS?"],
  system: ["Did Part 2 hit the p95 and cost targets? If not, why?", "Why was gpt-oss-120b on Groq not chosen?", "Why Luna and not gpt-5.4-mini?",
    "What was thrown away, and why?", "How are quotes checked?", "Why do the 1.38 docs come from the main branch?", "How much was spent so far, and on what?"],
};
const START = {
  kubernetes: "Ask about Kubernetes 1.35 to 1.38, and see the exact lines each answer comes from.",
  system: "Ask how this project works. Answers come only from its committed files.",
};
const DECLINED = {
  not_supported: { kubernetes: "The docs do not cover this, so there is nothing to quote.", system: "The project's files do not cover this, so there is nothing to quote." },
  nothing_found: { kubernetes: "The search found nothing, so no model was called.", system: "The search found nothing, so no model was called." },
  version_not_covered: { kubernetes: "That version is outside the indexed docs, so no model was called." },
  rejected_output: { kubernetes: "The model replied twice without evidence that could be checked, so its answer was not used.",
    system: "The model replied twice with claims its evidence did not back, so its answer was not used." },
};

let info = null; // what the server can do
let current = null; // the question on screen, or null for the start page
let busy = false;
let opener = null; // the card button that opened the panel
let sideBefore = null;
const nodes = new Map(); // run -> its element on screen
const scrolls = new Map(); // question -> how far it was scrolled
const beside = matchMedia("(min-width: 900px)"); // room for the sources to the right of the answer
const list = $("sources"); // kept here because it moves in and out of the thread

// ---------- small helpers ----------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

const button = (label, onclick, cls = "link") => el("button", { type: "button", class: cls, onclick }, label);
const say = (text) => { $("live").textContent = text; };
const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;
const dollars = (cost) => (cost ? `$${cost.toFixed(6)}` : "$0");
const place = (s) => (s.first === s.last ? `L${s.first}` : `L${s.first}-L${s.last}`);
const phone = () => matchMedia("(max-width: 760px)").matches;

const iconButton = (label, name, onclick, props) => el("button", { type: "button", class: "icon", "aria-label": label, title: label, onclick, ...props }, icon(name));

function copyButton(label, text, small) { // small: an icon instead of the words
  const copy = async () => {
    let done = "Copied";
    try { await navigator.clipboard.writeText(text); } catch { done = "The browser blocked copying"; }
    node.replaceChildren(small && done === "Copied" ? icon("check") : done);
    say(done);
    setTimeout(() => { node.replaceChildren(small ? icon("copy") : label); }, 1600);
  };
  const node = small ? iconButton(label, "copy", copy) : button(label, copy);
  return node;
}

async function api(path, body) {
  let response;
  try {
    response = await fetch(path, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    return { error: { title: "The test console is not running.", next: "Start ./ui in the terminal again, then send the question again." } };
  }
  try { return await response.json(); } catch { return { error: { title: "The server sent a reply that could not be read.", next: "Look at the terminal where ./ui is running." } }; }
}

// ---------- history, kept only in this browser ----------

const store = {
  get(key) { try { return JSON.parse(localStorage.getItem(`kdocs.${key}`)); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(`kdocs.${key}`, JSON.stringify(value)); return true; } catch { return false; } },
};
let past = store.get("history");
if (!Array.isArray(past)) past = [];
for (const entry of past) for (const run of entry.runs) {
  if (run.state === "waiting") Object.assign(run, { state: "error", error: { title: "The page was closed before the answer arrived.", next: "Send the question again to get an answer." } });
}

function save() {
  past.length = Math.min(past.length, 200);
  let kept = past.length;
  while (!store.set("history", past.slice(0, kept)) && kept > 0) kept = Math.floor(kept / 2); // full: forget the oldest
  $("storage-note").hidden = past.length === 0 || kept > 0;
}

// ---------- where you are: #question, or #question/run/source with a source open ----------

function visit(path, how = "pushState") {
  if (location.hash.slice(1) === path) return;
  history[how](how === "pushState" ? { panel: path.includes("/") } : history.state, "", path ? `#${path}` : location.pathname);
}

function go(entry) { show(entry); visit(entry?.id ?? ""); }

function restore() { // after a reload, Back or Forward
  const path = location.hash.slice(1), id = path.split("/")[0];
  const entry = past.find((e) => e.id === id) ?? null;
  if (id && !entry) history.replaceState(null, "", location.pathname); // it was cleared
  if (entry !== current) show(entry);
  const open = [...list.querySelectorAll("[data-at]")].find((b) => b.dataset.at === path);
  if (open) open.click(); else closePanel();
}

function leavePanel() {
  if (history.state?.panel) return history.back(); // restore() then closes it
  visit(current?.id ?? "", "replaceState");
  closePanel();
}

function keepSettings() {
  store.set("settings", { mode: mode(), version: $("version").value, config: $("config").value, compare: $("compare").checked });
}

function drawHistory() {
  const wanted = $("search").value.trim().toLowerCase();
  const groups = [["kubernetes", "Kubernetes docs"], ["system", "This system"]].map(([mode, title]) => {
    const found = past.filter((e) => e.mode === mode && e.question.toLowerCase().includes(wanted));
    return found.length > 0 && [el("h2", {}, title), ...found.map((e) => el("button", {
      type: "button", title: e.question, "aria-current": e === current && "page",
      onclick: () => { go(e); if (phone()) side(false); },
    }, e.question))];
  }).filter(Boolean);
  $("history").replaceChildren(...(groups.length ? groups.flat() : [el("p", {}, wanted ? "No past question matches." : "Your questions will be listed here.")]));
  $("clear").hidden = past.length === 0;
}

// ---------- answer text: paragraphs, lists, bold, inline code and code blocks only ----------

function inline(text) {
  // bold may hold `code`. A path pattern such as **/*.yaml or a sum such as 2**3 is not bold
  const marked = /((?<![\w*])\*\*(?![\s/*])(?:`[^`\n]+`|[^`*\n])+(?<!\s)\*\*(?![\w*])|`[^`\n]+`)/;
  return text.split(marked).map((part, n) => (n % 2 === 0 ? part // every second part is a marked one
    : part[0] === "`" ? el("code", {}, part.slice(1, -1)) : el("strong", {}, inline(part.slice(2, -2))))).filter(Boolean);
}

function answerNodes(text) {
  const out = [];
  const lines = text.split("\n");
  let paragraph = [], list = null;
  const flush = () => { if (paragraph.length) out.push(el("p", {}, inline(paragraph.join("\n")))); paragraph = []; };
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n];
    const fence = line.match(/^(\s*)(`{3,}|~{3,})/);
    const item = line.match(/^\s*(?:[-*]|(\d+)[.)])\s+(.*)$/);
    if (fence) {
      flush(); list = null;
      const code = [];
      while (++n < lines.length && !lines[n].trim().startsWith(fence[2])) code.push(lines[n].startsWith(fence[1]) ? lines[n].slice(fence[1].length) : lines[n]);
      out.push(el("pre", { tabindex: "0" }, el("code", {}, code.join("\n"))));
    } else if (item) {
      flush();
      const tag = item[1] ? "ol" : "ul";
      if (!list || list.localName !== tag) { list = el(tag, { start: item[1] }); out.push(list); }
      list.append(el("li", {}, inline(item[2])));
    } else if (!line.trim()) {
      flush();
    } else if (list && /^\s+\S/.test(line)) {
      list.lastChild.append("\n", ...inline(line.trim()));
    } else {
      list = null;
      paragraph.push(line);
    }
  }
  flush();
  return out;
}

// ---------- sources ----------

function strip(source, around) {
  const from = Math.max(source.top, source.first - around), to = Math.min(source.top + source.lines.length - 1, source.last + around);
  const box = el("div", { class: "lines", tabindex: "0", role: "group", "aria-label": `Lines ${from} to ${to} of ${source.file}` });
  box.style.setProperty("--digits", String(to).length);
  for (let n = from; n <= to; n++) {
    const text = source.lines[n - source.top];
    const quoted = n >= source.first && n <= source.last;
    const a = n === source.first ? source.lead.length : 0;
    const b = n === source.last ? text.length - source.tail.length : text.length;
    box.append(el("div", { class: quoted ? "ln q" : "ln" }, el("i", {}, String(n)),
      el("code", {}, quoted ? [text.slice(0, a), el("mark", {}, text.slice(a, b)), text.slice(b)] : text)));
  }
  return box;
}

function where(source) {
  const cut = source.file.lastIndexOf("/") + 1;
  return el("div", { class: "where" }, source.file.slice(0, cut), el("b", {}, source.file.slice(cut)), source.heading && el("span", {}, source.heading));
}

function sourceTools(source) {
  return el("div", { class: "tools" },
    source.url ? el("a", { href: source.url, target: "_blank", rel: "noopener noreferrer" }, "Open on GitHub")
      : el("span", { class: "offline" }, "This commit is not on GitHub yet"),
    copyButton("Copy quote", source.text));
}

function card(source, n, at) {
  const open = el("button", { type: "button", "data-at": at, "aria-expanded": "false", "aria-controls": "panel",
    "aria-label": `Source ${n}, ${place(source)} of ${source.file}. Show more of the file` }, place(source));
  const node = el("li", { class: "card" },
    el("div", { class: "place" }, el("span", { class: "n" }, String(n)),
      el("div", { class: "spot" }, open, el("span", { class: "badge" }, source.badge)), where(source)),
    strip(source, PEEK), sourceTools(source));
  const read = () => { if (at) visit(at, $("panel").hidden ? "pushState" : "replaceState"); openPanel(source, open); };
  open.addEventListener("click", read);
  node.addEventListener("click", (e) => {
    if (!e.target.closest("a, button") && getSelection().isCollapsed) read();
  });
  return node;
}

// A cited diagram or picture, above its raw lines. If it cannot be shown, a note says so and the raw lines are still there.
function drawn(d, settled) {
  const lines = d.first === d.last ? `line ${d.first}` : `lines ${d.first} to ${d.last}`;
  const box = el("figure", { class: "drawn" });
  const fail = (what) => { box.replaceChildren(el("p", {}, `${what} The raw lines are below.`)); box.classList.add("failed"); settled(); };
  if (d.picture) {
    box.append(el("img", { src: d.picture, alt: d.alt || `Picture from ${lines}`, onload: settled, onerror: () => fail("The picture could not be loaded.") }));
    return box;
  }
  const note = el("p", {}, "Drawing the diagram");
  const frame = el("iframe", { src: "/diagram.html", sandbox: "allow-scripts", tabindex: "-1", title: `Diagram drawn from ${lines}` });
  const stop = () => { clearTimeout(late); removeEventListener("message", hear); };
  const hear = (e) => {
    if (e.source !== frame.contentWindow) return;
    if (e.data.ready) frame.contentWindow.postMessage(d.code, "*"); // the frame has no origin of its own to name
    else if (e.data.height > 0) { clearTimeout(late); note.remove(); frame.style.height = `${e.data.height}px`; settled(); }
    else { stop(); fail("The diagram could not be drawn."); }
  };
  const late = setTimeout(() => { stop(); fail("The diagram could not be drawn."); }, 10000);
  addEventListener("message", hear);
  box.append(note, frame);
  box.stop = stop;
  return box;
}

function markOpen(on) {
  if (!opener) return;
  opener.setAttribute("aria-expanded", String(on));
  opener.closest(".card").toggleAttribute("data-open", on);
}

function openPanel(source, from) {
  const panel = $("panel");
  markOpen(false);
  opener = from;
  markOpen(true);
  if (panel.hidden && !phone() && !beside.matches && document.body.dataset.side !== "closed") { sideBefore = true; side(false); }
  panel.querySelectorAll(".drawn").forEach((box) => box.stop?.());
  const lines = strip(source, Infinity);
  const toQuote = () => { lines.scrollTop = Math.max(0, lines.querySelector(".q").offsetTop - lines.clientHeight / 4); };
  const drawings = (source.drawings ?? []).map((d) => drawn(d, toQuote)); // answers saved before this existed have none
  const wide = el("button", { type: "button", class: "icon widen", "aria-label": "Wider panel", "aria-pressed": String(panel.hasAttribute("data-wide")),
    onclick: () => { const on = panel.toggleAttribute("data-wide"); wide.setAttribute("aria-pressed", String(on)); store.set("wide", on); } }, icon("wide"));
  const back = el("button", { type: "button", class: "back", onclick: leavePanel }, icon("back"), "Back to the sources");
  panel.replaceChildren(el("header", {},
    el("div", { class: "bar" }, back, wide),
    el("div", { class: "spot" }, el("strong", {}, place(source)), el("span", { class: "badge" }, source.badge)),
    where(source), sourceTools(source)), drawings.length ? el("div", { class: "drawings" }, drawings) : "", lines);
  panel.hidden = false;
  cover();
  back.focus();
  toQuote();
}

function closePanel() {
  if ($("panel").hidden) return;
  $("panel").hidden = true;
  markOpen(false);
  if (sideBefore && !phone()) side(true);
  sideBefore = null;
  cover();
  if (opener && opener.isConnected) opener.focus();
  opener = null;
}

// ---------- one answer ----------

const label = (name) => info?.configs.find((c) => c.name === name)?.label ?? name;

function meta(run) {
  const r = run.result;
  return el("p", { class: "meta" },
    el("span", {}, r.reused ? "Reused from an earlier answer" : r.model ?? "No model called"),
    r.config && el("span", {}, `Config: ${label(r.config)}`),
    el("span", {}, `This request: ${seconds(r.ms)}, ${dollars(r.cost)}${r.loaded_model ? ", with the search model loading" : ""}`));
}

function tools(entry, run) {
  const copy = copyButton("Copy answer", run.result.answer, true);
  if (!run.result.raw) return el("div", { class: "tools" }, copy);
  const raw = el("pre", { class: "raw", tabindex: "0", hidden: true }, run.result.raw);
  const toggle = button("Raw JSON", () => { raw.hidden = !raw.hidden; toggle.setAttribute("aria-expanded", String(!raw.hidden)); });
  toggle.setAttribute("aria-expanded", "false");
  return [el("div", { class: "tools" }, copy, toggle, copyButton("Copy command", run.result.command)), raw];
}

function sources(entry, run) {
  const about = entry.mode === "kubernetes" ? "They support the answer as a whole, not one sentence each."
    : `They support the answer as a whole, not one sentence each. Read from commit ${run.result.git_commit}.`;
  return el("section", { class: "sources" }, entry.runs.length > 1 && el("h2", {}, label(run.config)), el("h3", {}, "Sources for this answer"), el("p", {}, about),
    el("ol", {}, run.result.sources.map((s, n) => card(s, n + 1, `${entry.id}/${entry.runs.indexOf(run)}/${n + 1}`))));
}

function check(entry, run) {
  const kept = (run.check ??= { verdict: null, proven: null, note: "", saved: false });
  const status = el("output", {}, kept.saved ? "Saved" : "");
  const id = `${entry.id}-${run.config}`;
  const edit = (key, value) => { kept[key] = value; kept.saved = false; status.textContent = ""; };
  const choice = (key, options) => options.map(([value, text]) => {
    const input = el("input", { type: "radio", name: `${key}-${id}`, onchange: () => edit(key, value) });
    input.checked = kept[key] === value;
    return el("label", {}, input, text);
  });
  const note = el("input", { type: "text", maxlength: info?.max_note ?? 1000, placeholder: "Short note", "aria-label": "Short note", oninput: () => edit("note", note.value) });
  note.value = kept.note;
  const form = el("form", {},
    el("fieldset", {}, el("legend", { class: "unseen" }, "Is the answer correct?"), choice("verdict", [["correct", "Correct"], ["partly", "Partly"], ["wrong", "Wrong"]])),
    run.result.sources.length > 0 && el("fieldset", {}, el("legend", {}, "Do the quotes prove it?"), choice("proven", [["yes", "Yes"], ["no", "No"]])),
    note, el("button", { class: "solid" }, "Save check"), status);
  form.addEventListener("change", save); // an unfinished check is still here after a reload
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!kept.verdict) { status.textContent = "Choose Correct, Partly or Wrong first"; return; }
    const r = run.result;
    const reply = await api("/api/check", { answer_id: id, question: r.sent, config: r.config, model: r.model, answer: r.answer,
      quotes: JSON.parse(r.raw).quotes, ms: r.ms, cost: r.cost, git_commit: r.git_commit, asked_at: entry.at,
      verdict: kept.verdict, quotes_prove_it: kept.proven, note: kept.note });
    status.textContent = reply.error ? `Not saved. ${reply.error.title}` : "Saved";
    if (reply.error) return;
    kept.saved = true;
    countChecks(reply.checks);
    save();
  });
  return el("section", { class: "check" }, el("h3", {}, "Your check"), form);
}

function addSources(entry, run) {
  if (!run.result?.sources.length) return;
  list.append(sources(entry, run));
  list.hidden = false;
}

function placeSources() { // beside the answer, or below it when the window is narrow
  if (beside.matches) $("panel").before(list);
  else $("thread").firstChild.append(list);
  cover();
}

function asked(entry) {
  const box = el("div", { class: "asked" });
  const read = () => box.replaceChildren(el("p", { class: "bubble" }, entry.question), el("div", { class: "tools" },
    copyButton("Copy question", entry.question, true), iconButton("Edit question", "edit", edit, { class: "icon again", disabled: busy })));
  const cancel = () => { read(); box.querySelector(".again").focus(); };
  const edit = () => {
    const text = el("textarea", { rows: "2", maxlength: info?.max_question, "aria-label": "Edit your question" });
    const form = el("form", {}, text, el("div", { class: "tools" }, el("span", { class: "quiet" }, "Sent as a new question with the same settings"),
      button("Cancel", cancel), el("button", { class: "solid" }, "Send")));
    text.value = entry.question;
    text.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
      if (e.key === "Escape") { e.stopPropagation(); cancel(); }
    });
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!busy && info && text.value.trim()) send(text.value, entry.mode, entry.version, entry.runs.map((r) => r.config), entry.after);
    });
    box.replaceChildren(form);
    text.focus();
  };
  read();
  return box;
}

function runNode(entry, run) {
  const title = entry.runs.length > 1 && el("h2", {}, label(run.config));
  if (run.state === "waiting") {
    const clock = el("b", { "data-since": run.since }, seconds(Date.now() - run.since));
    return el("section", { class: "run wait" }, title, el("p", {}, "Working on it, ", clock),
      entry.mode === "kubernetes" && !info?.warm && el("p", { class: "quiet" }, "The first question also loads the search model, which takes several seconds."));
  }
  if (run.state === "queued") return el("section", { class: "run wait" }, title, el("p", { class: "quiet" }, "Starts when the first answer is done, so they do not slow each other down."));
  if (run.state === "error") {
    return el("section", { class: "run trouble" }, title, el("h2", {}, run.error.title), el("p", {}, run.error.next),
      run.ms ? el("p", {}, `This request: ${seconds(run.ms)}, ${dollars(run.cost)}`) : null,
      el("button", { type: "button", class: "solid again", disabled: busy, onclick: () => work(entry) }, "Send again"));
  }
  const r = run.result;
  const why = DECLINED[r.outcome]?.[entry.mode];
  return el("section", { class: "run" }, title, el("div", { class: "answer" }, answerNodes(r.answer)), why && el("p", { class: "why" }, why),
    meta(run), tools(entry, run), r.raw && check(entry, run));
}

function pick(entry) {
  return el("section", { class: "run pick" }, el("h2", {}, `You chose ${entry.version}, but the question names something else. Which do you want?`),
    entry.choose.map((c) => el("button", { type: "button", onclick: () => { Object.assign(entry, { text: c.question, version: "auto", choose: null }); work(entry); } },
      c.label, c.question !== entry.question && el("span", {}, c.question))),
    el("button", { type: "button", onclick: () => { $("question").value = entry.question; forget(entry); grow(); $("question").focus(); } }, "Edit the question"));
}

// ---------- the page ----------

const mode = () => document.querySelector("#mode input:checked").value;

// ---------- the conversation: each question knows the one it was asked after ----------

const before = (entry) => past.find((e) => e.id === entry.after);

function previous(entry) { // what the last real question was sent as. Small talk in between does not count
  let e = before(entry);
  while (e && ["chat", "blocked", "off_topic"].includes(e.runs[0].result?.outcome)) e = before(e);
  return e && (e.runs.find((r) => r.result)?.result.sent ?? e.text);
}

function earlier(entry) {
  const turns = [];
  for (let e = before(entry); e; e = before(e)) turns.unshift(e);
  return turns.map((e) => {
    const run = e.runs.findLast((r) => r.result);
    return el("section", { class: "earlier" }, el("p", { class: "bubble" }, e.question),
      el("div", { class: "tools" }, copyButton("Copy question", e.question, true)),
      run && el("div", { class: "answer" }, answerNodes(run.result.answer)), run && meta(run), run && tools(e, run),
      run?.result.sources.length > 0 && button("Open with its sources", () => go(e)));
  });
}

function show(entry) {
  if (!$("panel").hidden) { opener = null; closePanel(); }
  if (current) scrolls.set(current, $("thread").scrollTop);
  current = entry;
  nodes.clear();
  list.replaceChildren();
  list.hidden = true;
  document.title = entry ? `${entry.question.slice(0, 60)} | kdocs` : "kdocs test console";
  if (entry) {
    if (mode() !== entry.mode) { document.querySelector(`#mode input[value="${entry.mode}"]`).checked = true; drawMode(); }
    const sent = entry.runs.find((r) => r.result)?.result.sent ?? entry.text;
    for (const run of entry.runs) nodes.set(run, runNode(entry, run));
    $("thread").replaceChildren(el("div", { class: entry.runs.length > 1 ? "column two" : "column" },
      earlier(entry), asked(entry), sent !== entry.question && el("p", { class: "sent" }, `Sent as: ${sent}`),
      el("div", { class: "runs" }, entry.choose ? pick(entry) : [...nodes.values()])));
    if (!entry.choose) for (const run of entry.runs) addSources(entry, run);
  } else {
    $("thread").replaceChildren(el("div", { class: "column start" }, el("div", {}, el("h2", {}, START[mode()]),
      el("ul", {}, EXAMPLES[mode()].map((q) => el("li", {}, el("button", { type: "button", disabled: busy, onclick: () => ask(q) }, q)))))));
  }
  placeSources();
  const thread = $("thread"), at = entry?.after && thread.querySelector(".asked").getBoundingClientRect().top - thread.getBoundingClientRect().top + thread.scrollTop - 16;
  thread.scrollTop = scrolls.get(entry) ?? at ?? 0;
  drawHistory();
}

function redraw(entry, run) {
  if (entry !== current) return;
  const node = runNode(entry, run);
  nodes.get(run)?.replaceWith(node);
  nodes.set(run, node);
  addSources(entry, run);
}

function ask(question) {
  const isK8s = mode() === "kubernetes";
  const compare = isK8s && info.compare && $("compare").checked;
  send(question, mode(), isK8s ? $("version").value : "auto", compare ? ["part1", "final"] : [isK8s ? $("config").value : null],
    current?.mode === mode() ? current.id : undefined);
}

function send(question, where, version, names, after) {
  const entry = { id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, at: new Date().toISOString(), mode: where,
    question, text: question, version, after, choose: null, runs: names.map((config) => ({ config, state: "queued" })) };
  past.unshift(entry);
  work(entry);
}

async function work(entry) {
  if (busy) return;
  busy = true;
  ready();
  for (const run of entry.runs) if (run.state === "error") run.state = "queued";
  if (entry.runs[0].state === "queued") entry.runs[0].state = "waiting";
  entry.runs[0].since = Date.now();
  go(entry);
  say("Working on the answer.");
  for (const run of entry.runs) {
    if (run.state === "done") continue;
    Object.assign(run, { state: "waiting", since: Date.now() });
    redraw(entry, run);
    save();
    const reply = await api("/api/ask", { mode: entry.mode, question: entry.text, version: entry.version, config: run.config,
      previous: entry.text === entry.question ? previous(entry) : undefined }); // a chosen wording already holds the earlier questions
    if (reply.choose) {
      entry.choose = reply.choose;
      for (const r of entry.runs) r.state = "queued";
      if (entry === current) show(entry);
      say("The question names another version. Choose what to send.");
      break;
    }
    if (reply.error) Object.assign(run, { state: "error", error: reply.error, ms: reply.ms, cost: reply.cost });
    else { Object.assign(run, { state: "done", result: reply }); if (entry.mode === "kubernetes" && reply.loaded_model) info.warm = true; }
    if (entry === current && reply.sent && reply.sent !== entry.question && !document.querySelector(".sent")) document.querySelector(".asked").after(el("p", { class: "sent" }, `Sent as: ${reply.sent}`));
    redraw(entry, run);
    say(reply.error ? reply.error.title : "The answer is ready.");
  }
  busy = false;
  ready();
  save();
  document.querySelectorAll(".again, .start li button").forEach((b) => { b.disabled = false; });
}

function forget(entry) {
  past.splice(past.indexOf(entry), 1);
  save();
  go(null);
}

function countChecks(n) {
  $("export").hidden = n === 0;
  $("export").textContent = `Export your checks (${n})`;
}

function drawMode() {
  const k8s = mode() === "kubernetes";
  $("version").hidden = $("config").hidden = !k8s;
  $("compare-box").hidden = !k8s || !info?.compare;
  $("question").placeholder = k8s ? "Ask about Kubernetes" : "Ask about this project";
}

function ready() { $("send").disabled = busy || !info || !$("question").value.trim(); }
function grow() { const q = $("question"); q.style.height = "auto"; q.style.height = `${q.scrollHeight}px`; store.set("draft", q.value); ready(); }

function cover() { // on a phone the sidebar and the panel lie on top, so what is below cannot be reached
  const panel = !$("panel").hidden, open = document.body.dataset.side !== "closed";
  $("shade").hidden = !(phone() && open);
  $("main").inert = phone() && (open || panel);
  $("sidebar").inert = phone() && panel;
  list.inert = beside.matches && panel; // the open file covers the list
}

function side(open) {
  document.body.dataset.side = open ? "open" : "closed";
  cover();
}

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const question = $("question").value;
  if ($("send").disabled) return;
  $("question").value = "";
  grow();
  ask(question);
});
$("question").addEventListener("input", grow);
$("question").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
});
$("mode").addEventListener("change", () => { drawMode(); if (!current) show(null); });
$("compare").addEventListener("change", () => { $("config").disabled = $("compare").checked; });
$("composer").addEventListener("change", keepSettings);
$("search").addEventListener("input", drawHistory);
$("new").addEventListener("click", () => { go(null); if (phone()) side(false); $("question").focus(); });
$("side-close").addEventListener("click", () => { side(false); if (!phone()) store.set("side", false); $("side-open").focus(); });
$("side-open").addEventListener("click", () => { sideBefore = null; side(true); if (!phone()) store.set("side", true); $("side-close").focus(); });
$("shade").addEventListener("click", () => side(false));
const unsure = () => { $("clear").removeAttribute("data-sure"); $("clear").textContent = "Clear history"; };
$("clear").addEventListener("click", () => {
  const b = $("clear");
  if (!b.hasAttribute("data-sure")) { b.setAttribute("data-sure", ""); b.textContent = `Click again to clear all ${past.length}`; return; }
  unsure();
  past = busy && current ? [current] : []; // a question that is still running stays
  save();
  if (!busy) go(null); else drawHistory();
});
$("clear").addEventListener("blur", unsure);
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("panel").hidden) leavePanel();
  else if (phone() && document.body.dataset.side !== "closed") { side(false); $("side-open").focus(); }
});
beside.addEventListener("change", placeSources);
matchMedia("(max-width: 760px)").addEventListener("change", (e) => side(!e.matches && store.get("side") !== false));
addEventListener("popstate", restore);

function theme(name) {
  if (name) document.documentElement.dataset.theme = name;
  const dark = name ? name === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  $("theme").setAttribute("aria-checked", String(dark));
}
$("theme").addEventListener("click", () => {
  const next = $("theme").getAttribute("aria-checked") === "true" ? "light" : "dark";
  theme(next);
  store.set("theme", next);
});

setInterval(() => document.querySelectorAll("[data-since]").forEach((n) => { n.textContent = seconds(Date.now() - n.dataset.since); }), 100);

async function start() {
  theme(store.get("theme"));
  side(!phone() && store.get("side") !== false);
  $("panel").toggleAttribute("data-wide", store.get("wide") === true);
  const kept = store.get("settings") ?? {};
  if (kept.mode === "system") document.querySelector('#mode input[value="system"]').checked = true;
  drawMode();
  show(null);
  const state = await api("/api/state");
  if (state.error) {
    $("thread").replaceChildren(el("div", { class: "column" }, el("section", { class: "run trouble" }, el("h2", {}, state.error.title), el("p", {}, state.error.next))));
    return;
  }
  info = state;
  $("question").maxLength = info.max_question;
  $("version").replaceChildren(el("option", { value: "auto" }, "Auto version"), ...info.versions.map((v) => el("option", { value: v }, v)));
  $("config").replaceChildren(...info.configs.map((c) => el("option", { value: c.name, title: `configs/${c.name}.toml: ${c.model}, ${c.chunks} chunks` }, c.label)));
  if (info.default_config) $("config").value = info.default_config;
  if (info.configs.some((c) => c.name === kept.config)) $("config").value = kept.config;
  if (info.versions.includes(kept.version)) $("version").value = kept.version;
  $("compare").checked = $("config").disabled = info.compare && kept.compare === true;
  $("question").value = store.get("draft") ?? "";
  countChecks(info.checks);
  drawMode();
  grow();
  if (!phone()) $("question").focus();
  if (location.hash) restore();
}
start();
