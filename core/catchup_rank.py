"""D-109: PRIORITY (never exclusion) of the catch-up candidates. A rank is a sort key, smaller = fetched first:
  1. labelled leak threads first (prefix in config.WATCH_LEAK_PREFIXES, e.g. DATABASE / DOCUMENTS);
  2. spam-looking threads LAST inside their class (they are still fetched when slots remain);
  3. more replies first, then more views, then the older account (smaller numeric account id; unknown last);
  4. then the caller's own order (newest start date, higher thread id).
Spam signals only lower the rank: the same normalised title more than once among the candidates, an unlabelled thread with no replies and few views, a "make $400 in 20 minutes" title."""
import re
import unicodedata

from core import config

_MONEY_FAST = re.compile(r"(?:\bmake\b|\bearn\b|\bget\b)\s*\$?\s*\d+|\$\s*\d+.{0,40}\b(?:minutes?|hours?|per\s+day|a\s+day|daily)\b|\b\d+\s*\$.{0,40}\b(?:minutes?|hours?)\b", re.I)


def norm_title(title):
    text = unicodedata.normalize("NFKC", str(title or "")).casefold()
    return re.sub(r"[\W_]+", "", text)


def is_leak_prefix(row):
    return str(getattr(row, "prefix", "") or "").strip().upper() in config.WATCH_LEAK_PREFIXES


def spam_signals(row, duplicated_titles=frozenset()):
    """Names of the spam signals a row shows (empty = none)."""
    out = []
    key = norm_title(getattr(row, "title", ""))
    if key and key in duplicated_titles:
        out.append("duplicate_title")
    if not is_leak_prefix(row):
        if (getattr(row, "replies", None) or 0) == 0 and (getattr(row, "views", None) if getattr(row, "views", None) is not None else 10**9) <= config.WATCH_SPAM_MAX_VIEWS:
            out.append("no_replies_few_views")
        if _MONEY_FAST.search(str(getattr(row, "title", "") or "")):
            out.append("money_title")
    return out


def duplicated(rows):
    """Normalised titles that occur more than once among `rows`."""
    seen, dup = set(), set()
    for r in rows:
        k = norm_title(getattr(r, "title", ""))
        if k:
            (dup if k in seen else seen).add(k)
    return frozenset(dup)


def rank_key(row, dup=frozenset()):
    """Sort key (smaller first): (not leak prefix, spam, -replies, -views, account id (unknown last))."""
    aid = getattr(row, "author_id", None)
    return (0 if is_leak_prefix(row) else 1, 1 if spam_signals(row, dup) else 0, -(getattr(row, "replies", None) or 0), -(getattr(row, "views", None) or 0),
            aid if isinstance(aid, int) else 10**12)
