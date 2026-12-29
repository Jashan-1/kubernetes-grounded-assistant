"""Check a question file: every field is there and every gold text exists in git at the pinned commit.

uv run python -m kdocs.check_questions evaluations/dev.jsonl
"""

import json
import sys
from collections import Counter

from kdocs.ingest import MANIFEST, VERSIONS, read_blobs

CATEGORIES = ["concepts", "flags_fields", "howto", "troubleshooting", "one_version", "version_diff",
              "unanswerable", "false_premise"]
FIELDS = {"id", "category", "difficulty", "versions", "question", "answerable", "reference", "grading", "gold"}


def load(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def problems(questions):
    """A list of messages, empty when the file is fine."""
    commits = {v: pin["commit"] for v, pin in json.loads(MANIFEST.read_text()).items()}
    bad = [f"{q.get('id')}: fields differ: {FIELDS ^ q.keys()}" for q in questions if q.keys() != FIELDS]
    if bad:
        return bad
    for key in ("id", "question"):
        bad += [f"repeated {key}: {x}" for x, n in Counter(q[key] for q in questions).items() if n > 1]
    for q in questions:
        cited = {g["version"] for g in q["gold"]}
        checks = {
            "unknown category": q["category"] in CATEGORIES,
            "difficulty must be easy, medium or hard": q["difficulty"] in ("easy", "medium", "hard"),
            "empty question or reference": all(q[k].strip() for k in ("question", "reference")),
            "grading must be a list of must-have points":
                isinstance(q["grading"], list) and bool(q["grading"]) and all(p.strip() for p in q["grading"]),
            "unknown version": set(q["versions"]) <= set(VERSIONS),
            "only unanswerable questions have answerable false": q["answerable"] == (q["category"] != "unanswerable"),
            # every expected version needs evidence, and a question with no answer has none
            "gold versions differ from expected versions": cited == (set(q["versions"]) if q["answerable"] else set()),
            "answerable but no version": bool(q["versions"]) or not q["answerable"],
        }
        bad += [f"{q['id']}: {message}" for message, ok in checks.items() if not ok]
    if bad:
        return bad
    names = {f"{commits[g['version']]}:{g['file']}" for q in questions for g in q["gold"]}
    try:
        blobs = read_blobs(names) if names else {}
    except ValueError as error:  # git prints "missing" instead of a size
        return [f"a gold file does not exist at the pinned commit ({error})"]
    return [
        f"{q['id']}: gold text not found in {g['version']} {g['file']}"
        for q in questions
        for g in q["gold"]
        if not g["text"].strip() or g["text"].encode() not in blobs[f"{commits[g['version']]}:{g['file']}"]
    ]


if __name__ == "__main__":
    questions = load(sys.argv[1])
    found = problems(questions)
    print("\n".join(found) or f"{len(questions)} questions, {sum(len(q['gold']) for q in questions)} gold texts, all found")
    print(dict(Counter(q["category"] for q in questions)))
    sys.exit(bool(found))
