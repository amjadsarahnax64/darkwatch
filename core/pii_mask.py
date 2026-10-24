"""Masking of real personal data in TEXT SHOWN to the owner or EXPORTED (D-094, D-097): e-mails, phone numbers, card numbers, IBANs, passwords (a column named password in a CSV / SQL-dump
block, the field right after an e-mail in a delimited row, "password: x" pairs), dates of birth (a column named dob / birthday, and date-only values in a row that holds an e-mail), IPv4 /
IPv6 addresses and long hex hashes. The raw text stays untouched in the database; only the display / export copy is masked. Default ON; the dashboard shows raw only with ?raw=1 (or
DARKWATCH_MASK_PII=0). Idempotent: a masked text masks to itself. Pure functions.
KNOWN LIMITS: heuristic; free-text person names and addresses are NOT masked; an unusual layout can slip through; digit runs of 9 or more (ids included) are masked as phone-like."""
import os
import re

_SENSITIVE_COL = re.compile(r"(?:^|_)(?:\w*pass\w*|pwd|pw|secret|dob|bday|birth\w*|date_of_birth|year_of_birth|كلمة_المرور|كلمة_السر|تاريخ_الميلاد)(?:_|$)", re.I)
_EMAIL_RE = r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}"      # lookbehind + bounded parts: linear on hostile input (a 600 KB run of "a" must not cost seconds)
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-])[\w.+-]*@([\w-])[\w-]*((?:\.[\w-]+)+)")
_FIELD = r"(?:\"[^\"\n]{0,200}\"(?![ \t]*:)|'[^'\n]{0,200}'(?![ \t]*:)|(?!\*\*\*)(?>[^,;:|\s<>\"']+)(?!['\"]?[ \t]*:))"
_AFTER_EMAIL = re.compile(rf"(?P<e>{_EMAIL_RE})(?P<d>['\"][,;]['\"]?|[,;]|['\"]?[,;][ \t]{{1,3}}['\"]|['\"]?[ \t]{{0,3}}[:|][ \t]{{0,3}}['\"]?|\t+)(?P<f>{_FIELD})")      # "user@x.com,Secret1#," / SQL 'a@b.com','pw' / "a@b.com : pw" / tab: the field after the e-mail is a credential
_AFTER_EMAIL_LINE = re.compile(rf"(?m)^(?P<p>[ \t]*{_EMAIL_RE}[ \t]+)(?!\*\*\*)(?P<f>\S{{1,100}})[ \t]*$")      # a line that is just "email<space>token"
_DOB_WORDS = re.compile(r"(?i)\b(d\.?o\.?b\.?|date[ _]of[ _]birth|birth[ _]?date|birthday|born(?: on)?|تاريخ الميلاد)(\s*[:=-]?\s*)")
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE_ANY = re.compile(rf"(?i)(?<![\d:])(?:\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}|\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{4}}|\d{{1,2}}(?:st|nd|rd|th)?[ -]{_MONTH}[ ,-]+\d{{4}}|{_MONTH}[ ]\d{{1,2}}(?:st|nd|rd|th)?,?[ ]\d{{4}})(?![\d]|[ T]\d{{1,2}}:\d{{2}})")
_DATE_ONLY = re.compile(r"(?<![\d:])(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})(?![\d]|[ T]\d{1,2}:\d{2})")
_CARD = re.compile(r"(?<![\d*])(?:\d[ -]?){12,18}\d(?![\d*])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{3,5}){3,8}\b")
_AFTER_DOB = re.compile(r"(?<=\x01)" + _DATE_ANY.pattern[4:], re.I)
_PASSWORD = re.compile(r"(?i)(?<![\w])(?P<k>[\"']?(?:(?:user|login|account)_?)?(?:pass(?:word|wd|code|phrase|wort)?|pwd|pw|secret|api[_-]?key|token|كلمة\s*(?:المرور|السر))[\"']?)(?P<s>[ \t]*[:=][ \t]*)(?!\*\*\*)(?:\"[^\"\n]{0,200}\"|'[^'\n]{0,200}'|\S+)")
_HASH = re.compile(r"\b[a-fA-F0-9]{32,64}\b")
_IPV4 = re.compile(r"(?<![\w.])(?<!v)(?<!version )(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![\w:])")
_DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?Z?)?|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b|\b\d{1,2}:\d{2}(?::\d{2})\b")
_PHONE = re.compile(r"(?<![\d*])(\+?\d[\d ()./-]{7,40}\d)(?![\d*])")       # digit boundaries only: a number glued to a file name (9990001111_2019.png) is still a phone number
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
    name = re.sub(r"[^\w]+", "_", text.strip().strip('"\'` ').lower()).strip("_")
    return name if len(name) <= 30 else ""            # a sentence is not a column name


def _mask_columns(text):
    """A line that names a password / dob / birthday column opens a block: the same columns of the following delimited rows are masked (up to 3 non-matching lines in between)."""
    out, ctx, gap = [], None, 0
    for line in text.split("\n"):
        header = None
        for delim in _DELIMS:
            if delim in line:
                spans = split_fields(line, delim)
                cols = [i for i, (a, b) in enumerate(spans) if _SENSITIVE_COL.match(_field_name(line[a:b]))]
                if cols and len(spans) >= 2:
                    header = (delim, cols)
                    break
        if header:
            ctx, gap = header, 0
            out.append(line)
            continue
        if ctx and ctx[0] in line:
            spans = split_fields(line, ctx[0])
            if len(spans) >= 2:
                pieces, last = [], 0
                for i, (a, b) in enumerate(spans):
                    pieces.append(line[last:a])
                    field = line[a:b]
                    pieces.append("***" if i in ctx[1] and field.strip().strip('"') and field.strip().strip('"') not in ("***", "****-**-**") else field)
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
    return "\n".join(_DATE_ANY.sub("****-**-**", line) if "@" in line and (re.search(_EMAIL_RE, line) or re.search(r"\w\*\*\*@", line)) else line for line in text.split("\n"))


def mask(text):
    """The text with personal data masked. Non-strings are returned unchanged."""
    if not isinstance(text, str) or not text:
        return text
    out = _mask_columns(text.replace("\x00", ""))          # the placeholder below uses NUL: a NUL in the input must not collide with it
    out = _AFTER_EMAIL.sub(lambda m: f"{m.group('e')}{m.group('d')}***", out)
    out = _AFTER_EMAIL_LINE.sub(lambda m: f"{m.group('p')}***", out)
    out = _DOB_WORDS.sub(lambda m: m.group(0) + "\x01", out)
    out = _AFTER_DOB.sub("****-**-**", out)
    out = out.replace("\x01", "")
    out = _mask_line_dates(out)
    out = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}***{m.group(3)}", out)
    out = _PASSWORD.sub(lambda m: f"{m.group('k')}{m.group('s')}***", out)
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
