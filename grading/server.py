"""A local page for grading answers by hand, blind. Start it with ./grade, or ./grade <sheet name>.

A sheet is a folder in experiments/grading:
  sheet.json   what the page shows. It never says which system wrote an answer. It is a list of answers, or
               {"rule": text, "items": answers} for a sheet that asks only whether the core claims are proven.
  grades.json  the grades, saved after every click.
  key.json     which system wrote which answer. This server never opens it.
"""

import argparse
import json
import os
import re
import sys
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
SHEETS = HERE.parent / "experiments/grading"
STATIC = {"/": ("page.html", "text/html"), "/page.css": ("page.css", "text/css"), "/page.js": ("page.js", "text/javascript")}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
          "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
GRADES, PROOF = ("correct", "partly", "wrong", None), ("yes", "no", None)
MAX_NOTE, MAX_BODY = 1000, 20_000


class Refused(Exception):
    """Shown on the page as it is."""


class Sheet:
    def __init__(self, folder):
        sheet = json.loads((folder / "sheet.json").read_text(encoding="utf-8"))
        self.items, self.rule = (sheet["items"], sheet["rule"]) if isinstance(sheet, dict) else (sheet, None)
        self.marks = ["quotes_prove_it"] if self.rule else ["grade", "quotes_prove_it"]
        self.ids = {item["id"] for item in self.items}
        self.file = folder / "grades.json"
        self.lock = threading.Lock()
        self.saved = {"finished_at": None, "grades": {}}
        if self.file.exists():
            self.saved = json.loads(self.file.read_text(encoding="utf-8"))

    def write(self, new):
        """Replace the file in one step, so a crash cannot leave half of it."""
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, self.file)
        self.saved = new

    def save(self, body):
        item, grade, proof, note = (body.get(k) for k in ("id", "grade", "quotes_prove_it", "note"))
        if item not in self.ids or grade not in GRADES or proof not in PROOF or not isinstance(note, str) or len(note) > MAX_NOTE:
            raise Refused("This grade could not be read, so it was not saved.")
        with self.lock:
            if self.saved["finished_at"]:
                raise Refused("This sheet is finished, so its grades are locked.")
            row = {"grade": grade, "quotes_prove_it": proof, "note": note, "saved_at": now()}
            self.write(self.saved | {"grades": dict(sorted((self.saved["grades"] | {item: row}).items()))})

    def finish(self):
        with self.lock:
            missing = [i for i in sorted(self.ids) if not all(self.saved["grades"].get(i, {}).get(k) for k in self.marks)]
            if missing:
                raise Refused(f"Not finished: a mark is missing on {', '.join(missing)}.")
            if not self.saved["finished_at"]:
                self.write(self.saved | {"finished_at": now()})


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(data)),
                            "Cache-Control": "no-store", "Content-Security-Policy": POLICY,
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        """Only this page may talk to this server. A site that points its own name at 127.0.0.1 fails on Host."""
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}") and (
            origin == f"http://{host}" or (origin is None and self.command == "GET"))

    def do_GET(self):
        sheet = self.server.sheet
        if not self.local():
            self.reply(403, {"error": "Open the address that ./grade printed."})
        elif self.path in STATIC:
            name, kind = STATIC[self.path]
            self.reply(200, (HERE / name).read_bytes(), kind)
        elif self.path == "/api/sheet":
            self.reply(200, {"items": sheet.items, "marks": sheet.marks, "rule": sheet.rule, "max_note": MAX_NOTE, **sheet.saved})
        else:
            self.reply(404, {"error": "Not found."})

    def do_POST(self):
        # read before anything is refused: closing with unread data can destroy the reply on its way
        size = self.headers.get("Content-Length", "")
        raw = self.rfile.read(int(size)) if size.isdecimal() and int(size) <= MAX_BODY else b""
        if not self.local():
            return self.reply(403, {"error": "Open the address that ./grade printed."})
        try:
            if self.path == "/api/save":
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError
                self.server.sheet.save(body)
            elif self.path == "/api/finish":
                self.server.sheet.finish()
            else:
                return self.reply(404, {"error": "Not found."})
        except Refused as e:
            return self.reply(409, {"error": str(e)})
        except (ValueError, TypeError):
            return self.reply(400, {"error": "This grade could not be read, so it was not saved."})
        except OSError as e:
            return self.reply(500, {"error": f"The grade could not be written to disk ({e.strerror})."})
        self.reply(200, {"finished_at": self.server.sheet.saved["finished_at"]})

    def log_message(self, *_):
        pass


def serve(folder, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.sheet = Sheet(folder)
    return server


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="./grade")
    p.add_argument("sheet", nargs="?", default="round1", help="a folder in experiments/grading (default: round1)")
    p.add_argument("--port", type=int, default=8378)
    p.add_argument("--no-open", action="store_true", help="do not open the browser")
    a = p.parse_args()
    if not re.fullmatch(r"[\w-]+", a.sheet) or not (SHEETS / a.sheet / "sheet.json").exists():
        sys.exit(f"There is no sheet named {a.sheet!r} in experiments/grading.")
    try:
        server = serve(SHEETS / a.sheet, a.port)
    except OSError:
        sys.exit(f"Port {a.port} is in use. Close the other ./grade first, or add --port {a.port + 1}.")
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Grading {a.sheet}: {url}\nEvery click is saved. Press Ctrl+C here to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
