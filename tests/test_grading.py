"""The blind grading page, with made-up answers."""

import http.client
import json
import sys
import threading

import pytest

from kdocs.ingest import ROOT

sys.path.insert(0, str(ROOT / "grading"))
import make_sheet  # noqa: E402
import server as grading  # noqa: E402

SECRET = "made-up-system-name"
QUOTE = {"version": "1.38", "file": "a.md", "text": "<b>quote</b>", "first": 2, "last": 2, "url": "https://github.com/x", "before": "", "after": ""}


@pytest.fixture
def sheet(tmp_path):
    items = [{"id": i, "question": f"Q{i} <script>", "points": ["p"], "answer": "A", "quotes": [QUOTE]} for i in ("01", "02")]
    (tmp_path / "sheet.json").write_text(json.dumps(items))
    (tmp_path / "key.json").write_text(json.dumps({"01": SECRET, "02": SECRET}))
    server = grading.serve(tmp_path, 0)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    port = server.server_address[1]

    def call(method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Origin": f"http://127.0.0.1:{port}", **headers}
        c.request(method, path, body if isinstance(body, (str, bytes)) else json.dumps(body), {k: v for k, v in headers.items() if v})
        r = c.getresponse()
        return r.status, r.read().decode()

    call.folder = tmp_path
    yield call
    server.shutdown()
    server.server_close()


def mark(i, grade="correct", proof="yes", note=""):
    return {"id": i, "grade": grade, "quotes_prove_it": proof, "note": note}


def saved(sheet):
    return json.loads((sheet.folder / "grades.json").read_text())


def test_grades_are_saved_changed_and_kept_after_a_restart(sheet):
    assert sheet("POST", "/api/save", mark("01", proof=None))[0] == 200
    assert sheet("POST", "/api/save", mark("01", "wrong", "no", "why"))[0] == 200
    again = grading.Sheet(sheet.folder).saved["grades"]
    assert {k: again["01"][k] for k in ("grade", "quotes_prove_it", "note")} == {"grade": "wrong", "quotes_prove_it": "no", "note": "why"}


def test_finish_needs_every_mark_and_then_locks(sheet):
    sheet("POST", "/api/save", mark("01"))
    sheet("POST", "/api/save", mark("02", proof=None))
    status, body = sheet("POST", "/api/finish", {})
    assert status == 409 and "02" in body and "01" not in body
    sheet("POST", "/api/save", mark("02"))
    assert sheet("POST", "/api/finish", {})[0] == 200
    before = saved(sheet)
    assert before["finished_at"]
    assert sheet("POST", "/api/save", mark("01", "wrong"))[0] == 409
    assert saved(sheet) == before


def test_nothing_the_browser_gets_names_the_system_or_a_grade(sheet):
    pages = [sheet("GET", p) for p in ("/", "/page.js", "/page.css", "/api/sheet")]
    assert all(status == 200 and SECRET not in body for status, body in pages)
    data = json.loads(pages[-1][1])
    assert data["grades"] == {} and data["finished_at"] is None
    for path in ("/key.json", "/../key.json", "/api/key", "/grades.json"):
        assert sheet("GET", path)[0] == 404


def test_the_server_works_without_the_key_file(sheet):
    (sheet.folder / "key.json").unlink()
    assert sheet("GET", "/api/sheet")[0] == 200


@pytest.mark.parametrize("body", [mark("99"), mark("01", "great"), mark("01", proof="maybe"), mark("01", note="x" * 1001),
                                  {"id": "01"}, [], "not json", {"id": ["01"], "grade": None}])
def test_bad_grades_are_refused(sheet, body):
    assert sheet("POST", "/api/save", body)[0] in (400, 409)
    assert not (sheet.folder / "grades.json").exists()


def test_other_sites_cannot_read_or_write(sheet):
    assert sheet("POST", "/api/save", mark("01"), Origin="https://evil.example")[0] == 403
    assert sheet("POST", "/api/save", mark("01"), Origin=None)[0] == 403
    assert sheet("GET", "/api/sheet", Host="evil.example")[0] == 403


def test_picking_is_even_repeatable_and_never_repeats_a_question():
    runs = {r: [{"id": f"d{n:02}"} for n in range(30)] for r in ("x", "y", "z")}
    picked = make_sheet.pick(runs, 20, 7)
    assert picked == make_sheet.pick(runs, 20, 7) != make_sheet.pick(runs, 20, 8)
    assert len({line["id"] for _, line in picked}) == 20
    assert sorted(sum(r == run for r, _ in picked) for run in runs) == [6, 7, 7]


def test_a_core_sheet_needs_only_one_mark_and_shows_its_rule(sheet):
    items = json.loads((sheet.folder / "sheet.json").read_text())
    (sheet.folder / "sheet.json").write_text(json.dumps({"rule": "R", "items": items}))
    core = grading.Sheet(sheet.folder)
    assert core.rule == "R" and core.marks == ["quotes_prove_it"]
    core.save(mark("01", grade=None))
    with pytest.raises(grading.Refused, match="02"):
        core.finish()
    core.save(mark("02", grade=None, proof="no"))
    core.finish()
    assert core.saved["finished_at"]


def test_a_core_sheet_is_half_supported_and_never_repeats_a_question():
    runs = {r: [{"id": f"d{n:02}"} for n in range(40)] for r in ("v", "w", "x", "y", "z")}
    supported = {(r, f"d{n:02}") for r in runs for n in range(40) if n % 4 or r == "z"}  # z has no unsupported answer
    picked = make_sheet.pick_core(runs, supported, 20, 7)
    assert picked == make_sheet.pick_core(runs, supported, 20, 7) and len({x["id"] for _, x in picked}) == 20
    assert sum((r, x["id"]) in supported for r, x in picked) == 10
    assert len({r for r, _ in picked}) == 5
