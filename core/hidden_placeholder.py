"""The real site's hidden-content PLACEHOLDER, recognised by its TEXT (D-077). Seen on the real site in the first pilot (leak 3):

    Hidden Content
    You must reply to this thread to view this content or upgrade your account.
    Note: Upgrade your account to see all hidden content on every post without replying.

Case-insensitive; any whitespace / line breaks (and a stray "/" or "|" between the parts) are tolerated. The placeholder is NOT content: it is stripped before a text
goes to a model, and a post that is nothing but the placeholder (plus a title) is not sent to a model at all (core/leak_analyzer.py). Pure functions, no I/O."""
import re

MIN_REAL_CONTENT_CHARS = 80      # letters / digits left after the placeholder and the title are removed; fewer = "nothing to analyse"
_SEP = r"[\s/|]*"


def _words(phrase):
    return r"\s+".join(re.escape(w) for w in phrase.split())


_HEAD = _words("hidden content")
_MUST = _words("you must reply to this thread to view this content")
_UPGRADE_TAIL = _words("or upgrade your account")
_NOTE = r"(?:note\s*:\s*)?" + _words("upgrade your account to see all hidden content on every post without replying")

# longest forms first, so the heading and the note go away together with the sentence
_STRIP = [re.compile(p, re.I | re.S) for p in (
    r"(?:" + _HEAD + _SEP + r")?" + _MUST + r"(?:\s+" + _UPGRADE_TAIL + r")?\s*[.!]?",
    _NOTE + r"\s*[.!]?",
)]
_DETECT = [re.compile(_MUST, re.I | re.S), re.compile(_NOTE, re.I | re.S),
           re.compile(_HEAD + _SEP + _words("you must reply"), re.I | re.S),
           re.compile(_HEAD + r".{0,200}?" + _words("upgrade your account"), re.I | re.S)]


def detect(text):
    """True when the text carries the site's hidden-content placeholder (any of its parts)."""
    if not isinstance(text, str) or not text:
        return False
    return any(p.search(text) for p in _DETECT)


def strip(text):
    """The text without the placeholder (unchanged when there is none)."""
    if not isinstance(text, str) or not detect(text):
        return text
    for pattern in _STRIP:
        text = pattern.sub(" ", text)
    return re.sub(r"[ \t]*\n[ \t\n]*", "\n", re.sub(r"[ \t]{2,}", " ", text)).strip()


def remainder(title, text):
    """What is left of the post after the placeholder and every line that only repeats the title."""
    stripped = strip(text or "") or ""
    t = re.sub(r"\W+", " ", (title or "").lower()).strip()
    lines = [ln for ln in stripped.splitlines() if ln.strip() and re.sub(r"\W+", " ", ln.lower()).strip() != t]
    return "\n".join(lines)


def only_placeholder(title, text):
    """True when the post is the placeholder and (almost) nothing else: nothing to analyse, the model must not be asked."""
    if not detect(text):
        return False
    return len(re.sub(r"\W", "", remainder(title, text))) < MIN_REAL_CONTENT_CHARS
