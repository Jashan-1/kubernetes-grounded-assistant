"""Decide which Kubernetes versions a question is about, with plain rules."""

import re
from typing import NamedTuple

from kdocs.ingest import VERSIONS

LATEST = VERSIONS[-1]
COVERED = f"{VERSIONS[0]} to {LATEST}"

# 1.36, v1.36, 1.36.2. Not nginx:1.14, 10.1.36.4 or "1.25 CPU". One-digit minors need a "v" or "Kubernetes".
MENTION = re.compile(
    r"(?<![\w.:/])(?:(?:kubernetes|k8s|version|release)[ -]?v?|v)?1\.(\d{1,3})(?:\.(?:\d+|x))?(?![\w%]|\.\d)"
    r"(?!\s*(?:cpus?|v?cores?|[kmg]i?b?|seconds?|secs?|ms|x)\b)",
    re.I,
)
ALL = re.compile(r"\b(?:all|every|each|any)\b(?: \w+){0,3} (?:versions?|releases?)\b|\bacross (?:\w+ )?versions\b", re.I)
WITH_LATEST = re.compile(r"\b(?:to|and|vs\.?|versus|with|than|or)\s+(?:the\s+)?(?:latest|current|newest)\b"
                         r"|\b(?:latest|current|newest)\b.{0,30}\b(?:to|and|vs\.?|versus|with|than|or)\b", re.I)
RANGE = re.compile(r"\s*(?:to|through|until|till|up to|-|–|—|→|->)\s*(?:kubernetes |k8s |version )?$", re.I)
COMPARES = re.compile(r"\b(?:chang\w*|differ\w*|new|compar\w*|added|removed)\b", re.I)
# "stable since 1.33" and "was it added in 1.33?" mention a version without asking about its docs
SINCE = re.compile(r"\b(?:since|after|as of)\s+(?:\w+\s+){0,2}$", re.I)
HISTORY = re.compile(
    r"\b(?:since|before|after|until|prior to|as of|from)\s+(?:\w+\s+){0,2}$"
    r"|\b(?:introduced|added|removed|deprecated|graduated?|promoted|became|become|released|dropped|went|go|reach\w*)\b"
    r"[^.?!]{0,40}\bin\s+(?:\w+\s+){0,2}$", re.I)


class Resolved(NamedTuple):
    versions: list[str]  # searched, oldest first
    not_covered: list[str]  # asked about, but outside our docs
    assumed: bool  # no version was given, so the latest is used


def resolve(question):
    found = []  # (minor, start, end)
    for m in MENTION.finditer(question):
        if len(m[1]) > 1 or re.match(r"[a-z]", m[0], re.I):
            found.append((int(m[1]), m.start(), m.end()))
    first, last = (int(v.split(".")[1]) for v in (VERSIONS[0], LATEST))

    if ALL.search(question) and not found:
        return Resolved(list(VERSIONS), [], False)

    asked = set()
    for i, (minor, start, _) in enumerate(found):
        before = question[:start]
        if i and RANGE.fullmatch(question[found[i - 1][2] : start]):
            low, high = sorted((found[i - 1][0], minor))
            asked |= set(range(low, min(high, low + 50) + 1))
        elif len(found) == 1 and SINCE.search(before) and COMPARES.search(question) and first <= minor < last:
            asked |= set(range(minor, last + 1))  # "what changed since 1.36?"
        elif len(found) == 1 and HISTORY.search(before) and not WITH_LATEST.search(question):
            continue
        elif SINCE.search(before) and not first <= minor <= last:
            continue  # "stable since 1.33 in 1.36?" asks about 1.36
        else:
            asked.add(minor)
    if asked and WITH_LATEST.search(question):
        asked.add(last)

    versions = [f"1.{n}" for n in sorted(asked) if first <= n <= last]
    not_covered = [f"1.{n}" for n in sorted(asked) if not first <= n <= last]
    if not asked:
        return Resolved([LATEST], [], not re.search(r"\b(?:latest|current|newest) (?:version|release|kubernetes|k8s)\b",
                                                    question, re.I))
    return Resolved(versions, not_covered, False)
