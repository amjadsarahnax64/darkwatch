"""Arabic/English text normalization applied to BOTH leak text and watchlist terms (F8)."""
import re
import unicodedata

_DIACRITICS = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭـ]")  # marks + tatweel
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي"})


def normalize_text(text):
    """alef variants -> ا, ة -> ه, ى -> ي, strip diacritics, lowercase, collapse whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    text = _DIACRITICS.sub("", text).translate(_ALEF).lower()
    return re.sub(r"\s+", " ", text).strip()
