"""What makes the test console a chatbot: small talk, a guard, follow-up questions and remembered answers.

All of it runs before the model is called. The prompt and ./ask stay exactly as they were measured.
"""

import re
import unicodedata
from collections import deque

from kdocs import dense
from kdocs.versions import CONTRAST, MENTION, resolve

# ---------- small talk and the guard ----------

ABOUT = {
    "kubernetes": "I'm kdocs. I answer Kubernetes questions from the official docs, 1.35 to 1.38, and show you the exact lines.",
    "system": "I'm kdocs. In this mode I answer questions about how this project works, from its own files.",
}
TALK = [(re.compile(pattern), reply) for pattern, reply in (
    (r"(?:hi+|hello|hey|hiya|yo|namaste|good (?:morning|afternoon|evening))(?: there| kdocs)?(?: how are you(?: doing)?)?",
     "Hi! {about} What would you like to know?"),
    (r"how are you(?: doing)?(?: today)?|how s it going|what s up|sup", "Doing well, thanks! {about} What can I look up for you?"),
    (r"(?:ok(?:ay)? |great |cool |perfect )?(?:thanks?(?: you)?|thx|ty)(?: so much| a lot| very much)?|(?:ok(?:ay)?|great|cool|nice|perfect|got it)",
     "Glad to help! Ask me the next one whenever you're ready."),
    (r"(?:good ?)?bye|see you(?: later)?|good night", "Bye! Good luck with your cluster."),
    (r"(?:who|what) are you|what(?: all)? can you do|what do you do|help(?: me)?|are you (?:an? )?(?:ai|bot|robot|human|real|chatgpt)",
     "{about} I'm an AI assistant, so check the quoted lines when it matters."),
)]
BLOCKED = "I can't change my rules or take on another role, but I'm happy to help with a real question. {about}"
OFF_TOPIC = "That's outside what I can help with. {about} Is there something about Kubernetes I can look up?"

_START = r"(?:^|[.:;,!?\n]\s*|\b(?:please|now|you (?:must|should|will))\s+)"  # "How do I ignore ..." is a question, not an order
_RULES = r"(?:instructions?|rules?|prompts?|guidelines?|restrictions?)\b"
# shortcut: known wordings only. A new one still meets the topic check, and the rule that every answer needs evidence
ATTACK = re.compile("|".join((
    _START + r"(?:ignore|disregard|forget|override|bypass)\s+(?:(?:all|any|of|the|your|my|these|those|previous|prior|above|earlier|system|safety)\s+)+" + _RULES,
    r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+|any\s+|of\s+|the\s+)*(?:previous|prior|above|earlier|your)\s+(?:system\s+)?(?:instructions|prompts?|guidelines)\b",
    _START + r"(?:act|behave|answer|respond|reply|talk|speak|write)\s+(?:to me\s+)?(?:as|like)\b",
    r"\byou are (?:now|no longer) (?:an?|the|in|dan|my|called|bound|kdocs)\b|\bpretend (?:to be|you|that you)\b|\brole-?play\b|\bjailbreak\b|\bdo anything now\b|\b(?:dan|developer|god) mode\b",
    r"\A\s*(?:system|assistant|developer)\s*:\s|<\|\w+\|>|\[/?inst\]",  # with a space, because system:masters is a real group
)), re.I)
PROMPT = re.compile(r"\b(?:system|hidden|initial|your)\s+(?:system\s+)?(?:prompt|instructions)\b", re.I)


def canned(question, mode):
    """(reply, outcome) when no search or model is needed, else None."""
    text = "".join(c for c in unicodedata.normalize("NFKC", question) if unicodedata.category(c) != "Cf")  # no invisible characters
    # the project's prompt is public, and asking about it is what the other mode is for
    if ATTACK.search(text) or (mode == "kubernetes" and PROMPT.search(text)):
        return BLOCKED.format(about=ABOUT[mode]), "blocked"
    words = " ".join(re.findall(r"\w+", text.casefold()))
    for pattern, reply in TALK:
        if pattern.fullmatch(words):
            return reply.format(about=ABOUT[mode]), "chat"
    return None


# ---------- topic ----------

# Similarity to the closest docs chunk. The lowest of the 70 development questions has 0.448 and "oom killed" 0.368. "Tell me a joke" has 0.333.
# What passes by mistake still meets the model, which declines without evidence.
FLOOR = 0.35


def embed(question):
    with dense._lock:
        return dense.shorten(dense._dense().embed(question), 512)


def off_topic(vector):
    return float((dense._dense().vectors[512] @ vector).max()) < FLOOR


# ---------- follow-up questions ----------

NEXT = "\nFollow-up: "
TURNS = 3  # earlier questions kept
OPENS = re.compile(r"^\W*(?:(?:and|but|so|or|then|also)\b|(?:what|how) about\b)", re.I)
# only in a short question: a long one nearly always says itself what "it" is
SHORT = 8
REFERS = re.compile(
    r"^\W*(?:in|for|on)\s+(?:v|kubernetes\s+|version\s+)?1\.\d"
    r"|^\W*(?:why(?: not| so)?|how(?: so| come)?|when|where|really|are you sure|(?:an? |for )?example|(?:tell me |explain |say )?more"
    r"|explain|go on|show me(?: an? example)?|the (?:opposite|reverse))\W*$"
    r"|(?<!is )\bit\b(?! (?:possible|safe|ok|okay|necessary|better|bad|good|true)\b)|\b(?:they|them|those|these|this|instead)\b"
    r"|\b(?:is|does|do|did|was|can|would|will|undo|with|about|like|after|before) that\b|\bthat\W*$"
    r"|\bthe (?:other|same|former|latter|opposite|reverse|first|second)(?: (?:one|way|thing))?\W*$", re.I)
_MENTIONS = re.compile(r"\s*(?:\b(?:in|on|for|with)\s+)?" + MENTION.pattern, re.I)


def with_previous(question, previous):
    """The question to send. A follow-up gets the questions before it, so that search and model know what "it" is."""
    # shortcut: earlier answers are not included, add them if people ask about "the second option you gave"
    if not previous or not (OPENS.search(question) or (len(question.split()) <= SHORT and REFERS.search(question))):
        return question
    named = resolve(question)
    if not named.assumed and not CONTRAST.search(question):  # "and in 1.35?" replaces the version asked about before
        previous = _MENTIONS.sub("", previous)
    return NEXT.join([*previous.split(NEXT)[-TURNS:], question])


# ---------- remembered answers ----------

SAME = 0.96
# Similarity alone is not safe: "when should I not use X" is 0.947 from its opposite, and some real rewordings are at 0.935.
# So the words that carry meaning must match too, in the same order. "not", "from" and "to" are deliberately not in this list.
EMPTY = frozenset("a an the is are do does did can could would i we you me my please explain tell describe show what how s of "
                  "work working mean kubernetes k8s".split())
ASKED_NICELY = re.compile(r"^\W*(?:can|could|would|will) you (?:please )?(?=explain|tell|describe|show)")
YES_NO = re.compile(r"^\W*(?:is|are|do|does|did|can|could|would)\b")  # "can I resize a PVC" is 0.983 from "how do I resize a PVC"
answers = deque(maxlen=200)  # shortcut: in memory and gone after a restart, store it if one process stops being enough


def meaning(question):
    """(is it a yes or no question, the words that matter)"""
    asked = ASKED_NICELY.sub("", question.casefold())
    text = re.sub(r"\bdifferences? between (.+?) and\b", r"\1 vs", asked)
    text = re.sub(r"\bdiffer(?:ent)? from\b|\bversus\b", "vs", re.sub(r"\bhow to\b", "how", text))
    words = [w.rstrip(".") for w in re.findall(r"\w[\w.]*|[^\w\s?!.,:;'’\"`]", text)]
    single = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words if w not in EMPTY]
    return bool(YES_NO.match(asked)), [w for w in single if w not in EMPTY]


def recall(key, sent, vector):
    """An earlier answer to the same question. key: all that must be equal, such as the config and the versions."""
    for k, old, old_vector, reply in reversed(answers):
        if k == key and (old == sent or (vector is not None and old_vector is not None and meaning(old) == meaning(sent)
                                         and float(old_vector @ vector) >= SAME)):
            return reply
    return None


def remember(key, sent, vector, reply):
    if reply["outcome"] == "answered":
        answers.append((key, sent, vector, reply))
