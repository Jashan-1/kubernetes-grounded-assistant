"""The test console: a local page for trying the assistant by hand. Start it with ./ui.

It calls the same function as ./ask. Questions asked here are not experiments: they are never written to the
experiment log, and their cost goes to the spend ledger under the purpose "ui".
"""

import argparse
import csv
import io
import json
import re
import shlex
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote as urlquote

from kdocs import chat, dense, models, system
from kdocs.answer import KEY, PROMPTS, ProviderError, answer, load_config, quote_spans, raw_file, show
from kdocs.evaluate import commit
from kdocs.ingest import DB, MANIFEST, MERMAID, ROOT, VERSIONS
from kdocs.retrieve import connect, load
from kdocs.versions import LATEST, MENTION, resolve

PORT = 8377
PAGE = Path(__file__).with_name("web")
STATIC = {  # the only files the server gives out, so no path from the browser is ever opened
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/sans.ttf": ("fonts/AtkinsonHyperlegibleNext.ttf", "font/ttf"),
    "/mono.ttf": ("fonts/AtkinsonHyperlegibleMono.ttf", "font/ttf"),
    "/diagram.html": ("diagram.html", "text/html; charset=utf-8"),
    "/diagram.js": ("diagram.js", "text/javascript; charset=utf-8"),
    "/mermaid.js": ("mermaid/mermaid.min.js", "text/javascript; charset=utf-8"),  # version 13.0.0
}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; frame-src 'self'; "
          "img-src data: https://raw.githubusercontent.com/kubernetes/website/; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Mermaid needs inline styles, so it runs in a frame of its own, cut off from the page and the network
DIAGRAM_POLICY = ("sandbox allow-scripts; default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src data:; "
                  "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
CHECKS = ROOT / "manual_checks.jsonl"
PARTS = {"part1": "Part 1", "final": "Part 2"}  # the only configs the page offers
MAX_QUESTION, MAX_NOTE, MAX_BODY = 2000, 1000, 400_000
MAX_CONTEXT = (chat.TURNS + 1) * (MAX_QUESTION + 100)  # the earlier questions of a follow-up
AROUND = 40  # lines shown before and after a quote in the source panel
# more than any one question can use, both tries included, so a question can never pass the spending limit
WORST = {"input": 60_000, "cached": 0, "cache_write": 0, "output": 4000}

_paid = threading.Lock()  # one paid request at a time
_file = threading.Lock()


class Problem(Exception):
    """Something the page explains in plain words."""

    def __init__(self, kind, title, next_step, status=400, trace=None):
        super().__init__(title)
        self.status = status
        self.body = {"error": {"kind": kind, "title": title, "next": next_step},
                     "ms": trace and trace["total_ms"], "cost": trace and trace["cost"]}


# ---------- citations ----------


def line_range(raw, start, end):
    """The 1-based lines that hold the bytes start to end. Counted, not searched: the same words may appear twice."""
    return raw.count(b"\n", 0, start) + 1, raw.count(b"\n", 0, max(start, end - 1)) + 1


def github_link(repo, sha, file, first, last):
    """?plain=1 because GitHub renders these files and then ignores the line numbers."""
    plain = "?plain=1" if file.endswith((".md", ".csv")) else ""
    lines = f"#L{first}" if first == last else f"#L{first}-L{last}"
    return f"https://github.com/{repo}/blob/{sha}/{urlquote(file)}{plain}{lines}"


PICTURE = re.compile(rb"!\[([^\]]*)\]\(\s*(/[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")


def drawings(raw, start, end, repo, sha):
    """The diagrams and pictures that the quote itself contains, not those that only stand near it."""
    found = []
    for pattern in (MERMAID, PICTURE):
        for m in pattern.finditer(raw):
            if m.start() < end and m.end() > start:
                first, last = line_range(raw, m.start(), m.end())
                if pattern is MERMAID:
                    found.append({"code": (m[2] or m[3] or b"").decode(), "first": first, "last": last})
                elif repo == "kubernetes/website":  # Hugo serves static/images/x as /images/x
                    found.append({"picture": f"https://raw.githubusercontent.com/{repo}/{sha}/static{urlquote(m[2].decode(), safe='/%')}",
                                  "alt": m[1].decode(), "first": first, "last": last})
    return sorted(found, key=lambda d: d["first"])


def source(file, raw, start, end, badge, heading, repo, sha):
    """All the page needs to show one quote in its file, so it never has to ask for a file."""
    first, last = line_range(raw, start, end)
    lines = [line.removesuffix("\r") for line in raw.decode().removesuffix("\n").split("\n")]
    top = max(1, first - AROUND)
    line_end = raw.find(b"\n", end)
    return {"badge": badge, "file": file, "heading": heading, "first": first, "last": last,
            "text": raw[start:end].decode(), "url": repo and github_link(repo, sha, file, first, last),
            "drawings": drawings(raw, start, end, repo, sha), "top": top, "lines": lines[top - 1 : last + AROUND], "total": len(lines),
            # what stands on the first line before the quote, and on the last line after it
            "lead": raw[raw.rfind(b"\n", 0, start) + 1 : start].decode(),
            "tail": raw[end : line_end if line_end >= 0 else len(raw)].decode().removesuffix("\r")}


def kubernetes_sources(db, trace):
    pins = json.loads(MANIFEST.read_text())
    _, ids = show(load(db, trace["chunks"]))
    found = []
    for version, file, sha, start, end, _ in quote_spans(db, [ids[i] for i in trace["evidence_ids"]]):
        heading = db.execute("SELECT c.context FROM occurrences o JOIN chunks c ON c.id = o.chunk_id WHERE o.version = ? "
                             "AND o.file = ? AND o.start <= ? AND o.end > ? ORDER BY o.start DESC LIMIT 1", (version, file, start, start)).fetchone()
        found.append(source(file, raw_file(db, sha), start, end, version, heading[0] if heading else "",
                            "kubernetes/website", pins[version]["commit"]))
    return found


def own_repo(sha):
    """owner/name on GitHub if this commit has been pushed, else None. Uses what git already knows, not the network."""
    try:
        remote = system.git("remote", "get-url", "origin").decode().strip()
        pushed = system.git("branch", "-r", "--contains", sha).strip()
    except subprocess.CalledProcessError:
        return None
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", remote)
    return m[1] if m and pushed else None


# ---------- configs and versions ----------


def configs():
    """Part 1 and Part 2, each only if it can really run."""
    found = []
    for name, label in PARTS.items():
        try:
            c = load_config(name)
            if c["model"] in models.PRICES and c["prompt"] in PROMPTS:
                found.append({"name": name, "label": label, "model": c["model"], "chunks": c["chunks"]})
        except (ValueError, KeyError):  # missing or not valid TOML, or a setting is missing
            continue
    return found


def with_version(question, version):
    """(question to send, None), or (None, choices) when the question already names another version."""
    if version == "auto":
        return question, None
    now = resolve(question)
    named = [m for m in MENTION.finditer(question) if len(m[1]) > 1 or m[0][0].isalpha()]
    wanted = lambda q: resolve(q)[:2] == ([version], [])
    if now.assumed and not named:
        body = question.rstrip()
        mark = re.search(r"[?.!]*$", body)[0]
        added = f"{body.removesuffix(mark)} in Kubernetes {version}{mark}"
        if wanted(added):
            return added, None
    elif not now.assumed and wanted(question):
        return question, None
    about = ", ".join(now.versions + [f"{v} (not covered)" for v in now.not_covered])
    choices = [{"label": f"Send it as written, about {about}", "question": question}]
    if len(named) == 1:
        m = named[0]
        swapped = question[: m.start()] + f"Kubernetes {version}" + question[m.end() :]
        if m[0][0].isalpha() and m[0][0] not in "vV":  # it said "Kubernetes 1.35", "version 1.35" or "release 1.35"
            swapped = question[: m.start()] + re.sub(r"v?1\..*", version, m[0]) + question[m.end() :]
        if wanted(swapped):
            choices.append({"label": f"Ask about {version} instead", "question": swapped})
    return None, choices


def command(question, config):
    dashes = "-- " if question.startswith("-") else ""
    return f"./ask --config {shlex.quote(config)} {dashes}{shlex.quote(question)}"


# ---------- asking ----------


def warm():
    return dense._dense.cache_info().currsize > 0


def check_budget(model):
    spent, limit = models.spent(), models.SPEND_LIMIT
    if spent + 2 * models.cost_of(model, WORST) > limit:
        raise Problem("budget", f"The spending limit is reached: ${spent:.2f} of ${limit:.0f} is used.",
                      "No question was sent. Past answers still open. The limit is SPEND_LIMIT in src/kdocs/models.py.", 402)


def explain(e, model, search):
    """Turn a failure into words. The details go to the terminal, without keys."""
    print(KEY.sub("[key]", f"{type(e).__name__}: {e}"), file=sys.stderr)
    trace = getattr(e, "trace", None)
    if isinstance(e, ProviderError):
        text = str(e)
        if "Timeout" in text or "out of time" in text:
            return Problem("timeout", "The language model did not answer in time.",
                           "It was tried twice. Wait a moment, then send the question again.", 504, trace)
        if "AuthenticationError" in text or "PermissionDenied" in text:
            return Problem("key", "The model provider refused the API key.",
                           "Check the key in .env, restart ./ui, then send the question again.", 502, trace)
        if "RateLimitError" in text:
            return Problem("provider", "The model provider is limiting requests, or the account has no credit left.",
                           "Wait a minute, then send again. If it keeps failing, check the account's credit.", 502, trace)
        return Problem("provider", "The language model could not be reached.",
                       "It was tried twice. Check the internet connection, then send the question again.", 502, trace)
    try:
        models.client(model)
    except RuntimeError:
        name = models.provider(model)[1]
        return Problem("key", f"{name} is not set.",
                       "Add it to the .env file in the project folder, restart ./ui, then send the question again.", 503)
    if search and not DB.exists():
        return Problem("index", "The search index is missing.",
                       "Run: uv run python -m kdocs.setup. Then send the question again.", 503)
    if search and search != "bm25" and (not dense.VECTORS.exists() or "does not match the index" in str(e)):
        return Problem("index", "The search vectors are missing or older than the index.",
                       "Run: uv run python -m kdocs.dense. Then restart ./ui and send the question again.", 503)
    if isinstance(e, (subprocess.CalledProcessError, FileNotFoundError)) and not search:
        return Problem("git", "This project's files could not be read from git.",
                       "This mode needs git and a cloned repository, not a downloaded zip file.", 503)
    return Problem("internal", "The question could not be answered because of an error in the app.",
                   "The details are in the terminal where ./ui is running.", 500)


def since(started):
    return (time.perf_counter() - started) * 1000


def said(text, outcome, question, started):
    """A reply that needed no model."""
    return {"answer": text, "outcome": outcome, "sent": question, "config": None, "model": None, "sources": [],
            "ms": since(started), "cost": 0}


def again(reply, started):
    """An earlier answer, with the time of this request. "sent" stays the question it was written for."""
    return reply | {"ms": since(started), "cost": 0, "loaded_model": False, "reused": True}


def ask_kubernetes(question, config_name, version):
    if config_name not in {c["name"] for c in configs()}:
        raise Problem("config", "That config does not exist any more.", "Reload the page and choose another one.")
    if version not in ("auto", *VERSIONS):
        raise Problem("request", "That version is not available.", "Reload the page and choose another one.")
    sent, choices = with_version(question, version)
    if choices:
        return {"choose": choices, "picked": version}
    config = load_config(config_name)
    started = time.perf_counter()
    cold = config["search"] != "bm25" and not warm()
    key = ("kubernetes", config_name, resolve(sent))
    try:
        vector = chat.embed(sent) if config["search"] != "bm25" else None
        # without the version that the page adds: "in Kubernetes 1.36" makes any question look like one about Kubernetes
        if vector is not None and chat.off_topic(question, vector if sent == question else chat.embed(question)):
            return said(chat.OFF_TOPIC.format(about=chat.ABOUT["kubernetes"]), "off_topic", sent, started) | {"loaded_model": cold}
        if known := chat.recall(key, sent, vector):
            return again(known, started)
        check_budget(config["model"])
        before = since(started)
        with closing(connect()) as db:
            result, trace = answer(db, sent, config, purpose="ui")
            sources = kubernetes_sources(db, trace) if result["quotes"] else []
        if chat.ITSELF.search(result["answer"]):
            return said(chat.WHO.format(about=chat.ABOUT["kubernetes"]), "chat", sent, started) | {"cost": trace["cost"]}
    except Problem:
        raise
    except Exception as e:
        raise explain(e, config["model"], config["search"]) from e
    reply = {"answer": result["answer"], "outcome": trace["outcome"], "sources": sources, "sent": sent,
            "config": config_name, "model": trace["calls"][-1]["model"] if trace["calls"] else None,
            "ms": before + trace["total_ms"], "cost": trace["cost"], "loaded_model": cold and warm(), "git_commit": commit(),
            "raw": json.dumps(result, ensure_ascii=False, indent=2), "command": command(sent, config_name)}
    chat.remember(key, sent, vector, reply)
    return reply


def ask_system(question):
    started = time.perf_counter()
    try:
        key = ("system", system.git("rev-parse", "HEAD"))  # a new commit can change the answer
        vector = chat.embed(question) if warm() else None  # not worth loading the search model for
        if known := chat.recall(key, question, vector):
            return again(known, started)
        check_budget(system.MODEL)
        text, spans, trace = system.answer(question)
        if chat.ITSELF.search(text):
            return said(chat.WHO.format(about=chat.ABOUT["system"]), "chat", question, started) | {"cost": trace["cost"]}
    except Problem:
        raise
    except Exception as e:
        raise explain(e, system.MODEL, None) from e
    if trace["outcome"] == "rejected_output":
        print("Answer not used:", *trace["failures"], sep="\n  ", file=sys.stderr)
    sha = trace["commit"]
    repo = own_repo(sha)
    reply = {"answer": text, "outcome": trace["outcome"], "sent": question, "config": None, "ms": trace["total_ms"],
            "cost": trace["cost"], "model": trace["calls"][-1]["model"] if trace["calls"] else None,
            "git_commit": sha[:7], "pushed": bool(repo),
            "sources": [source(file, raw, start, end, sha[:7], heading, repo, sha) for file, raw, start, end, heading in spans]}
    chat.remember(key, question, vector, reply)
    return reply


def ask(body):
    question = body.get("question")
    if not isinstance(question, str) or not question.strip():
        raise Problem("request", "The question is empty.", "Type a question, then send it.")
    if len(question) > MAX_QUESTION:
        raise Problem("request", f"The question is longer than {MAX_QUESTION:,} characters.", "Shorten it, then send it.")
    if body.get("mode") not in ("kubernetes", "system"):
        raise Problem("request", "The page sent an unknown mode.", "Reload the page.")
    previous = body.get("previous")
    if previous is not None and (not isinstance(previous, str) or len(previous) > MAX_CONTEXT):
        raise Problem("request", "The earlier questions could not be read.", "Press New question, then ask again.")
    started = time.perf_counter()
    sent = chat.with_previous(question, previous)
    if reply := chat.canned(question, body["mode"]) or chat.canned(sent, body["mode"]):
        return said(*reply, question, started)
    if not _paid.acquire(blocking=False):
        raise Problem("busy", "Another question is still being answered.", "Send this one when it has finished.", 409)
    try:
        if body["mode"] == "system":
            return ask_system(sent)
        return ask_kubernetes(sent, body.get("config"), body.get("version", "auto"))
    finally:
        _paid.release()


# ---------- checks made by hand ----------


def save_check(body):
    """One line per save. Saving the same answer again adds a line, and the export keeps the last one."""
    text = {k: body.get(k) for k in ("answer_id", "question", "config", "model", "answer", "asked_at", "git_commit", "note")}
    text["model"] = text["model"] or ""  # no model is called for a version that is not covered
    quotes, proven = body.get("quotes"), body.get("quotes_prove_it")
    if (not all(isinstance(v, str) for v in text.values()) or body.get("verdict") not in ("correct", "partly", "wrong")
            or proven not in ("yes", "no", None) or len(text["note"]) > MAX_NOTE or not isinstance(quotes, list)
            or not all(isinstance(q, dict) and set(q) == {"version", "file", "text"} for q in quotes)
            or not all(isinstance(body.get(k), (int, float)) for k in ("ms", "cost"))):
        raise Problem("request", "The check could not be saved.", "Choose Correct, Partly or Wrong, then save again.")
    row = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **text, "verdict": body["verdict"],
           "quotes_prove_it": proven, "quotes": quotes, "ms": round(body["ms"]), "cost": body["cost"]}
    with _file, CHECKS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"checks": len(read_checks())}


def read_checks():
    rows = {}
    for line in CHECKS.read_text(encoding="utf-8").splitlines() if CHECKS.exists() else []:
        if line.strip():
            row = json.loads(line)
            rows[row["answer_id"]] = row
    return list(rows.values())


def checks_csv():
    columns = ("checked_at asked_at question config model verdict quotes_prove_it note answer quotes ms cost git_commit "
               "answer_id").split()
    # a spreadsheet would run a cell that starts like a formula
    safe = lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(columns)
    for row in read_checks():
        row = row | {"quotes": json.dumps(row["quotes"], ensure_ascii=False)}
        w.writerow([safe(row[c]) for c in columns])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read it as UTF-8


# ---------- server ----------


def state():
    found = configs()
    names = [c["name"] for c in found]
    return {"configs": found, "default_config": next((n for n in ("final", "part1") if n in names), names[0] if names else None),
            "versions": VERSIONS, "latest": LATEST, "compare": all(n in names for n in PARTS), "warm": warm(),
            "max_question": MAX_QUESTION, "max_note": MAX_NOTE, "checks": len(read_checks())}


class Handler(BaseHTTPRequestHandler):
    def local(self):
        """Only this page may talk to this server. A site that points its own name at 127.0.0.1 fails on Host.
        ./ui --share adds one https address, for a tunnel."""
        port = self.server.server_address[1]
        pages = {host: f"http://{host}" for host in (f"127.0.0.1:{port}", f"localhost:{port}")}
        if share := getattr(self.server, "share", None):
            pages[share] = f"https://{share}"
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        needs_origin = self.command == "POST"
        return host in pages and (origin == pages[host] if origin or needs_origin else True)

    def reply(self, status, body, kind="application/json; charset=utf-8", **headers):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": len(data), "Cache-Control": "no-store",
                            "Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff",
                            "Referrer-Policy": "no-referrer", **headers}.items():
            self.send_header(name, str(value))
        self.end_headers()
        self.wfile.write(data)

    def answer_with(self, work):
        try:
            if not self.local():
                raise Problem("origin", "This request did not come from the test console.",
                              "Open the address that ./ui printed.", 403)
            work()
        except Problem as p:
            self.reply(p.status, p.body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page was closed
        except Exception as e:
            self.reply(500, explain(e, system.MODEL, None).body)

    def do_GET(self):
        self.answer_with(self.get)

    def do_POST(self):
        # read before anything is refused: closing with unread data can destroy the reply on its way
        size = self.headers.get("Content-Length", "")
        self.body = self.rfile.read(int(size)) if size.isdecimal() and int(size) <= MAX_BODY else None
        self.answer_with(self.post)

    def get(self):
        if self.path in STATIC:
            name, kind = STATIC[self.path]
            policy = DIAGRAM_POLICY if self.path == "/diagram.html" else POLICY
            self.reply(200, (PAGE / name).read_bytes(), kind, **{"Content-Security-Policy": policy})
        elif self.path == "/api/state":
            self.reply(200, state())
        elif self.path == "/api/checks.csv":
            self.reply(200, checks_csv(), "text/csv; charset=utf-8",
                       **{"Content-Disposition": 'attachment; filename="manual_checks.csv"'})
        else:
            raise Problem("missing", "There is nothing at this address.", "Open the start page.", 404)

    def post(self):
        work = {"/api/ask": ask, "/api/check": save_check}.get(self.path)
        if not work:
            raise Problem("missing", "There is nothing at this address.", "Open the start page.", 404)
        if self.headers.get_content_type() != "application/json":
            raise Problem("request", "Only JSON is accepted.", "Use the page to ask questions.", 415)
        if self.body is None:
            raise Problem("request", "The request is too large.", "Shorten the question, then send it.", 413)
        try:
            body = json.loads(self.body)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise Problem("request", "The request is not valid JSON.", "Reload the page.")
        self.reply(200, work(body))

    def log_message(self, *args):
        pass  # questions and errors are shown on the page, the terminal only gets failures


def main():
    parser = argparse.ArgumentParser(prog="ui", description="Start the test console on this computer.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--share", metavar="ADDRESS", help="also answer at this tunnel address, such as https://abc.ngrok-free.app")
    args = parser.parse_args()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        sys.exit(f"Port {args.port} is in use. Is ./ui already running? If not, choose another: ./ui --port {args.port + 1}")
    server.daemon_threads = True
    server.share = (args.share or "").lower().removeprefix("https://").strip("/")
    url = f"http://127.0.0.1:{args.port}"
    print(f"Test console: {url}\nStop it with Ctrl+C.", file=sys.stderr)
    if server.share:
        print(f"Also at https://{server.share}: anyone with this address can ask paid questions and see your saved checks.", file=sys.stderr)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)


if __name__ == "__main__":
    main()
