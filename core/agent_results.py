"""Consumer rules for the agents' results (CONTRACTS C6). Pure functions over a row (dict / sqlite Row): the pipeline and the dashboard use
these instead of re-deriving the rules."""


def image_is_final(row):
    """generic + (degraded or retryable or reason ocr_truncated / text_analysis_failed) is NOT a final decision; a row without a status is not done."""
    if row["status"] not in ("success", "failed"):
        return False
    reason = (row["reason"] or "") if "reason" in row.keys() else ""
    if row["classification"] == "generic" and (row["degraded"] or row["retryable"] or "ocr_truncated" in reason or "text_analysis_failed" in reason):
        return False
    if row["status"] == "failed" and row["retryable"]:
        return False
    return True


def image_numbers_verified(row):
    """flagged_numbers are UNVERIFIED (not wrong); low / medium text quality makes digits less reliable."""
    flagged = row["flagged_numbers"] if "flagged_numbers" in row.keys() else None
    return not flagged or flagged in ("[]", "null")


def link_is_safe(row):
    """unknown is NOT safe. benign only with a complete Tier2, two providers, an unmodified URL and no manual-review flag. A shortener / redirect-looking URL is NEVER safe (D-067)."""
    from core import link_policy
    if row["final_verdict"] != "benign":
        return False
    if "url" in row.keys() and link_policy.is_shortener_or_redirect(row["url"]):
        return False
    if row["tier2_status"] != "complete" or row["needs_manual_review"]:
        return False
    if not (row["urlscan_verdict"] and row["hybrid_analysis_verdict"]):
        return False
    redactions = row["submitted_redactions"] if "submitted_redactions" in row.keys() else None
    return not redactions or redactions in ("[]", "null")


def manual_review_links(conn):
    """The human queue: darknet links (onion/i2p/loki) and anything flagged needs_manual_review. Never fetched, never benign."""
    return conn.execute("SELECT id, leak_id, url, quarantine_kind, reason FROM leak_links WHERE needs_manual_review = 1 OR id IN (SELECT link_id FROM link_review) ORDER BY id").fetchall()
