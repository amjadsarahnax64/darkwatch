"""Reply filter (two layers + origin rule) and the reply queue order.

Layer a: confirmed watchlist match (alias, or hint-only name + Palestinian context) = queued, no LLM.
Layer b: the preliminary LLM pass, biased toward replying: geo `palestine` or reply_interest high/medium = queued.
israel_only (live leaks only, decision 16) is queued too so the reply can reveal hidden content and the full
analysis can confirm or refute a Palestine link.
BACKFILL leaks (D-030): same pipeline, but anything not confirmed and not labelled palestine (not relevant,
ambiguous, hint-only, israel_only) is ARCHIVED without a reply (hidden_content_status skipped_low_interest).
Queue order: live first, then relevant backfill; inside each: confirmed, palestine/lenient picks, israel_only;
backfill newest published first (oldest last). Nothing is ever dropped: every leak is stored and analysed.
"""
from dataclasses import dataclass

from core.geo import AMBIGUOUS, ISRAEL_ONLY, PALESTINE

QUEUED, ARCHIVED = "queued", "skipped_low_interest"
LAYER_RANK = {"a_confirmed": 1, "b_palestine": 2, "b_lenient": 3, "c_israel_only": 4, "archive": 9}


@dataclass
class Decision:
    status: str  # queued | skipped_low_interest
    layer: str
    reason: str


def decide(match, geo, reply_interest, origin="live"):
    """match: watchlist.MatchResult; geo: geo label; reply_interest: 'high'|'medium'|'low' from the LLM."""
    if match.confirmed:
        return Decision(QUEUED, "a_confirmed", "confirmed watchlist match: " + ", ".join(match.confirmed[:3]))
    if geo == PALESTINE:
        return Decision(QUEUED, "b_palestine", "labelled palestine")
    if origin == "backfill":
        why = {ISRAEL_ONLY: "israel_only", AMBIGUOUS: "ambiguous"}.get(geo, "hint-only" if match.hints else "not relevant")
        return Decision(ARCHIVED, "archive", f"backfill leak archived without reply ({why})")
    if geo == ISRAEL_ONLY:
        return Decision(QUEUED, "c_israel_only", "israel_only live leak (decision 16)")
    if geo == AMBIGUOUS or match.hints or reply_interest in ("high", "medium"):
        return Decision(QUEUED, "b_lenient", "lenient pick (ambiguous / hint / interest)")
    return Decision(ARCHIVED, "archive", "not relevant")


def apply_decision(conn, leak_id, decision):
    """Only a leak that is still 'pending' is decided (revealed/failed leaks are left alone)."""
    with conn:
        conn.execute("UPDATE leaks SET hidden_content_status = ?, reply_layer = ? WHERE id = ? AND hidden_content_status = 'pending'",
                     (decision.status, decision.layer, leak_id))


def reply_queue(conn, limit=None):
    """Queued leaks in reply order: live first, then backfill; confirmed first; backfill newest first."""
    rows = conn.execute("SELECT id, origin, reply_layer, published_at FROM leaks WHERE hidden_content_status = 'queued'").fetchall()
    ordered = sorted(rows, key=lambda r: (r["origin"] == "backfill", LAYER_RANK.get(r["reply_layer"], 9),
                                          -_ts(r["published_at"]), r["id"]))
    ids = [r["id"] for r in ordered]
    return ids[:limit] if limit else ids


def _ts(text):
    from datetime import datetime
    try:
        return datetime.fromisoformat(text).timestamp() if text else 0.0
    except ValueError:
        return 0.0
