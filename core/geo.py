"""Geo classification by fixed thresholds (F7). Deterministic code on the model's numbers; never stops anything."""

PALESTINE_MIN_CONFIDENCE = 0.70  # >= : palestine
ISRAEL_ONLY_MAX_PALESTINE = 0.30  # <= with an Israel signal : israel_only

PALESTINE, ISRAEL_ONLY, AMBIGUOUS, NOT_APPLICABLE = "palestine", "israel_only", "ambiguous", "not_applicable"


def classify_geo(palestine_confidence, israel_signal):
    """palestine: conf >= 0.70 (an Israel signal is kept as context only); israel_only: Israel signal and conf <= 0.30;
    ambiguous: Israel signal and 0.30 < conf < 0.70; no Israel signal and conf < 0.70 = not_applicable."""
    conf = float(palestine_confidence)
    if conf >= PALESTINE_MIN_CONFIDENCE:
        return PALESTINE
    if not israel_signal:
        return NOT_APPLICABLE
    return ISRAEL_ONLY if conf <= ISRAEL_ONLY_MAX_PALESTINE else AMBIGUOUS
