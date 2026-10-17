"""The four fixed reply wordings (Owner decision 7) and their owner approval.

APPROVED_WORDINGS is the reference copy of the wordings the owner chose; config/reply_variants.yaml must contain
exactly these (fail closed otherwise). A real reply additionally needs approved_by_owner: true and an
approved_sha256 that matches the wordings, so a later edit of a word cancels the approval.
"""
import hashlib
import random

import yaml

from core import config

APPROVED_WORDINGS = ("Thanks for sharing.", "Appreciate the share, thanks.", "Nice post, thank you.", "Thanks for the info.")


class VariantsError(RuntimeError):
    """The wordings file is missing, altered, or not approved: no reply may be sent."""


def wordings_hash(variants):
    return hashlib.sha256("\n".join(variants).encode("utf-8")).hexdigest()


def load(path=None):
    data = yaml.safe_load((path or config.REPLY_VARIANTS_FILE).read_text(encoding="utf-8")) or {}
    variants = tuple(data.get("variants") or ())
    if variants != APPROVED_WORDINGS:
        raise VariantsError("config/reply_variants.yaml does not contain exactly the four wordings of decision 7")
    return variants, data


def is_approved(path=None):
    """True only if the owner approved exactly these wordings (needed for a REAL reply, not for the mock)."""
    try:
        variants, data = load(path)
    except (VariantsError, OSError, yaml.YAMLError):
        return False
    return data.get("approved_by_owner") is True and data.get("approved_sha256") == wordings_hash(variants)


def choose(used_on_thread=(), rng=random):
    """A random wording that was not used before on this thread (all four used: still one of them; replies are
    one per thread anyway)."""
    pool = [v for v in APPROVED_WORDINGS if v not in set(used_on_thread)] or list(APPROVED_WORDINGS)
    return rng.choice(pool)
