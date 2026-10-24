"""Category normalisation (PROPOSAL, D-092): the model answers `category` as a free string, so the same idea is stored as "data leak", "data_leak", "data_broker_leak"...
`normalize()` maps any raw value to ONE value of CATEGORIES, deterministically. Nothing in the pipeline uses it yet (no data was changed): tools/normalize_categories.py only
PRINTS the mapping for the current database."""
import re

CATEGORIES = ("data_leak", "data_breach", "credentials", "financial_data", "identity_documents", "personal_data", "educational_data", "healthcare_data", "data_broker",
              "service_advertisement", "hidden_content_only", "other")
NON_LEAK = frozenset({"service_advertisement"})        # D-094: a post that is not a leak of data (an ad for a service / tool) never enters the reply queue
_RULES = (          # first match wins; checked on the slug (lower case, words joined by _)
    (r"hidden_content", "hidden_content_only"),
    (r"advert|promo|services?_(offer|for_sale)|selling_(tool|access)|for_sale_tool|tutorial", "service_advertisement"),
    (r"credential|password|combo|stealer|login", "credentials"),
    (r"identity|passport|(^|_)id_(card|document)|kyc", "identity_documents"),
    (r"financ|bank|(^|_)cards?(_|$)|payment|invoice|fintech", "financial_data"),
    (r"educat|school|universit|student", "educational_data"),
    (r"health|medical|patient|hospital", "healthcare_data"),
    (r"broker|(^|_)leads?(_|$)|marketing_list", "data_broker"),
    (r"personal|pii|customer|user_data", "personal_data"),
    (r"breach|hack|compromis", "data_breach"),
    (r"leak|dump|database|data", "data_leak"),
)


def slug(raw):
    return re.sub(r"[^a-z0-9]+", "_", str(raw or "").lower()).strip("_")


def normalize(raw):
    s = slug(raw)
    if not s:
        return "other"
    dataish = re.search(r"leak|breach|dump|database|credential|account|combo|stealer|logs?_|data", s)
    for pattern, value in _RULES:
        if value == "service_advertisement" and dataish:
            continue            # audit M1: "data_leak_advertising_platform", "selling_access_to_database", "leaked_tutorial_accounts" are leaks, never advertisements
        if re.search(pattern, s):
            return value
    return "other"


def is_non_leak(raw):
    return normalize(raw) in NON_LEAK
