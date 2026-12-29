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
GAP = r"\s+(?:(?:the|kubernetes|k8s|version|release|about|around|at|least)\s+){0,3}$"
SINCE = re.compile(r"\b(?:since|after|as of)" + GAP, re.I)
EVENT = (r"(?:introduced|added|removed|deprecated|promoted|released|dropped"
         r"|(?:graduated?|became|become|went|go|reach\w*)\s+(?:to\s+)?(?:alpha|beta|stable|ga|general)\b)")
HISTORY = re.compile(r"\b(?:since|before|after|until|prior to|as of|from)" + GAP
                     + r"|(?<!\bthe )(?<!\ba )(?<!\bany )\b" + EVENT + r"[^.?!]{0,40}\bin" + GAP, re.I)
# "which features went stable in 1.34" asks what that release did, so it is about 1.34 and not background
THINGS = (r"(?:(?:new|other|all|alpha|beta|stable|features?|gates?|apis?|flags?|fields?|things?|stuff|resources?|metrics?"
          r"|admission|plugins?)\s+)")
RELEASE = re.compile(rf"\b(?:what(?:'s)?\s+{THINGS}*|(?:which|what are|list|show me)\s+(?:the\s+)?{THINGS}+(?:that\s+)?)(?:(?:got|gets?|was|were|is|are|has|have|been|will|be)\s+)*"
                     + EVENT + r"[^.?!,]{0,40}\bin" + GAP, re.I)

# The rules below decide whether a version we do not have is asked about or is only part of the story.
FILLER = r"\s+(?:(?:an?|the|our|old|older|kubernetes|k8s|version|cluster|on|in|with|running)\s+){0,3}$"
NOW = re.compile(r"\b(?:we(?:'re| are| run| use)|i(?:'m| am| run| use)|still|currently|stuck)" + FILLER, re.I)
PAST = re.compile(r"\b(?:back (?:on|in|with)|used to(?: \w+)?|(?:we|i|clusters?|nodes?) (?:was|were|ran)"
                  r"|(?:upgraded|updated|moved|migrated|came|coming|switched|jumped|went)\b[^.?!]{0,30}\bfrom)" + FILLER, re.I)
CONTRAST = re.compile(r"\bwhat(?:'?s| is| has)? (?:changed?|new|different)\b|\b(?:did|has|have)\b.{0,60}\bchanged?\b"
                      r"|\bdiffer(?:s|ences?)?\b|\bdifferent (?:from|than|in)\b|\bcompar\w+|\bvs\b|\bversus\b"
                      r"|\bsame (?:as|in|on|for|between|across)\b", re.I)
JOINED = re.compile(r"\s*(?:[,/&+–—→-]|->)\s*|\W*(?:(?:and|or|to|through|until|till|than|with|also|(?:what|how) about)\W+)+"
                    r"(?:(?:in|on|for|the)\W+)*", re.I)
ASKS = re.compile(r"\W*(?:(?:and|so|but|ok|hi|hey)\W+)?(?:is|are|was|were|do|does|did|can|could|will|would|should|has|have"
                  r"|how|what|which|when|where|why|who)\b", re.I)


def background(question, found, i):
    """Is mention i, of an uncovered version, only there as background?

    "We needed a gate on 1.32, is it still needed in 1.37?" asks about 1.37. Next to a covered version, an uncovered
    one is asked about only when it is what the user runs now, is compared, is joined to another version
    ("1.34 and 1.36"), or has a question of its own ("does it work in 1.34? we also have 1.36").
    """
    # shortcut: loose pairs such as "was it in 1.34 already or only from 1.36" lose the note, extend JOINED if they matter
    _, start, end = found[i]
    if CONTRAST.search(question) or NOW.search(question[:start]):
        return False
    if PAST.search(question[:start]):
        return True
    covered = [m for m in found if f"1.{m[0]}" in VERSIONS]
    joined = any(JOINED.fullmatch(question[found[n][2] : found[n + 1][1]]) for n in (i - 1, i) if 0 <= n < len(found) - 1)
    if joined or not covered:
        return False
    opens = max((m.end() for m in re.finditer(r"[.?!;]\s|\n", question[:start])), default=0)
    stop = re.search(r"[.?!;](?:\s|$)|\n", question[end:])
    closes = end + stop.start() if stop else len(question)
    own_question = ASKS.match(question[opens:closes]) and not any(opens <= m[1] < closes for m in covered)
    return not own_question


class Resolved(NamedTuple):
    versions: list[str]  # searched, oldest first
    not_covered: list[str]  # asked about, but outside our docs
    assumed: bool  # no version was given, so the latest is used


def resolve(question):
    question = re.sub(r"\d", lambda d: str(int(d[0])), question)  # Hindi and other digits: १.३६ is 1.36
    found = []  # (minor, start, end)
    for m in MENTION.finditer(question):
        if len(m[1]) > 1 or re.match(r"[a-z]", m[0], re.I):
            found.append((int(m[1]), m.start(), m.end()))
    first, last = (int(v.split(".")[1]) for v in (VERSIONS[0], LATEST))

    if ALL.search(question) and not found:
        return Resolved(list(VERSIONS), [], False)

    asked = set()
    skip = {i for i, m in enumerate(found) if not first <= m[0] <= last and background(question, found, i)}
    for i, (minor, start, _) in enumerate(found):
        before = question[:start]
        if i in skip:
            continue
        if i and i - 1 not in skip and RANGE.fullmatch(question[found[i - 1][2] : start]):
            low, high = sorted((found[i - 1][0], minor))
            asked |= set(range(low, min(high, low + 50) + 1))
        elif len(found) == 1 and SINCE.search(before) and COMPARES.search(question) and first <= minor < last:
            asked |= set(range(minor, last + 1))  # "what changed since 1.36?"
        elif (len(found) == 1 and minor <= last and HISTORY.search(before)  # a newer release has no history yet
              and not RELEASE.search(before) and not WITH_LATEST.search(question)):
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
