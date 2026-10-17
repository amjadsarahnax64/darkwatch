"""Context signals found in leak text by code (they feed the LLM and promote hint-only watchlist matches).

Palestinian signals: .ps / gov.ps / edu.ps domains, +970 / +972 phone prefixes, the shekel, West Bank / Gaza and
Palestinian cities. Israel signals are a SEPARATE category (israel_signals), used only for geo classification.
Matching runs on normalized text (core.normalize), so Arabic spelling variants are covered.
"""
import re
from dataclasses import dataclass, field

from core.normalize import normalize_text

# STRONG signals (owner, D-034): a .ps domain (gov.ps / edu.ps included) or a +970 number. Only these may promote a
# hint-only (generic) watchlist name to confirmed. WEAK signals feed the LLM as context only: +972 is also Israel's
# code, the shekel and Jerusalem are also Israeli, 059/056 mobiles and West Bank / Gaza mentions are not proof.
STRONG_PATTERNS = {
    "domain .ps": re.compile(r"(?<![\w-])(?:[\w-]+\.)+ps(?![\w-])"),  # includes gov.ps / edu.ps
    "phone +970": re.compile(r"(?<!\d)(?:\+|00)970[\s-]?\d"),
}
WEAK_PATTERNS = {
    "phone +972": re.compile(r"(?<!\d)(?:\+|00)972[\s-]?\d"),
    "local mobile 059/056": re.compile(r"(?<!\d)05(?:9|6)\d{7}(?!\d)"),
    "shekel": re.compile(r"₪|\bshekels?\b|\bnis\b|شيكل"),
    "west bank": re.compile(r"\bwest bank\b|الضفه الغربيه"),
    "gaza": re.compile(r"\bgaza\b|\bغزه\b|قطاع غزه"),
}
PALESTINE_CITIES = ["ramallah", "رام الله", "nablus", "نابلس", "hebron", "الخليل", "bethlehem", "بيت لحم", "jenin", "جنين",
                    "tulkarm", "طولكرم", "qalqilya", "قلقيليه", "jericho", "اريحا", "rafah", "رفح", "khan yunis", "خان يونس",
                    "jerusalem", "القدس"]
ISRAEL_PATTERNS = {
    "israel": re.compile(r"\bisrael\b|\bisraeli\b|اسرائيل|اسرايل"),
    "tel aviv": re.compile(r"\btel aviv\b|تل ابيب"),
    ".il domain": re.compile(r"(?<![\w-])[\w.-]*\.il(?![\w-])"),
}


@dataclass
class ContextSignals:
    strong_signals: list = field(default_factory=list)  # .ps domain, +970 number
    weak_signals: list = field(default_factory=list)  # +972, shekel, West Bank, Gaza, cities (incl. Jerusalem), 059/056
    israel_signals: list = field(default_factory=list)  # separate category (geo only)

    @property
    def palestine_signals(self):
        return sorted(self.strong_signals + self.weak_signals)


def find_signals(text, extra_cities=()):
    norm = normalize_text(text)
    result = ContextSignals()
    for label, pattern in STRONG_PATTERNS.items():
        if pattern.search(norm):
            result.strong_signals.append(label)
    for label, pattern in WEAK_PATTERNS.items():
        if pattern.search(norm):
            result.weak_signals.append(label)
    for city in [*PALESTINE_CITIES, *(normalize_text(c) for c in extra_cities)]:
        if city and re.search(rf"(?<![\w]){re.escape(normalize_text(city))}(?![\w])", norm):
            result.weak_signals.append(f"city {city}")
    for label, pattern in ISRAEL_PATTERNS.items():
        if pattern.search(norm):
            result.israel_signals.append(label)
    result.strong_signals, result.weak_signals = sorted(set(result.strong_signals)), sorted(set(result.weak_signals))
    return result
