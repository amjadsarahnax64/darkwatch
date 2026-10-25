"""Forum date parsing. The site shows: `dd-mm-yy, hh:mm AM/PM` (absolute, owner-confirmed format),
`Today, hh:mm AM/PM`, `Yesterday, hh:mm AM/PM` and relative `N minutes/hours/days ago`.
Times are naive (the site's own clock; the time zone is not shown on the page)."""
import re
from datetime import datetime, timedelta

ABSOLUTE = re.compile(r"(\d{1,2})-(\d{1,2})-(\d{2,4}),?\s+(\d{1,2}):(\d{2})\s*([AaPp][Mm])")
DAY_WORD = re.compile(r"(today|yesterday),?\s+(\d{1,2}):(\d{2})\s*([AaPp][Mm])", re.I)
DAY_ONLY = re.compile(r"^\s*(today|yesterday)\s*$", re.I)       # D-104: the bare words (no time) also occur; midnight of that day is enough for a window of days
RELATIVE = re.compile(r"(\d+|an?|less than a)\s+(second|minute|hour|day|week)s?\s+ago", re.I)
UNITS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400}


def _to_24h(hour, minute, meridiem):
    if not 1 <= int(hour) <= 12:
        raise ValueError("hour out of range for a 12-hour clock")
    hour = int(hour) % 12 + (12 if meridiem.lower() == "pm" else 0)
    return hour, int(minute)


def parse_forum_datetime(text, now=None):
    """Return a naive datetime, or None when the text is not a recognised date (never raises)."""
    if not text:
        return None
    now = now or datetime.now()
    text = " ".join(str(text).split())
    try:
        m = ABSOLUTE.search(text)
        if m:
            day, month, year, hh, mm, ap = m.groups()
            year = int(year)
            year += 2000 if year < 100 else 0
            if not 1990 <= year <= 2100:
                return None                      # '24-10-126' and similar garbage: unreadable (counted), not year 126
            hour, minute = _to_24h(hh, mm, ap)
            return datetime(year, int(month), int(day), hour, minute)
        m = DAY_WORD.search(text)
        if m:
            word, hh, mm, ap = m.groups()
            hour, minute = _to_24h(hh, mm, ap)
            base = now - timedelta(days=1 if word.lower() == "yesterday" else 0)
            return base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        m = DAY_ONLY.search(text)
        if m:
            base = now - timedelta(days=1 if m.group(1).lower() == "yesterday" else 0)
            return base.replace(hour=0, minute=0, second=0, microsecond=0)
        m = RELATIVE.search(text)
        if m:
            amount, unit = m.groups()
            n = 1 if amount.lower() in ("a", "an") else 0 if amount.lower().startswith("less") else int(amount)
            return (now - timedelta(seconds=n * UNITS[unit.lower()])).replace(microsecond=0)
    except (ValueError, OverflowError):
        return None
    return None
