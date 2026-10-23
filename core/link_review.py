"""D-067: post-worker review of LinkAgent rows. A shortener or redirect-looking URL (core/link_policy.py) can never be benign: its EFFECTIVE verdict is suspicious (malicious stays malicious),
it is stored in `link_review` (the agent's own row is never rewritten: the worker is the only writer of analysis columns) and the leak gets a Needs-attention note. No URL in notes/logs."""
from datetime import datetime, timezone

from core import link_policy

CAP = {"benign": "suspicious", "unknown": "suspicious", "suspicious": "suspicious", "malicious": "malicious", None: "suspicious"}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def effective_verdict(row, review=None):
    """What consumers must use instead of final_verdict: the review's verdict when there is one, else the agent's."""
    if review is not None:
        return review["effective_verdict"]
    return row["final_verdict"]


def process_links(conn, limit=5000):
    """Review every analysed link whose URL is a shortener / redirect and has no up-to-date review. Returns the number of links reviewed. Never raises for content problems."""
    rows = conn.execute("SELECT l.id, l.leak_id, l.url, l.final_verdict, l.analyzed_at FROM leak_links l LEFT JOIN link_review r ON r.link_id = l.id "
                        "WHERE l.status = 'success' AND (r.link_id IS NULL OR COALESCE(r.source_analyzed_at, -1) != COALESCE(l.analyzed_at, -1)) ORDER BY l.id LIMIT ?", (limit,)).fetchall()
    done = 0
    for row in rows:
        reason = link_policy.is_shortener_or_redirect(row["url"])
        if not reason:
            continue
        eff = CAP.get(row["final_verdict"], "suspicious")
        with conn:
            conn.execute("INSERT OR REPLACE INTO link_review (link_id, leak_id, reason, agent_verdict, effective_verdict, needs_manual_review, source_analyzed_at, reviewed_at) VALUES (?,?,?,?,?,1,?,?)",
                         (row["id"], int(row["leak_id"]) if str(row["leak_id"]).isdigit() else None, reason, row["final_verdict"], eff, row["analyzed_at"], _now()))
            if str(row["leak_id"]).isdigit():
                note = f"link {row['id']} is a {reason.replace('_', ' ')}: never benign, manual review"
                conn.execute("UPDATE leaks SET needs_manual_attention = 1, reply_note = CASE WHEN reply_note IS NOT NULL AND reply_note != '' AND instr(reply_note, ?) = 0 "
                             "THEN substr(reply_note || ' | ' || ?, 1, 400) WHEN reply_note IS NULL OR reply_note = '' THEN ? ELSE reply_note END WHERE id = ?", (note, note, note, int(row["leak_id"])))
        done += 1
    return done
