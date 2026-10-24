"""Masking of real personal data in TEXT SHOWN to the owner or EXPORTED (D-094): e-mails, phone numbers, card numbers, IBANs, "password: x" pairs, e-mail:password rows and long hex
hashes. The raw text stays untouched in the database; only the display / export copy is masked. Default ON; the dashboard shows raw only with ?raw=1 (or DARKWATCH_MASK_PII=0).
Idempotent: a masked text masks to itself. Pure functions."""
import os
import re

_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-])[\w.+-]*@([\w-])[\w-]*((?:\.[\w-]+)+)")
_CARD = re.compile(r"(?<![\d*])(?:\d[ -]?){12,18}\d(?![\d*])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{3,5}){3,8}\b")
_PASSWORD = re.compile(r"(?i)\b(pass(?:word|wd)?|pwd|secret|api[_-]?key|token)(\s*[:=]\s*)(?!\*\*\*)\S+")
_PAIR = re.compile(r"(?<![\w*/])((?:[\w.+-]+@[\w.-]+|[A-Za-z0-9_.-]{3,}))([:;|])(?!//)(?!\*\*\*)([^\s:;|<>\"']{4,})(?![\w*]*://)")
_HASH = re.compile(r"\b[a-fA-F0-9]{32,64}\b")
_DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?Z?)?|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b")
_PHONE = re.compile(r"(?<![\w*])(\+?\d[\d ()./-]{7,}\d)(?![\w*])")


def _luhn(digits):
    total, flip = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if flip:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        flip = not flip
    return total % 10 == 0


def _card(match):
    digits = re.sub(r"\D", "", match.group(0))
    if 13 <= len(digits) <= 19 and _luhn(digits):          # only numbers that pass the Luhn check are cards: ids, dates and counters are left alone
        return "**** **** **** " + digits[-4:]
    return match.group(0)


def _phone(match):
    digits = re.sub(r"\D", "", match.group(1))
    if len(digits) < 9:                                  # short counters, versions and ids are not phone numbers (a longer run of digit groups is masked as a whole)
        return match.group(0)
    return ("+" if match.group(1).strip().startswith("+") else "") + "***" + digits[-2:]


def mask(text):
    """The text with personal data masked. Non-strings are returned unchanged."""
    if not isinstance(text, str) or not text:
        return text
    out = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}***{m.group(3)}", text)
    out = _PASSWORD.sub(lambda m: f"{m.group(1)}{m.group(2)}***", out)
    out = _PAIR.sub(lambda m: f"{m.group(1)}{m.group(2)}***", out)
    out = _IBAN.sub("IBAN-***", out)
    out = _CARD.sub(_card, out)
    out = _HASH.sub(lambda m: m.group(0)[:4] + "***", out)
    kept = []                                            # dates and date-times are set aside so that no digits next to them are read as one phone number
    out = _DATE.sub(lambda m: kept.append(m.group(0)) or f"\x00{len(kept) - 1}\x00", out)
    out = _PHONE.sub(_phone, out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)
    return out


def enabled(raw_requested=False):
    """Masking is ON unless the owner asked for the raw view (?raw=1) or set DARKWATCH_MASK_PII=0."""
    return not raw_requested and os.environ.get("DARKWATCH_MASK_PII", "1").strip() != "0"
