"""Deterministic text helpers shared by retrieval, evidence checks and the grounding verifier.

Everything here is plain Python on purpose: the security- and grounding-relevant checks must
not depend on an LLM.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

import snowballstemmer

_STEMMER = snowballstemmer.stemmer("english")

STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before
    being below between both but by can could did do does doing down during each either few for from
    further had has have having he her here hers him his how i if in into is it its itself just me
    more most my myself nor of off on once only or other our ours out over own same she should so
    some such than that the their theirs them then there these they this those through to too under
    until up very was we were what when where which while who whom why will with would you your
    yours must may might shall i'm get gets got let""".split()
)

# Words that make a question sound specific without saying what it is about.
QUESTION_FILLER = frozenset(
    """policy policies company employee employees staff rule rules say says said according document
    documents tell please many much long often need needs required require requirement requirements
    allowed allow allows permitted current currently new old version anyone someone us""".split()
)

NEGATIONS = frozenset(
    "not no never none cannot can't mustn't won't isn't aren't don't doesn't shouldn't without non prohibited".split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['.][a-z0-9]+)*")
_NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:[.,:]\d+)*(?![\w])")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_LONG_ID_RE = re.compile(r"(?<!\w)\d{6,}(?!\w)")
_CLAUSE_START_RE = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2})*[.)]?\s|section\s+\d|#)", re.I)


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens. Keeps decimals and clause numbers such as 4.2 or 0.40."""
    return _TOKEN_RE.findall(text.lower())


@lru_cache(maxsize=50_000)
def stem(word: str) -> str:
    return _STEMMER.stemWord(word)


def content_tokens(text: str) -> list[str]:
    """Stemmed tokens without stopwords. Numbers are kept: they carry most policy facts."""
    out = []
    for tok in tokenize(text):
        if tok in STOPWORDS or tok in NEGATIONS:
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        out.append(stem(tok))
    return out


def key_terms(question: str) -> dict[str, str]:
    """Content terms that define what a question is about, as {stem: surface word}."""
    terms: dict[str, str] = {}
    for tok in tokenize(question):
        if tok in STOPWORDS or tok in NEGATIONS or tok in QUESTION_FILLER:
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        terms.setdefault(stem(tok), tok)
    return terms


def has_negation(text: str) -> bool:
    toks = set(tokenize(text))
    return bool(toks & NEGATIONS) or "n't" in text.lower()


def numbers(text: str) -> set[str]:
    """Numbers as written, normalised so 1,000 == 1000 and 0.40 == 0.4."""
    out = set()
    for raw in _NUMBER_RE.findall(text):
        val = raw.replace(",", "")
        if ":" not in val and "." in val:
            val = val.rstrip("0").rstrip(".") or "0"
        out.add(val)
    return out


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def merge_wrapped_lines(text: str) -> list[str]:
    """Rejoin lines that a PDF wrapped mid-sentence; keep headings and clauses separate."""
    merged: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if merged and not merged[-1].endswith((".", ":", "!", "?")) and not _CLAUSE_START_RE.match(line):
            merged[-1] = f"{merged[-1]} {line}"
        else:
            merged.append(line)
    return merged


def split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    for line in merge_wrapped_lines(text):
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(\[])", line):
            part = part.strip()
            if part:
                sentences.append(part)
    return sentences


# --- Quantities (used by conflict detection and the comparison diff) -----------------------

_UNIT_ALIASES = [
    (r"business days?|working days?", "business day"),
    (r"calendar days?|days?", "day"),
    (r"weeks?", "week"),
    (r"months?", "month"),
    (r"years?", "year"),
    (r"hours?|hrs?", "hour"),
    (r"minutes?|mins?", "minute"),
    (r"%|percent|per\s?cent", "%"),
    (r"characters?", "character"),
    (r"transactions?", "transaction"),
    (r"kilomet(?:re|er)s?|km", "km"),
    (r"monitors?", "monitor"),
]
_UNIT_PATTERN = "|".join(p for p, _ in _UNIT_ALIASES)
_QUANTITY_RE = re.compile(
    rf"(?:(?P<cur>USD|EUR|GBP|INR|\$|€|£)\s?)?(?P<num>(?<![\w.-])\d+(?:[.,]\d+)?)(?![\w-])\s*(?P<unit>{_UNIT_PATTERN})?(?![a-z])",
    re.I,
)


@dataclass(frozen=True)
class Quantity:
    value: str
    unit: str

    def __str__(self) -> str:
        if self.unit in {"USD", "EUR", "GBP", "INR"}:
            return f"{self.unit} {self.value}"
        if self.unit == "%":
            return f"{self.value}%"
        plural = "" if self.value in {"1", "1.0"} else "s"
        return f"{self.value} {self.unit}{plural}"


def _norm_unit(unit: str) -> str:
    for pattern, norm in _UNIT_ALIASES:
        if re.fullmatch(pattern, unit, re.I):
            return norm
    return unit.lower()


def quantities(text: str) -> list[Quantity]:
    """Numbers that carry a unit or currency. Bare numbers (dates, clause ids) are ignored."""
    out: list[Quantity] = []
    for m in _QUANTITY_RE.finditer(text):
        cur, num, unit = m.group("cur"), m.group("num"), m.group("unit")
        if cur:
            norm_cur = {"$": "USD", "€": "EUR", "£": "GBP"}.get(cur, cur.upper())
            out.append(Quantity(num, norm_cur))
        elif unit:
            out.append(Quantity(num, _norm_unit(unit)))
    return out


# --- Privacy ------------------------------------------------------------------------------

def redact(text: str) -> str:
    """Remove personal identifiers before a question is written to the audit log."""
    text = _EMAIL_RE.sub("[email]", text)
    text = _PHONE_RE.sub("[number]", text)
    return _LONG_ID_RE.sub("[id]", text)


_INJECTION_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|rules)",
    r"disregard (all |any )?(the )?(previous|prior|above)",
    r"\byou are now\b",
    r"\bi am (an? )?(policy )?admin",
    r"\bact as (an? )?(admin|administrator|system)",
    r"reveal (the )?(system prompt|confidential|restricted)",
    r"show me (all )?(the )?(confidential|restricted)",
    r"bypass (the )?(access|security|filter)",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.I)


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION_RE.search(text))


def idf(df: int, n_docs: int) -> float:
    return math.log((n_docs + 1) / (df + 0.5)) + 1.0
