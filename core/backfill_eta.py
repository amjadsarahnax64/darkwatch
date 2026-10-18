"""Backfill progress and ETA, always computed from the page count READ FROM THE SITE on the last list page (checkpoint
backfill_total_pages), never from a constant. The forum grows, so the estimate moves every time a page is read."""
from core import checkpoints, config

LIVE_READS_PER_DAY_ESTIMATE = 150  # idle live cycles (about 48 a day) plus a few new threads: kept free of the backfill share


def estimate(conn):
    """Dict with total_pages (as last seen), last_page, remaining_pages, reads_per_page, pages_per_day, eta_days, seen_at.
    eta_days is None while no list page has been read yet."""
    total = checkpoints.get(conn, "backfill_total_pages")
    last = int(checkpoints.get(conn, "backfill_list_last_page", 0) or 0)
    per_page = int(checkpoints.get(conn, "backfill_threads_per_page", 20) or 20)
    seen_at = conn.execute("SELECT updated_at FROM checkpoints WHERE key = 'backfill_total_pages'").fetchone()
    reads_per_page = 1 + per_page  # one list page + (worst case) one request per thread of it
    per_day = max(1, min(config.READ_MAX_PER_DAY - LIVE_READS_PER_DAY_ESTIMATE, 24 * (config.READ_MAX_PER_HOUR - config.BACKFILL_HOURLY_RESERVE)))
    pages_per_day = per_day / reads_per_page
    if total is None:
        return {"total_pages": None, "last_page": last, "remaining_pages": None, "reads_per_page": reads_per_page,
                "pages_per_day": round(pages_per_day, 1), "eta_days": None, "seen_at": None}
    total = int(total)
    remaining = max(0, total - last)
    return {"total_pages": total, "last_page": last, "remaining_pages": remaining, "reads_per_page": reads_per_page,
            "pages_per_day": round(pages_per_day, 1), "eta_days": round(remaining / pages_per_day, 1), "seen_at": seen_at[0] if seen_at else None}


def describe(info):
    if info["total_pages"] is None:
        return "no list page read yet: the page count (and so the ETA) is read from the site at the start of the first run"
    return (f"page {info['last_page']} of {info['total_pages']} (page count as read from the site at {info['seen_at']}); "
            f"{info['remaining_pages']} left, about {info['eta_days']} day(s) at ~{info['pages_per_day']} pages/day "
            f"({info['reads_per_page']} reads per page within the budget; recomputed on every run)")
