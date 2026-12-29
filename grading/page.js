"use strict";
// All text goes in through textContent, so nothing in an answer or a quote can become HTML.
const $ = (id) => document.getElementById(id);
let MARKS, items, grades, finished, at = 0, asked = false, typing, queue = Promise.resolve();

const el = (tag, text, props = {}) => Object.assign(document.createElement(tag), { textContent: text }, props);
const gradeOf = (i) => (grades[items[i].id] ??= { grade: null, quotes_prove_it: null, note: "" });
const done = (i) => MARKS.every((m) => gradeOf(i)[m]);

function say(text, bad = false) {
  $("status").textContent = text;
  $("status").classList.toggle("bad", bad);
}

async function post(path, body) {
  const reply = await fetch(path, { method: "POST", body: JSON.stringify(body) }).catch(() => null);
  if (!reply) throw new Error("NOT SAVED: ./grade is not running. Start it again, then click the mark once more.");
  const data = await reply.json();
  if (!reply.ok) throw new Error(data.error);
  return data;
}

// One request at a time, so an older save can never land after a newer one.
function send(path, body) {
  const result = queue.then(() => post(path, body));
  queue = result.catch(() => {});
  return result;
}

function save(i = at) {
  clearTimeout(typing);
  typing = null;
  send("/api/save", { id: items[i].id, ...gradeOf(i) }).then(() => say("Saved."), (e) => say(e.message, true));
}

function marks() {
  const now = gradeOf(at);
  for (const m of MARKS) {
    for (const b of $(m).querySelectorAll("button")) {
      b.setAttribute("aria-pressed", b.dataset.value === now[m]);
      b.disabled = Boolean(finished);
    }
  }
  const count = items.filter((_, i) => done(i)).length;
  $("progress").textContent = finished ? `Finished, ${count} of ${items.length} graded` : `${count} of ${items.length} graded`;
  [...$("jump").children].forEach((b, i) => {
    b.classList.toggle("done", done(i));
    b.setAttribute("aria-label", `Answer ${i + 1}, ${done(i) ? "graded" : "not graded"}`);
    i === at ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current");
  });
  $("finish").textContent = asked ? "Yes, finish and lock" : "Finish";
  $("finish").hidden = Boolean(finished);
}

function quote(q) {
  const box = el("article", "");
  const top = el("header", "");
  const lines = q.first === q.last ? `line ${q.first}` : `lines ${q.first} to ${q.last}`;
  top.append(el("strong", `Kubernetes ${q.version}`), el("span", `${q.file}, ${lines}`));
  if (q.url.startsWith("https://github.com/")) {
    top.append(el("a", "Open on GitHub", { href: q.url, target: "_blank", rel: "noopener noreferrer" }));
  }
  const text = el("pre", "");
  text.append(q.before, el("mark", q.text), q.after);
  box.append(top, text);
  return box;
}

function show(i) {
  if (typing) save();
  at = Math.max(0, Math.min(items.length - 1, i));
  asked = false;
  const item = items[at];
  $("question").textContent = item.question;
  $("points").replaceChildren(...(item.points ?? []).map((p) => el("li", p)));
  $("answer").textContent = item.answer;
  $("quotes-title").textContent = `Quotes (${item.quotes.length})`;
  $("quotes").replaceChildren(...item.quotes.map(quote));
  $("note").value = gradeOf(at).note;
  $("note").disabled = Boolean(finished);
  $("back").disabled = at === 0;
  $("next").disabled = at === items.length - 1;
  document.title = `Answer ${at + 1} of ${items.length}`;
  marks();
  scrollTo(0, 0);
}

function choose(mark, value) {
  if (finished || !MARKS.includes(mark)) return;
  gradeOf(at)[mark] = value;
  save();
  marks();
}

async function finish() {
  const missing = items.findIndex((_, i) => !done(i));
  if (missing >= 0) {
    show(missing);
    return say(`Answer ${missing + 1} still needs ${MARKS.length === 1 ? "a mark" : "both marks"}.`, true);
  }
  if (!asked) {
    asked = true;
    marks();
    return say("After this you cannot change any grade.");
  }
  if (typing) save();
  try {
    finished = (await send("/api/finish", {})).finished_at;
    show(at);
    say("Finished. The grades are locked.");
  } catch (e) {
    say(e.message, true);
  }
}

for (const m of ["grade", "quotes_prove_it"]) for (const b of $(m).querySelectorAll("button")) b.onclick = () => choose(m, b.dataset.value);
$("back").onclick = () => show(at - 1);
$("next").onclick = () => show(at + 1);
$("finish").onclick = finish;
$("note").oninput = () => {
  gradeOf(at).note = $("note").value;
  clearTimeout(typing);
  typing = setTimeout(save, 400);
};
addEventListener("pagehide", () => {
  if (typing) fetch("/api/save", { method: "POST", keepalive: true, body: JSON.stringify({ id: items[at].id, ...gradeOf(at) }) });
});

const KEYS = {
  1: () => choose("grade", "correct"), 2: () => choose("grade", "partly"), 3: () => choose("grade", "wrong"),
  y: () => choose("quotes_prove_it", "yes"), n: () => choose("quotes_prove_it", "no"),
  arrowleft: () => show(at - 1), arrowright: () => show(at + 1),
};
addEventListener("keydown", (e) => {
  if (!items || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
  if (e.target === $("note")) return e.key === "Escape" && $("note").blur();
  const act = KEYS[e.key.toLowerCase()];
  if (act) {
    e.preventDefault();
    act();
  }
});

fetch("/api/sheet").then((r) => r.json()).then((data) => {
  ({ items, grades, marks: MARKS, finished_at: finished } = data);
  if (data.rule) {
    $("rule-lines").append(...data.rule.split("\n").map((line) => el("li", line)));
    $("proof").textContent = "Are the core claims proven?";
    $("rule").hidden = false;
    $("grade").hidden = $("must-have").hidden = $("meanings").hidden = true;
  }
  $("note").maxLength = data.max_note;
  $("jump").append(...items.map((_, i) => el("button", i + 1, { onclick: () => show(i) })));
  $("main").hidden = $("bar").hidden = false;
  const next = items.findIndex((_, i) => !done(i));
  show(next < 0 ? 0 : next);
  say(finished ? "This sheet is finished. The grades are locked." : `Keys: ${data.rule ? "Y N for the mark" : "1 2 3 for the grade, Y N for the quotes"}, ← → to move.`);
}, () => { $("progress").textContent = "The sheet could not be loaded. Is ./grade still running?"; });
