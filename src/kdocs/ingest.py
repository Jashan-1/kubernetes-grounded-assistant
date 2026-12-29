"""Fetch the pinned docs, split them into chunks and evidence units, and build the SQLite index.

Every position is a UTF-8 byte offset into the raw file, never into cleaned text.

    uv run python -m kdocs.ingest           build from the commits in data/manifest.json
    uv run python -m kdocs.ingest --repin   first move the manifest to today's branch heads
"""

import hashlib
import html
import json
import os
import posixpath
import re
import sqlite3
import subprocess
import sys
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT / "data/raw/website.git"
MANIFEST = ROOT / "data/manifest.json"
REPORT = ROOT / "data/ingest_report.json"
DB = ROOT / "data/index/kdocs.db"
URL = "https://github.com/kubernetes/website.git"

DOCS, EXAMPLES, INCLUDES = "content/en/docs/", "content/en/examples/", "content/en/includes/"
SKEW_POLICY = "content/en/releases/version-skew-policy.md"  # the only page we use from outside those folders
SCHEDULE = "data/releases/schedule.yaml"
VERSIONS = ["1.35", "1.36", "1.37", "1.38"]
LATEST_MINOR = 38  # skew latest, prev, next and oldest count from this on every branch: `latest` in hugo.toml
CHUNK_CHARS = 2000  # about 500 tokens of cleaned text
UNIT_CHARS = 1500  # longer evidence units are cut
ROW_CHARS = 4000  # a table row stays whole unless it is huge, such as the --feature-gates flag
NOT_EVIDENCE = {"heading", "context"}  # shown to the model, never quoted


class Unit(NamedTuple):
    start: int
    end: int
    kind: str
    text: str  # cleaned


# ---------- git ----------


def git(*args, **kw):
    return subprocess.run(["git", "-C", REPO, *args], check=True, stdout=subprocess.PIPE, **kw).stdout


def pin():
    """Use release-X where the branch exists. A brand new release lives on main until then."""
    out = subprocess.run(["git", "ls-remote", "--heads", URL], check=True, stdout=subprocess.PIPE, text=True).stdout
    heads = {ref.removeprefix("refs/heads/"): sha for sha, ref in (line.split("\t") for line in out.splitlines())}
    refs = {v: f"release-{v}" if f"release-{v}" in heads else "main" for v in VERSIONS}
    if [v for v in VERSIONS if refs[v] == "main"] not in ([], [VERSIONS[-1]]):
        sys.exit(f"only the newest version may fall back to main: {refs}")
    pins = {v: {"ref": r, "commit": heads[r], "pinned_on": date.today().isoformat()} for v, r in refs.items()}
    MANIFEST.write_text(json.dumps(pins, indent=2) + "\n")


def fetch(pins):
    if not REPO.exists():
        subprocess.run(["git", "init", "-q", "--bare", REPO], check=True)
    for p in pins.values():
        have = subprocess.run(["git", "-C", REPO, "cat-file", "-e", p["commit"]], stderr=subprocess.DEVNULL)
        if have.returncode:
            git("fetch", "-q", "--depth", "1", URL, p["commit"])


def list_files(commit):
    """{path: blob sha}"""
    out = git("ls-tree", "-r", "-z", commit, DOCS, EXAMPLES, INCLUDES, SKEW_POLICY, SCHEDULE).decode()
    return {path: meta.split()[2] for meta, path in (e.split("\t") for e in out.split("\0") if e)}


def read_blobs(names):
    """{name: bytes} for blob shas or commit:path names, through one git process."""
    names = list(names)
    data = git("cat-file", "--batch", input="\n".join(names).encode() + b"\n")
    blobs, pos = {}, 0
    for name in names:
        eol = data.index(b"\n", pos)
        size = int(data[pos:eol].split()[-1])
        blobs[name] = data[eol + 1 : eol + 1 + size]
        pos = eol + 1 + size + 1
    return blobs


# ---------- cleaning, for search and for the model ----------

TAG = re.compile(r"\{\{[<%]\s*(/?[\w-]+)(.*?)/?\s*[%>]\}\}", re.S)
CODE_SPAN = re.compile(r"(`+[^`]+`+)")
HEADINGS = {"whatsnext": "What's next", "prerequisites": "Before you begin", "cleanup": "Clean up"}


def arg(args, name):
    m = re.search(rf'\b{name}\s*=\s*"([^"]*)"', args)
    return m[1] if m else ""


def render_tag(name, args, version, gates):
    minor = int(version.split(".")[1])
    words = [w.strip('"') for w in args.split()]
    if name == "skew" and words:
        if words[0].endswith("AddMinor"):
            base = minor if words[0].startswith("current") else LATEST_MINOR
            return f"1{words[2] if len(words) > 2 else '.'}{base + int(words[1])}"
        return {
            "currentVersion": version,
            "latestVersion": f"1.{LATEST_MINOR}",
            "nextMinorVersion": f"1.{LATEST_MINOR + 1}",
            "prevMinorVersion": f"1.{LATEST_MINOR - 1}",
            "oldestMinorVersion": f"1.{LATEST_MINOR - 2}",
            # the real patch number is outside the docs folder, so do not guess it
            "currentPatchVersion": f"{version}.x",
        }.get(words[0], "")
    if name == "param" and words == ["version"]:
        return f"v{version}"
    if name == "latest-version":
        return f"v1.{LATEST_MINOR}"
    if name == "glossary_tooltip":
        return arg(args, "text") or arg(args, "term_id").replace("-", " ")
    if name == "heading" and words:
        return HEADINGS.get(words[0], words[0].capitalize())
    if name == "feature-state":
        if gate := arg(args, "feature_gate_name"):
            return f"FEATURE STATE: {gates.get(gate, 'see feature gate')} (feature gate {gate})"
        since = arg(args, "for_k8s_version")
        return f"FEATURE STATE: Kubernetes {since} [{arg(args, 'state')}]"
    if name == "code_sample":
        return f"Example file: {arg(args, 'file')}"
    if name == "tab" and arg(args, "name"):
        return f"Tab: {arg(args, 'name')}"
    return ""


def clean(raw, kind, version, gates):
    text = raw.decode()
    text = TAG.sub(lambda m: render_tag(m[1], m[2], version, gates), text)
    if kind in ("code", "front_matter"):
        return text.strip()
    parts = CODE_SPAN.split(text)
    for i in range(0, len(parts), 2):  # odd parts are `code`, where <name> is a placeholder
        t = re.sub(r"<!--.*?-->", "", parts[i], flags=re.S)
        t = re.sub(r"</t[dh]>|<br\s*/?>|</li>", " ", t)
        t = re.sub(r"</?[a-zA-Z][^<>]*>", "", t)
        t = re.sub(r"\{#[^}]*\}", "", t)
        parts[i] = html.unescape(t).replace("**", "")
    text = re.sub(r"!?\[([^\]]*)\]\([^()\s]*(?:\s+\"[^\"]*\")?\)", r"\1", "".join(parts))
    return " ".join(text.split())


# ---------- splitting a file into units ----------

FENCE = re.compile(rb"\s*(?:[-*+]\s+)?(`{3,}|~{3,})\s*([\w-]*)")
HEADING = re.compile(rb" {0,3}(#{1,6})\s+(.+)")
ITEM = re.compile(rb"(\s*)(?:[-*+]|\d+[.)])\s+\S")
FIELD = re.compile(rb"(\s*)- \*\*")
# a line of block tags such as note or tabs. The excluded tags are words that sit inside a sentence
TAG_LINE = re.compile(rb"\s*(?:\{\{[<%](?!\s*(?:glossary_tooltip|skew|param|latest-))[^{}]*[%>]\}\}\s*)+$")
ROW = re.compile(rb"<tr\b.*?</tr>", re.S | re.I)
METRIC = re.compile(rb'<div class="metric" .*?(?=<div class="metric" |\Z)', re.S)
PROTECTED = re.compile(rb"\{\{.*?\}\}|`[^`]*`", re.S)
TH = re.compile(rb"<th\b[^>]*>(.*?)</th>", re.S | re.I)
MD_RULE = re.compile(rb"\s*\|?\s*:?-+:?\s*(\|\s*:?-*:?\s*)*$")
SENTENCE_END = re.compile(rb"[.!?][\"')\]*_]*(?:</p>)?\s+(?=[A-Z0-9`\[{(*\"<_])")
ABBREVIATION = re.compile(rb"(?:\b(?:e\.g|i\.e|etc|vs|cf|approx|incl|No)|(?:^|\s)\d+)\.$")
EDGE_TAGS = re.compile(rb"(?:\s|</?(?:p|ul|ol|li|div|br|hr|span)\b[^>]*>)+")


def cells(row):
    """The cells of one Markdown or HTML table row."""
    if b"<td" in row:
        return re.split(rb"<td\b[^>]*>", row)[1:]
    return re.split(rb"(?<!\\)\|", row.strip().removeprefix(b"|").removesuffix(b"|"))


def row_text(row, headers, version, gates):
    """`Field: x | Description: y`. Plain row text when the cells and headers do not line up."""
    names = [clean(h, "table_row", version, gates) for h in headers]
    values = [clean(c, "table_row", version, gates) for c in cells(row)]
    if len(names) == len(values):
        return " | ".join(f"{h}: {v}" if h else v for h, v in zip(names, values) if v)
    text = clean(row, "table_row", version, gates)
    return f"({' | '.join(h for h in names if h)}) {text}" if any(names) else text


def sentences(raw, start, end):
    """Cut a paragraph into sentence spans, never inside a tag or inline code."""
    body = raw[start:end]
    blocked = [m.span() for m in PROTECTED.finditer(body)]
    at = 0
    for m in SENTENCE_END.finditer(body):
        if any(a < m.start() + 1 < b for a, b in blocked) or ABBREVIATION.search(body[at : m.start() + 1]):
            continue
        yield start + at, start + m.end()
        at = m.end()
    yield start + at, end


def cut(raw, start, end, limit):
    """Cut a long span at a line, sentence or word break. Breaks are ASCII, so UTF-8 stays valid."""
    while end - start > limit:
        window = raw[start : start + limit]
        at = max(window.rfind(b"\n"), window.rfind(b". ") + 1)
        if at < limit // 3:
            at = window.rfind(b" ")
        if at <= 0:
            break
        yield start, start + at
        start += at
    yield start, end


def spans(raw, api_page):
    """Yield (start, end, kind, table_headers) for every piece of real content, in order."""
    lines, pos, headers = [], 0, []
    for line in raw.splitlines(keepends=True) if b"\r" not in raw else re.findall(rb"[^\n]*\n|[^\n]+$", raw):
        lines.append((pos, line))
        pos += len(line)
    i, n = 0, len(lines)

    def skip_to(offset):
        """Index of the first line that starts at or after offset."""
        j = i
        while j < n and lines[j][0] < offset:
            j += 1
        return j

    def breaks(line):
        s = line.strip()
        return (
            not s
            or s.startswith((b"|", b"<!--", b"<table"))
            or FENCE.match(line)
            or HEADING.match(line)
            or ITEM.match(line)
            or TAG_LINE.match(line)
        )

    if raw.startswith(b"---"):
        i = next((k + 1 for k in range(1, n) if lines[k][1].strip() == b"---"), 0)
        if b"\nstages:" in raw[: lines[i - 1][0]]:
            yield 0, lines[i - 1][0] + 3, "front_matter", []

    while i < n:
        start, line = lines[i]
        s = line.strip()
        if not s:
            i += 1
        elif s.startswith(b"<!--"):
            close = raw.find(b"-->", start)
            i = skip_to(close + 3) if close >= 0 else i + 1
        elif m := FENCE.match(line):
            j = i + 1
            while j < n and not (lines[j][1].strip().startswith(m[1]) and not lines[j][1].strip(b" \t\r\n`~")):
                j += 1
            i = min(j + 1, n)
            if m[2] != b"mermaid":
                yield start, lines[i - 1][0] + len(lines[i - 1][1]), "code", []
        elif HEADING.match(line):
            yield start, start + len(line), "heading", []
            i += 1
        elif s.startswith(b"<table"):
            close = raw.find(b"</table>", start)
            stop = close if close >= 0 else len(raw)
            i = max(skip_to(stop), i + 1)
            rows = [r.span() for r in ROW.finditer(raw, start, stop) if b"<td" in r[0]]
            headers = TH.findall(raw, start, rows[0][0] if rows else stop)
            k = 0
            while k < len(rows):
                a, b = rows[k]
                if b'colspan="2"' in raw[a:b] and k + 1 < len(rows):  # a flag name, then its description
                    k += 1
                    b = rows[k][1]
                yield a, b, "table_row", headers
                k += 1
        elif b'<div class="metric" ' in line:
            stop = raw.find(b"\n#", start)
            stop = stop if stop >= 0 else len(raw)
            for r in METRIC.finditer(raw[start:stop]):
                yield start + r.start(), start + r.end(), "table_row", []
            i = max(skip_to(stop), i + 1)
        elif s.startswith(b"|"):
            if i + 1 < n and MD_RULE.match(lines[i + 1][1]):  # the header row, shown with every row below it
                headers = cells(s)
                i += 2
                continue
            if i == 0 or not lines[i - 1][1].strip().startswith(b"|"):
                headers = []
            yield start, start + len(line), "table_row", headers
            i += 1
        elif TAG_LINE.match(line):
            name = TAG.search(s.decode())
            i += 1
            if name and name[1] in ("mermaid", "comment"):  # diagrams, and text the website hides
                while i < n and b"/" + name[1].encode() not in lines[i][1]:
                    i += 1
            elif b"feature-state" in s and b"feature_gate_name" not in s:
                yield start, start + len(line), "sentence", []  # states the version itself
            else:
                yield start, start + len(line), "context", []
        elif ITEM.match(line):
            field = FIELD.match(line) if api_page else None
            i += 1
            if field:  # `- **name** (type)`, a blank line, then its indented description
                while i < n and not FIELD.match(lines[i][1]) and (
                    not lines[i][1].strip() or lines[i][1].startswith(field[1] + b"  ")
                ):
                    i += 1
            else:
                while i < n and not breaks(lines[i][1]):
                    i += 1
            yield start, lines[i - 1][0] + len(lines[i - 1][1]), "list_item", []
        else:
            i += 1
            while i < n and not breaks(lines[i][1]):
                i += 1
            for a, b in sentences(raw, start, lines[i - 1][0] + len(lines[i - 1][1])):
                yield a, b, "sentence", []


def trim(raw, start, end, kind):
    """Drop outer whitespace, and wrapper tags such as <p> around a sentence."""
    if kind == "sentence" and (m := EDGE_TAGS.match(raw, start, end)):
        start = m.end()
    piece = raw[start:end]
    start += len(piece) - len(piece.lstrip())
    end = start + len(piece.strip())
    if kind == "sentence":
        while m := re.search(rb"\s*</(?:p|li|ul|ol|div)>$", raw[start:end]):
            end = start + m.start()
    return start, end


def units(raw, version, gates, api_page=False, whole_file=False):
    source = [(0, len(raw), "code", [])] if whole_file else spans(raw, api_page)
    for start, end, kind, headers in source:
        for a, b in cut(raw, start, end, ROW_CHARS if kind == "table_row" else UNIT_CHARS):
            a, b = trim(raw, a, b, kind)
            text = row_text(raw[a:b], headers, version, gates) if headers else clean(raw[a:b], kind, version, gates)
            if any(c.isalnum() for c in text):
                yield Unit(a, b, kind, text)


# ---------- chunks ----------


def title_of(raw):
    m = re.search(rb"^title:\s*(.+)$", raw[:3000], re.M)
    return m[1].decode().strip().strip("\"'") if m else ""


def gate_stage(raw):
    stages = re.findall(rb'- stage:\s*(\w+)(.*?)(?=- stage:|\Z)', raw.split(b"\n---", 1)[0], re.S)
    if not stages:
        return None
    since = re.search(rb'fromVersion:\s*"?([\d.]+)', stages[-1][1])
    return f"{stages[-1][0].decode()} since v{since[1].decode()}" if since else stages[-1][0].decode()


def chunk(file_units, title):
    """Yield (context, [units]). Levels 1-3 start a chunk, deeper headings only when it is big enough."""
    path, current, size, context = [(0, title)], [], 0, title

    def ready():
        return any(u.kind not in NOT_EVIDENCE for u in current)

    for u in file_units:
        if u.kind == "heading":
            level = len(re.match(r"#*", u.text)[0])
            name = u.text.lstrip("# ")
            if (level <= 3 or size > CHUNK_CHARS // 2) and current:
                if ready():
                    yield context, current
                current, size = [], 0
            path = [p for p in path if p[0] < level] + [(level, name)]
            if not current:
                context = " > ".join(p[1] for p in path if p[1])
                continue
        elif size + len(u.text) > CHUNK_CHARS and ready():
            yield context, current
            last = current[-1]
            current = [last] if last.kind == "sentence" and len(last.text) < 400 else []  # overlap
            size = sum(len(x.text) for x in current)
            context = " > ".join(p[1] for p in path if p[1])
        current.append(u)
        size += len(u.text)
    if ready():
        yield context, current


# ---------- pieces that only a config with `extras = true` searches ----------

MERMAID = re.compile(rb"^[ \t]*(`{3,}|~{3,})[ \t]*mermaid[^\n]*\n(.*?)^[ \t]*\1"
                     rb"|\{\{[<%]\s*mermaid\s*[>%]\}\}(.*?)\{\{[<%]\s*/\s*mermaid\s*[>%]\}\}", re.S | re.M)
STYLE = re.compile(r"^\s*(?:classDef|class|style|linkStyle|click|%%).*\n?", re.M)  # colours and links of a diagram
FIGURE = re.compile(rb"\{\{[<%]\s*figure\b.*?[>%]\}\}", re.S)
DESCRIBED = re.compile(rb'\b(?:alt|title|caption)\s*=\s*"[^"]{30,}"')
RELEASE = re.compile(rb"^- endOfLifeDate:.*?(?=^-|^\w|\Z)", re.S | re.M)


def extras(path, raw, found, title, version, gates):
    """Yield (context, [units]) for release dates, diagrams and picture descriptions, which units() leaves out."""
    if path == SCHEDULE:
        for m in RELEASE.finditer(raw):
            text = m[0].decode().strip()
            release = re.search(r'^  release: "?([\d.]+)', text, re.M)[1]
            yield (f"Kubernetes {release} release schedule > release date, patch releases, maintenance mode, end of life",
                   [Unit(m.start(), m.start() + len(m[0].rstrip()), "code", text)])
        return
    if path.startswith(DOCS + "contribute/") or path == DOCS + "test.md":
        return  # there, diagrams are only examples for writers
    headings = [(u.start, u.text.lstrip("# ")) for u in found if u.kind == "heading"]

    def context(at, what):
        return " > ".join([title, *[name for start, name in headings if start < at][-1:], what])

    for m in MERMAID.finditer(raw):
        body = 2 if m[2] is not None else 3
        parts = [trim(raw, a, b, "code") for a, b in cut(raw, *m.span(body), UNIT_CHARS)]
        us = [Unit(a, b, "code", STYLE.sub("", raw[a:b].decode()).strip()) for a, b in parts]
        if us := [u for u in us if any(c.isalnum() for c in u.text)]:
            yield context(m.start(), "Diagram"), us
    for m in FIGURE.finditer(raw):
        us = [Unit(m.start() + d.start(), m.start() + d.end(), "sentence", clean(d[0], "sentence", version, gates))
              for d in DESCRIBED.finditer(m[0])]
        if us:
            yield context(m.start(), "Picture"), us


def process(job):
    """One file in one version -> its chunks. Runs in a worker process."""
    path, sha, raw, version, gates, used_by = job
    is_md = path.endswith(".md")
    title = title_of(raw) if is_md else path.removeprefix(EXAMPLES)
    if "/feature-gates/" in path and title:
        title = f"Feature gate > {title}"
    if used_by:
        title += f" > {used_by}"
    found = [] if path == SCHEDULE else list(units(raw, version, gates, api_page="/kubernetes-api/" in path, whole_file=not is_md))
    return version, path, sha, keyed(raw, chunk(found, title)), keyed(raw, extras(path, raw, found, title, version, gates))


def keyed(raw, chunks):
    result = []
    for context, us in chunks:
        start, end = us[0].start, us[-1].end
        body = "\n".join(u.text for u in us)
        rel = [(u.start - start, u.end - start, u.kind, u.text) for u in us]
        # identical raw text can render differently per version, so both are part of the identity
        key = hashlib.sha256(json.dumps([context, rel]).encode() + raw[start:end]).hexdigest()
        result.append((key, context, body, rel, start, end))
    return result


# ---------- links between files ----------


def check_links(files, blobs, version):
    """Resolve include and code_sample tags as Hugo does. Returns example users and missing targets."""
    used_by, missing, counts = {}, [], Counter()
    for path, sha in files.items():
        if not path.endswith(".md"):
            continue
        folder = posixpath.dirname(path)
        for m in TAG.finditer(blobs[sha].decode()):
            if m[1] == "include":
                target = m[2].strip().strip('"')
                options = [INCLUDES + target, posixpath.normpath(f"{folder}/{target}")]
            elif m[1] in ("code_sample", "tab") and (target := arg(m[2], "file") or arg(m[2], "include")):
                options = [posixpath.normpath(f"{folder}/{target}"), posixpath.normpath(EXAMPLES + target)]
            else:
                continue
            counts[m[1]] += 1
            hit = next((o for o in options if o in files or f"{o}.md" in files), None)
            if not hit:
                missing.append({"version": version, "file": path, "tag": m[0]})
            elif m[1] == "code_sample":
                used_by.setdefault(hit, title_of(blobs[sha]))
    return used_by, missing, counts


# ---------- build ----------

SCHEMA = """
CREATE TABLE files (sha TEXT PRIMARY KEY, content BLOB NOT NULL);  -- git blob sha, zlib content
CREATE TABLE chunks (id INTEGER PRIMARY KEY, hash TEXT UNIQUE, context TEXT, search_text TEXT);
CREATE TABLE occurrences (chunk_id INTEGER, version TEXT, file TEXT, sha TEXT, start INTEGER, end INTEGER);
CREATE TABLE sentences (chunk_id INTEGER, n INTEGER, start INTEGER, end INTEGER, kind TEXT, text TEXT,
                        PRIMARY KEY (chunk_id, n)) WITHOUT ROWID;
CREATE TABLE extras (chunk_id INTEGER PRIMARY KEY);  -- searched only when a config asks for them
CREATE TABLE versions (version TEXT PRIMARY KEY, ref TEXT, commit_sha TEXT);
CREATE VIRTUAL TABLE fts USING fts5(context, body, identifiers, content='', tokenize='porter unicode61');
-- the same with the extras. A table of its own, because new rows change the score of every other row
CREATE VIRTUAL TABLE fts_extras USING fts5(context, body, identifiers, content='', tokenize='porter unicode61');
"""

CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


FLAG = re.compile(r"(?<![\w-])--([a-zA-Z][\w-]*)")
FLAG_DEFINITION = re.compile(r"^--([a-zA-Z][\w-]*)", re.M)


def identifiers(text, flag=FLAG):
    """Extra search terms: readinessProbe -> 'readiness Probe', --anonymous-auth -> 'flaganonymousauth'."""
    words = dict.fromkeys(re.findall(r"\w+", text))
    split = [s for w in words if (s := CAMEL.sub(" ", w)) != w]
    flags = ["flag" + re.sub(r"[-_]", "", f).lower() for f in dict.fromkeys(flag.findall(text))]
    return " ".join(split + flags)


def indexable(path):
    return path == SCHEDULE or path.endswith(".md") if not path.startswith(EXAMPLES) else not path.endswith((".png", ".svg"))


def build():
    pins = json.loads(MANIFEST.read_text())
    fetch(pins)
    trees = {v: list_files(p["commit"]) for v, p in pins.items()}
    blobs = read_blobs({sha for t in trees.values() for path, sha in t.items() if indexable(path)})

    jobs, missing, report = [], [], {"versions": {}}
    for v, tree in trees.items():
        files = {p: s for p, s in tree.items() if indexable(p)}
        gates = {
            title_of(blobs[s]): stage
            for p, s in files.items()
            if "/feature-gates/" in p and (stage := gate_stage(blobs[s]))
        }
        used_by, gone, counts = check_links(files | {p: s for p, s in tree.items() if p not in files},
                                            blobs, v)
        missing += gone
        report["versions"][v] = {
            "files_indexed": len(files),
            "files_left_out": Counter(posixpath.basename(p).split(".")[-1] for p in tree if p not in files),
            "tags_checked": counts,
            "feature_gates": len(gates),
        }
        jobs += [(p, s, blobs[s], v, gates, used_by.get(p)) for p, s in files.items()]
    jobs.sort(key=lambda j: -len(j[2]))  # big pages first, so no worker is left with one at the end

    with ProcessPoolExecutor() as pool:
        results = sorted(pool.map(process, jobs, chunksize=8), key=lambda r: (r[0], r[1]))

    DB.parent.mkdir(parents=True, exist_ok=True)
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO versions VALUES (?,?,?)", [(v, p["ref"], p["commit"]) for v, p in pins.items()])
    db.executemany("INSERT INTO files VALUES (?,?)", ((s, zlib.compress(b)) for s, b in sorted(blobs.items())))
    ids, total, empty = {}, Counter(), Counter()

    def add(version, path, sha, chunks, tables):
        for key, context, body, rel, start, end in chunks:
            if key not in ids:
                # only the row that defines a flag gets its token, or pages that mention it would outrank it
                cid = ids[key] = len(ids) + 1
                db.execute("INSERT INTO chunks VALUES (?,?,?,?)", (cid, key, context, body))
                words = identifiers(f"{context}\n{body}", FLAG_DEFINITION)
                for table in tables:
                    db.execute(f"INSERT INTO {table}(rowid, context, body, identifiers) VALUES (?,?,?,?)", (cid, context, body, words))
                db.executemany("INSERT INTO sentences VALUES (?,?,?,?,?,?)",
                               ((cid, n, *u) for n, u in enumerate(rel)))
            db.execute("INSERT INTO occurrences VALUES (?,?,?,?,?,?)", (ids[key], version, path, sha, start, end))

    for version, path, sha, chunks, _ in results:
        empty[version] += not chunks and path != SCHEDULE
        total[version] += len(chunks)
        add(version, path, sha, chunks, ("fts", "fts_extras"))
    usual = len(ids)
    for version, path, sha, _, chunks in results:  # last, so that they change no other chunk's id
        add(version, path, sha, chunks, ("fts_extras",))
    db.executemany("INSERT INTO extras VALUES (?)", ((i,) for i in range(usual + 1, len(ids) + 1)))
    db.execute("CREATE INDEX occ ON occurrences(version, chunk_id)")
    db.execute("CREATE INDEX ctx ON chunks(context)")
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(tmp, DB)

    for v in pins:
        report["versions"][v] |= {"chunks": total[v], "files_without_content": empty[v]}
    report |= {
        "chunks_total": sum(total.values()),
        "chunks_unique": usual,
        "extra_chunks_unique": len(ids) - usual,
        "unique_files": len(blobs),
        "unresolved_tags": missing,
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), f"\nindex: {DB.stat().st_size / 1e6:.0f} MB", file=sys.stderr)


if __name__ == "__main__":
    if "--repin" in sys.argv or not MANIFEST.exists():
        pin()
    build()
