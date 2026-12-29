"""Checks on the built index. Run `uv run python -m kdocs.ingest` first."""

import json
import random
import tomllib
import zlib

import pytest

from kdocs.ingest import MANIFEST, SKEW_POLICY, VERSIONS, clean, read_blobs, sentences, units
from kdocs.retrieve import bm25, connect, same_section, search


@pytest.fixture(scope="module")
def db():
    return connect()


def texts(db, question, version, k=10):
    return [
        db.execute("SELECT search_text FROM chunks WHERE id = ?", (cid,)).fetchone()[0]
        for cid, _ in bm25(db, question, version, k)
    ]


def files(db, question, version, k=10):
    return [
        row[0]
        for cid in search(db, question, version, k)  # what the assistant really gets, linked files included
        for row in db.execute("SELECT file FROM occurrences WHERE chunk_id = ? AND version = ?", (cid, version))
    ]


@pytest.mark.parametrize("version", VERSIONS)
def test_stored_positions_match_git(db, version):
    """500 random evidence units: our stored bytes equal the bytes in git at the pinned commit."""
    commit = json.loads(MANIFEST.read_text())[version]["commit"]
    rows = db.execute(
        "SELECT o.file, o.sha, o.start + s.start, o.start + s.end, s.kind, s.text FROM occurrences o "
        "JOIN sentences s USING (chunk_id) WHERE o.version = ? AND s.kind NOT IN ('heading', 'context')",
        (version,),
    ).fetchall()
    sample = random.Random(0).sample(rows, 500)
    in_git = read_blobs({f"{commit}:{r[0]}" for r in sample})
    for file, sha, start, end, kind, text in sample:
        ours = zlib.decompress(db.execute("SELECT content FROM files WHERE sha = ?", (sha,)).fetchone()[0])
        quote = in_git[f"{commit}:{file}"][start:end]
        assert ours[start:end] == quote
        assert quote.decode() == quote.decode().strip() != ""
        if kind == "code":  # code is barely cleaned, so the text must be the quote itself
            assert text.split()[0] in quote.decode()


def test_no_unit_starts_or_ends_inside_a_character(db):
    """All units from files with non-ASCII text decode cleanly."""
    checked = 0
    for sha, blob in db.execute("SELECT sha, content FROM files").fetchall():
        raw = zlib.decompress(blob)
        if raw.isascii():
            continue
        for start, end in db.execute(
            "SELECT o.start + s.start, o.start + s.end FROM occurrences o JOIN sentences s USING (chunk_id) "
            "WHERE o.sha = ?", (sha,)
        ):
            raw[start:end].decode()
            checked += 1
    assert checked > 1000


@pytest.mark.parametrize("q", ["--anonymous-auth", '"', "*", "AND", "", "a:b", "NEAR(x y)", "it's (", "日本", "\x00", "^x -y"])
def test_odd_questions_do_not_crash(db, q):
    bm25(db, q, "1.38")


def test_camel_case(db):
    hits = db.execute(
        "SELECT rowid FROM fts WHERE fts MATCH 'identifiers : readiness' AND rowid IN "
        "(SELECT id FROM chunks WHERE search_text LIKE '%readinessProbe%') LIMIT 1").fetchall()
    assert hits
    assert any("readinessProbe" in t for t in texts(db, "readiness", "1.38"))


def test_flag_and_description_stay_together(db):
    for version in VERSIONS:
        text = db.execute(
            "SELECT s.text FROM occurrences o JOIN sentences s USING (chunk_id) WHERE o.version = ? AND "
            "o.file LIKE '%/kube-apiserver.md' AND s.text LIKE '--anonymous-auth %'", (version,)
        ).fetchone()[0]
        assert "Enables anonymous requests" in text
        assert any(f.endswith("/kube-apiserver.md") for f in files(db, "kube-apiserver --anonymous-auth", version))


def test_results_belong_to_the_version(db):
    for version in VERSIONS:
        ids = [cid for cid, _ in bm25(db, "pod resource limits", version, 50)]
        assert len(ids) == 50
        for cid in ids:
            assert db.execute("SELECT 1 FROM occurrences WHERE chunk_id = ? AND version = ?", (cid, version)).fetchone()


def test_same_section_is_found_after_a_page_moved(db):
    cid, old = db.execute("SELECT o.chunk_id, o.file FROM occurrences o JOIN chunks c ON c.id = o.chunk_id WHERE "
                          "o.version = '1.35' AND o.file LIKE '%/pod-v1.md' AND c.context = 'Pod > Pod'").fetchone()
    twin = same_section(db, cid, "1.35", "1.38")
    new = db.execute("SELECT file FROM occurrences WHERE version = '1.38' AND chunk_id = ?", (twin,)).fetchone()[0]
    assert (old.split("/")[-2], new.split("/")[-2]) == ("workload-resources", "core")


def test_feature_gate_stage_is_found(db):
    gate = texts(db, "CPUManagerPolicyOptions feature gate stable", "1.36", 3)
    assert any("stage: stable" in t and 'fromVersion: "1.33"' in t for t in gate)


def test_yaml_example_is_found(db):
    assert any(f.endswith("examples/debug/termination.yaml") for f in files(db, "pod termination message yaml", "1.38"))


def test_sentence_splitting():
    raw = "Use a tool, e.g. Helm. See `a. B` and {{< x text=\"Hi. You\" >}} now. Naïve café? Yes.".encode()
    assert [raw[a:b].decode().strip() for a, b in sentences(raw, 0, len(raw))] == [
        "Use a tool, e.g. Helm.", "See `a. B` and {{< x text=\"Hi. You\" >}} now.", "Naïve café?", "Yes."]


def test_a_glossary_tag_on_its_own_line_does_not_split_a_sentence():
    raw = b'If it fails, the\n{{< glossary_tooltip text="endpoint" term_id="e" >}}\ncontroller removes the IP.\n{{< note >}}\nHi you.'
    assert [u.text for u in units(raw, "1.38", {}) if u.kind == "sentence"] == [
        "If it fails, the endpoint controller removes the IP.", "Hi you."]


def test_table_rows_carry_their_headers_but_quotes_do_not():
    md = b"| Name | Meaning |\n|---|:--|\n| `a` | one |\n| b | two \\| three |\n"
    html = (b"<table>\n<thead><tr><th>Field</th><th>Description</th></tr></thead>\n"
            b"<tr><td><code>x</code></td>\n<td>Does y.</td></tr>\n</table>\n")
    rows = [(u.text, md[u.start : u.end]) for u in units(md, "1.38", {})]
    assert rows == [("Name: `a` | Meaning: one", b"| `a` | one |"),
                    ("Name: b | Meaning: two \\| three", b"| b | two \\| three |")]
    (u,) = units(html, "1.38", {})
    assert u.text == "Field: x | Description: Does y."
    assert html[u.start : u.end] == b"<tr><td><code>x</code></td>\n<td>Does y.</td></tr>"


def test_version_tags_render_per_version_but_the_quote_stays_raw():
    raw = b"Kubernetes {{< skew currentVersion >}} needs\nthis <node-name> and `<node-name>`."
    for version in ("1.35", "1.38"):
        (u,) = units(raw, version, {})
        assert u.text == f"Kubernetes {version} needs this and `<node-name>`."
        assert raw[u.start : u.end] == raw


@pytest.mark.parametrize("version", VERSIONS)
def test_skew_tags_match_the_website(version):
    """layouts/shortcodes/skew.html counts from `latest` in hugo.toml, except for the current* names."""
    commit = json.loads(MANIFEST.read_text())[version]["commit"]
    (raw,) = read_blobs([f"{commit}:hugo.toml"]).values()
    params = tomllib.loads(raw.decode())["params"]
    latest, current = (int(params[k].removeprefix("v1.")) for k in ("latest", "version"))
    assert f"1.{current}" == version
    for tag, expected in {
        "latestVersion": f"1.{latest}", "prevMinorVersion": f"1.{latest - 1}", '"prevMinorVersion"': f"1.{latest - 1}",
        "oldestMinorVersion": f"1.{latest - 2}", "nextMinorVersion": f"1.{latest + 1}",
        "latestVersionAddMinor -1": f"1.{latest - 1}", "currentVersion": f"1.{current}",
        "currentVersionAddMinor 1": f"1.{current + 1}", "currentVersionAddMinor -3": f"1.{current - 3}",
        'currentVersionAddMinor -1 "-"': f"1-{current - 1}",
    }.items():
        assert clean(f"{{{{< skew {tag} >}}}}".encode(), "sentence", version, {}) == expected, tag


@pytest.mark.parametrize("version", VERSIONS)
def test_version_skew_policy_is_indexed(db, version):
    text = "\n".join(r[0] for r in db.execute(
        "SELECT s.text FROM occurrences o JOIN sentences s USING (chunk_id) WHERE version = ? AND file = ?",
        (version, SKEW_POLICY)))
    minor = int(version.split(".")[1])
    assert "`kubelet` may be up to three minor versions older than `kube-apiserver`" in text
    assert f"`kubelet` is supported at {version}, 1.{minor - 1}, 1.{minor - 2}, and 1.{minor - 3}" in text
    assert "(1.38, 1.37, 1.36)" in text  # the supported releases, the same on every branch


def test_extras_are_searched_only_when_asked(db):
    """Part 1 must never see them. The dates are in one quote together with the release they belong to."""
    extra = {c for (c,) in db.execute("SELECT chunk_id FROM extras")}
    assert min(extra) == db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] - len(extra) + 1  # added last
    question = "kubernetes 1.36 release schedule end of life date"
    assert not extra & {c for c, _ in bm25(db, question, "1.36", 200)}
    best = bm25(db, question, "1.36", 1, extras=True)[0][0]
    (text,) = db.execute("SELECT text FROM sentences WHERE chunk_id = ?", (best,)).fetchone()
    assert best in extra and 'endOfLifeDate: "2027-06-28"' in text and 'release: "1.36"' in text


def test_diagrams_and_pictures_are_extras(db):
    found = db.execute("SELECT c.context, c.search_text, o.file FROM extras e JOIN chunks c ON c.id = e.chunk_id "
                       "JOIN occurrences o ON o.chunk_id = c.id").fetchall()
    assert any(c.endswith("> Diagram") and "-->" in t for c, t, _ in found)
    assert any(c.endswith("> Picture") and "alt=" in t for c, t, _ in found)
    assert not any("/contribute/" in f or "classDef" in t for _, t, f in found)
