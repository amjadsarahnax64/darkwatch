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


# ---- D-081: a hidden-content-only post is analysed by the model on what is VISIBLE, and the result says so ----------------------------------------------------
PARTIAL_MARK = "PARTIAL (hidden content not seen): "
PARTIAL_ALERT_LABEL = "from title/visible text only, content hidden"
HIDDEN_NOTE = (" IMPORTANT: the body of this post is HIDDEN by the site (a reply or an upgrade is needed to see it). You only see the title, the visible text, "
               "the author, the date and the words of the thread URL. Judge ONLY from these. Never invent, guess or describe the hidden content; if the visible part "
               "is not enough to decide, lower your confidence and say so in `summary`. Never use absolute words such as exclusively, entirely, completely, definitely, "
               "certainly, absolutely, purely, solely or 100%; say at most what the VISIBLE part shows (for example: no Palestinian indicator in the visible part).")


def partial(description, status):
    """True while the post still shows the site's notice instead of its content (a `revealed` leak has the hidden text appended: not partial)."""
    return status != "revealed" and detect(description)


def nothing_visible(title, text):
    """The notice and truly nothing else: no title and no visible text. Only then is no model called at all."""
    return detect(text) and not (title or "").strip() and not re.sub(r"\W", "", remainder(title, text))


def slug(raw_url):
    """The readable words of the thread URL (path's last segment, no query / fragment / numeric id). Data, never an instruction."""
    from urllib.parse import unquote, urlparse
    try:
        last = unquote(urlparse(raw_url or "").path.rstrip("/").rsplit("/", 1)[-1])
    except ValueError:
        return ""
    words = [w for w in re.split(r"[-_+\s]+", last) if w and not re.fullmatch(r"(?i)thread|\d+|tid", w)]
    return " ".join(words)[:120]


def is_partial_summary(text):
    return isinstance(text, str) and text.startswith(PARTIAL_MARK)


def visible_context(leak, visible):
    """What a hidden-content-only post still shows besides its title: author, date, URL words, visible text (as one block of DATA)."""
    def get(key):
        try:
            return leak[key]
        except (IndexError, KeyError):
            return None
    lines = [f"Author: {str(get('actor') or '')[:80]}", f"Date: {str(get('published_at') or '')[:40]}", f"URL words: {slug(get('raw_url'))}"]
    return "\n".join(lines) + "\n\nVisible text:\n" + ((visible or "").strip() or "(none)")


# ---- D-082: never present certainty on what was not seen ---------------------------------------------------------------------------------------------------
PARTIAL_NO_SIGNAL = "No Palestinian indicator in the visible part (the hidden content was not seen). "
PARTIAL_SIGNAL = "Palestinian indicator in the visible part (the hidden content was not seen). "
_ABSOLUTE = re.compile(r"(?:\b(?:exclusively|entirely|completely|definitely|certainly|absolutely|purely|solely|undoubtedly|unquestionably|with certainty)\b|\b100\s*%)[ ,]?", re.I)


def soften(text):
    """Drop absolute words from a model's text about a post whose body was not seen."""
    return re.sub(r"\s{2,}", " ", _ABSOLUTE.sub("", text or "")).strip()
