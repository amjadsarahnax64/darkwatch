"""Watchlist matching on normalized text (F8).

alias (or canonical name) on token boundaries = CONFIRMED, for confirming entry types only
(company, bank, university, hospital, government, telecom). domain/phone_prefix/currency/keyword/city/
israel_signal entries never confirm; they are context for the LLM. Fuzzy (rapidfuzz >= 85) is a HINT only.
Entries flagged hint_only (generic multi-country names, D-009) match as hints; a hint-only match plus a
STRONG Palestinian signal (.ps domain or +970 number, D-034) counts as confirmed; without it the leak is
logged for review and never auto-replied. Hint-only leaks are never dropped: they stay visible in `hints`.
"""
import json
import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from core.context_signals import ContextSignals, find_signals
from core.normalize import normalize_text

CONFIRMING_TYPES = {"company", "bank", "university", "hospital", "government", "telecom"}
FUZZY_MIN_SCORE = 85
FUZZY_MIN_LENGTH = 5


@dataclass
class MatchResult:
    confirmed: list = field(default_factory=list)  # canonical names
    hints: list = field(default_factory=list)  # canonical names (fuzzy or hint-only)
    weak_hint_only: list = field(default_factory=list)  # generic names matched WITHOUT a strong signal: review, never auto-reply
    context: ContextSignals = field(default_factory=ContextSignals)
    reasons: dict = field(default_factory=dict)  # canonical -> why


def load_entries(conn):
    """Entries from watchlist_terms: dicts with name, aliases, type, hint_only."""
    rows = conn.execute("SELECT canonical, aliases_json, term_type, hint_only FROM watchlist_terms").fetchall()
    return [{"name": r[0], "aliases": json.loads(r[1] or "[]"), "type": r[2], "hint_only": bool(r[3])} for r in rows]


ARABIC_PREFIXES = "وفبلك"  # single-letter clitics (and, so, in/with, to, like) that glue onto the next word


def _exact(term, text):
    if not term:
        return False
    prefix = f"[{ARABIC_PREFIXES}]?" if "\u0600" <= term[0] <= "\u06ff" else ""
    return re.search(rf"(?<![\w]){prefix}{re.escape(term)}(?![\w])", text) is not None


def _fuzzy(term, tokens):
    if len(term) < FUZZY_MIN_LENGTH:
        return False
    width = len(term.split())
    return any(fuzz.ratio(term, " ".join(tokens[i:i + width])) >= FUZZY_MIN_SCORE
               for i in range(max(len(tokens) - width + 1, 0)))


def match(text, entries):
    norm = normalize_text(text)
    tokens = norm.split()
    cities = [e["name"] for e in entries if e.get("type") == "city"]
    context = find_signals(text, cities)
    result = MatchResult(context=context)
    for entry in entries:
        kind = entry.get("type")
        if kind is not None and kind not in CONFIRMING_TYPES:
            continue  # context-only categories never confirm
        name = entry["name"]
        canonical = normalize_text(name)
        aliases = [normalize_text(a) for a in entry.get("aliases", []) if a]
        hint_only = bool(entry.get("hint_only"))
        if any(_exact(a, norm) for a in aliases):
            result.confirmed.append(name)
            result.reasons[name] = "alias match"
        elif _exact(canonical, norm):
            if hint_only and not context.strong_signals:  # only a .ps domain or a +970 number promotes a generic name (D-034)
                result.hints.append(name)
                result.weak_hint_only.append(name)
                result.reasons[name] = "hint-only name (generic), no strong Palestinian signal"
            else:
                result.confirmed.append(name)
                result.reasons[name] = "hint-only name + strong Palestinian signal" if hint_only else "name match"
        elif any(_fuzzy(t, tokens) for t in [canonical, *aliases]):
            result.hints.append(name)
            result.reasons[name] = "fuzzy hint"
    return result
