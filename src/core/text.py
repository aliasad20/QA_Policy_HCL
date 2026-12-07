"""Shared, deterministic text utilities: tokenising, stemming, sentence splitting,
quantity extraction and the query-term coverage score used for evidence checks.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Iterable

import snowballstemmer

_STEMMER = snowballstemmer.stemmer("english")
_STEM_CACHE: dict[str, str] = {}

STOPWORDS = frozenset(
    """a an the and or but if then else of in on at to for from by with without within into onto over
    under about as is are was were be been being am do does did doing have has had having can could
    shall should will would may might must it its this that these those there here i me my we our us
    you your he she they them their his her which who whom whose what when where why how not no nor so
    than too very also any all each every some such only own same both more most other per via etc
    please pls kindly thanks thank hi hello tell know want need give show explain say says said state
    states stated policy policies many much long get gets got according happen happens go goes going make makes made
    let like able possible just really actually currently still ever exactly regarding concerning mean means
    during while before after until upon among across through throughout against toward towards because since
    whether either neither once again further out off up down above below between few less least already yet
    however therefore thus hence else otherwise ie eg im ive id dont doesnt cant wont isnt arent""".split()
)

# Words that describe the kind of answer wanted rather than a topic ("limit", "deadline", "maximum").
# They count for little when checking whether a passage covers a question, and a question made
# only of these is too vague to answer.
GENERIC_TERMS = frozenset(
    _STEMMER.stemWords(
        """limit limits rule rules process procedure requirement requirements required allowed deadline
        day days time period approval approve approved document documents section clause details
        information maximum minimum amount number date apply applies current new latest company
        employee employees staff guideline guidelines thing things something anything value worth cost
        rate total entitled entitlement often soon take takes""".split()
    )
)
GENERIC_WEIGHT = 0.3

# Words that select a version rather than describe a topic; the version check handles them.
_VERSION_WORDS = frozenset(_STEMMER.stemWords("version versions draft previous old older earlier former superseded prior edition".split()))
_VERSION_MENTION = re.compile(r"\bv(?:ersion)?\.?\s*\d+(?:\.\d+){0,2}\b", re.IGNORECASE)

_TOKEN_RE = re.compile(r"[a-z]+|\d[\d,]*(?:\.\d+)?")


def normalise_ws(text: str) -> str:
    return " ".join(text.split())


def tokenize(text: str) -> list[str]:
    return [t.replace(",", "") if t[0].isdigit() else t for t in _TOKEN_RE.findall(text.lower())]


# Noun / verb pairs the Snowball stemmer leaves apart ("retention" vs "retained"). General English only.
_STEM_EQUIVALENTS = {"retent": "retain", "submiss": "submit", "permiss": "permit", "descript": "describ",
                     "decis": "decid", "payment": "pay", "expiri": "expir", "approv": "approv", "reimburs": "reimburs"}


def stem(token: str) -> str:
    cached = _STEM_CACHE.get(token)
    if cached is None:
        cached = token if token[0].isdigit() else _STEMMER.stemWord(token)
        cached = _STEM_EQUIVALENTS.get(cached, cached)
        _STEM_CACHE[token] = cached
    return cached


def content_terms(text: str) -> list[str]:
    """Stemmed tokens without stopwords (order and duplicates preserved)."""
    return [stem(t) for t in tokenize(text) if t not in STOPWORDS and (len(t) > 1 or t.isdigit())]


def question_terms(question: str) -> list[str]:
    """Topic terms of a question: content terms without version selectors such as 'v2' or 'draft'."""
    cleaned = _VERSION_MENTION.sub(" ", question)
    return [t for t in content_terms(cleaned) if t not in _VERSION_WORDS]


def term_display_map(text: str) -> dict[str, str]:
    """stem -> the word as the user wrote it, for readable 'missing evidence' messages."""
    out: dict[str, str] = {}
    for t in tokenize(text):
        if t not in STOPWORDS and (len(t) > 1 or t.isdigit()):
            out.setdefault(stem(t), t)
    return out


# --------------------------------------------------------------------------- sentences

_ABBREV = re.compile(r"\b(e\.g|i\.e|etc|No|Sec|Rs|vs|cf|approx|incl)\.", re.IGNORECASE)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'“])")
CLAUSE_PREFIX = re.compile(
    r"^\s*(?:(?P<num>\d{1,2}(?:\.\d{1,2}){1,2})\.?|(?P<item>\(?[a-z]\)|[a-z]\.|[ivx]{1,4}\.|\d{1,2}[.)]|[-*•]))\s+"
)


def split_sentences(text: str) -> list[str]:
    """Split policy text into clause-level sentences. Each logical line is a clause boundary."""
    sentences: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        protected = _ABBREV.sub(lambda m: m.group(0).replace(".", "§"), line)
        for part in _SENT_SPLIT.split(protected):
            part = part.replace("§", ".").strip()
            if part:
                sentences.append(part)
    return sentences


def strip_clause_prefix(sentence: str) -> tuple[str | None, str]:
    """'4.2 Claims must ...' -> ('4.2', 'Claims must ...'); list markers are dropped."""
    m = CLAUSE_PREFIX.match(sentence)
    if not m:
        return None, sentence.strip()
    return m.group("num"), sentence[m.end():].strip()


# --------------------------------------------------------------------------- quantities

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "sixty": 60, "ninety": 90,
}
_UNIT_NORMAL = {
    "business day": "business_day", "working day": "business_day", "calendar day": "day", "day": "day",
    "hour": "hour", "week": "week", "month": "month", "year": "year", "night": "night",
    "percent": "percent", "%": "percent",
}
_NUM = r"\d[\d,]*(?:\.\d+)?"
_QTY_RE = re.compile(
    rf"\b(?P<num>{_NUM}|{'|'.join(_NUMBER_WORDS)})\s*(?:\(\s*\d+\s*\)\s*)?"
    r"(?P<unit>business days?|working days?|calendar days?|days?|hours?|weeks?|months?|years?|nights?|percent|%)",
    re.IGNORECASE,
)
_CUR_RE = re.compile(rf"(?P<cur>\bINR|\bUSD|\bEUR|\bGBP|\bRs\.?|₹|\$|€|£)\s?(?P<num>{_NUM})", re.IGNORECASE)
_CUR_NORMAL = {"rs": "INR", "rs.": "INR", "₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str
    raw: str


def extract_quantities(text: str) -> list[Quantity]:
    found: list[Quantity] = []
    for m in _QTY_RE.finditer(text):
        num = m.group("num").lower()
        value = float(_NUMBER_WORDS[num]) if num in _NUMBER_WORDS else float(num.replace(",", ""))
        unit = m.group("unit").lower()
        unit = unit[:-1] if unit.endswith("s") and unit != "%" else unit
        found.append(Quantity(value, _UNIT_NORMAL.get(unit, unit), normalise_ws(m.group(0))))
    for m in _CUR_RE.finditer(text):
        cur = m.group("cur").lower()
        found.append(Quantity(float(m.group("num").replace(",", "")), _CUR_NORMAL.get(cur, cur.upper()), normalise_ws(m.group(0))))
    return found


def numeric_tokens(text: str) -> set[str]:
    """Digits appearing in text, normalised ('15,000' -> '15000', '2.0' -> '2')."""
    out = set()
    for raw in re.findall(_NUM, text):
        value = raw.replace(",", "")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        out.add(value)
    return out


# --------------------------------------------------------------------------- coverage

def weighted_coverage(
    query_terms: Iterable[str],
    idf: Callable[[str], float],
    primary: set[str],
    context: set[str] | None = None,
    context_weight: float = 0.6,
) -> tuple[float, list[str]]:
    """IDF-weighted share of the query terms found in a passage.

    `primary` are the passage's own terms; `context` are terms from its heading / document
    title, which count at a discount. Returns (score in [0, 1], missing terms).
    """
    terms = list(dict.fromkeys(query_terms))
    if not terms:
        return 0.0, []
    context = context or set()
    total = matched = 0.0
    missing: list[str] = []
    for term in terms:
        weight = max(idf(term), 1e-6)
        total += weight
        if term in primary:
            matched += weight
        elif term in context:
            matched += weight * context_weight
        else:
            missing.append(term)
    return (matched / total if total else 0.0), missing


def jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def bm25_idf(n_docs: int, doc_freq: int) -> float:
    return math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
