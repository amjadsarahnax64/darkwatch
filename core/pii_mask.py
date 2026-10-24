"""Masking of real personal data in TEXT SHOWN to the owner or EXPORTED (D-094, D-097): e-mails, phone numbers, card numbers, IBANs, passwords (a column named password in a CSV / SQL-dump
block, the field right after an e-mail in a delimited row, "password: x" pairs), dates of birth (a column named dob / birthday, and date-only values in a row that holds an e-mail), IPv4 /
IPv6 addresses and long hex hashes. The raw text stays untouched in the database; only the display / export copy is masked. Default ON; the dashboard shows raw only with ?raw=1 (or
DARKWATCH_MASK_PII=0). Idempotent: a masked text masks to itself. Pure functions.
KNOWN LIMITS: heuristic; free-text person names and addresses are NOT masked; an unusual layout can slip through; digit runs of 9 or more (ids included) are masked as phone-like."""
import os
import re

_SENSITIVE_COL = re.compile(r"^(?:pass(?:word|wd|phrase)?|pwd|secret|dob|birth(?:day|date)?|date_?of_?birth|birth_?date)$", re.I)
_EMAIL_RE = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-])[\w.+-]*@([\w-])[\w-]*((?:\.[\w-]+)+)")
_AFTER_EMAIL = re.compile(rf"(?P<e>{_EMAIL_RE})(?P<d>[,;:|])(?!\*\*\*)(?P<f>[^,;:|\s<>\"']+)")      # "user@x.com,Secret1#," -> the field after the e-mail is a credential
_DATE_ONLY = re.compile(r"(?<![\d:])(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})(?![\d]|[ T]\d{1,2}:\d{2})")
_CARD = re.compile(r"(?<![\d*])(?:\d[ -]?){12,18}\d(?![\d*])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{3,5}){3,8}\b")
_PASSWORD = re.compile(r"(?i)\b(pass(?:word|wd)?|pwd|secret|api[_-]?key|token)(\s*[:=]\s*)(?!\*\*\*)\S+")
_HASH = re.compile(r"\b[a-fA-F0-9]{32,64}\b")
_IPV4 = re.compile(r"(?<![\w.])(?<!v)(?<!version )(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![\w:])")
_DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?Z?)?|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b|\b\d{1,2}:\d{2}(?::\d{2})\b")
_PHONE = re.compile(r"(?<![\d*])(\+?\d[\d ()./-]{7,}\d)(?![\d*])")       # digit boundaries only: a number glued to a file name (9990001111_2019.png) is still a phone number
_DELIMS = (",", ";", "|", "\t")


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


def _ipv6(match):
    text = match.group(0)
    groups = [g for g in text.split(":")]
    hexy = any(re.search(r"[a-fA-F]", g) for g in groups)
    if "::" in text and len(text) >= 3 and (hexy or len([g for g in groups if g]) >= 2 or text.count(":") >= 2) and not re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", text):
        return "[ip]"
    if len(groups) == 8 or (len(groups) >= 4 and hexy):  # a real address, never a clock time like 10:55:19
        return "[ip]"
    return text


def split_fields(line, delim):
    """[(start, end)] spans of the fields of a delimited line; a quoted field may contain the delimiter. An unbalanced quote swallows the rest of the line."""
    spans, start, quoted = [], 0, False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == delim and not quoted:
            spans.append((start, i))
            start = i + 1
    spans.append((start, len(line)))
    return spans


def _field_name(text):
    return text.strip().strip('"\'` ').replace(" ", "_")


def _mask_columns(text):
    """A line that names a password / dob / birthday column opens a block: the same columns of the following delimited rows are masked (up to 3 non-matching lines in between)."""
    out, ctx, gap = [], None, 0
    for line in text.split("\n"):
        header = None
        for delim in _DELIMS:
            if delim in line:
                spans = split_fields(line, delim)
                cols = [i for i, (a, b) in enumerate(spans) if _SENSITIVE_COL.match(_field_name(line[a:b]))]
                if cols and len(spans) >= 3:
                    header = (delim, cols)
                    break
        if header:
            ctx, gap = header, 0
            out.append(line)
            continue
        if ctx and ctx[0] in line:
            spans = split_fields(line, ctx[0])
            if len(spans) >= 3:
                pieces, last = [], 0
                for i, (a, b) in enumerate(spans):
                    pieces.append(line[last:a])
                    field = line[a:b]
                    pieces.append("***" if i in ctx[1] and field.strip().strip('"') and field.strip().strip('"') != "***" else field)
                    last = b
                pieces.append(line[last:])
                out.append("".join(pieces))
                gap = 0
                continue
        if ctx:
            gap += 1
            if gap > 3 or not line.strip():
                ctx = None
        out.append(line)
    return "\n".join(out)


def _mask_line_dates(text):
    """Date-only values (a date of birth) in a row that also holds an e-mail; timestamps, versions and dates elsewhere are kept."""
    return "\n".join(_DATE_ONLY.sub("****-**-**", line) if re.search(_EMAIL_RE, line) or re.search(r"\w\*\*\*@", line) else line for line in text.split("\n"))


def mask(text):
    """The text with personal data masked. Non-strings are returned unchanged."""
    if not isinstance(text, str) or not text:
        return text
    out = _mask_columns(text)
    out = _AFTER_EMAIL.sub(lambda m: f"{m.group('e')}{m.group('d')}***", out)
    out = _mask_line_dates(out)
    out = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}***{m.group(3)}", out)
    out = _PASSWORD.sub(lambda m: f"{m.group(1)}{m.group(2)}***", out)
    out = _IBAN.sub("IBAN-***", out)
    out = _CARD.sub(_card, out)
    out = _HASH.sub(lambda m: m.group(0)[:4] + "***", out)
    out = _IPV4.sub("[ip]", out)
    out = _IPV6.sub(_ipv6, out)
    kept = []                                            # dates and date-times are set aside so that no digits next to them are read as one phone number
    out = _DATE.sub(lambda m: kept.append(m.group(0)) or f"\x00{len(kept) - 1}\x00", out)
    out = _PHONE.sub(_phone, out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)
    return out


def enabled(raw_requested=False):
    """Masking is ON unless the owner asked for the raw view (?raw=1) or set DARKWATCH_MASK_PII=0."""
    return not raw_requested and os.environ.get("DARKWATCH_MASK_PII", "1").strip() != "0"
