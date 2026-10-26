"""D-109: a thread page that PARSES but looks abnormal. It is not stored and it ends stage 1 of a watch session (a STOP, never a block: no BLOCKED.flag), and an evidence record is saved.
Abnormal = (a) no css/js at all (FetchResult.subresources == 0) although a page of this process already showed assets (fetch.ASSET_BASELINE), or (b) no title.
The first rule is inactive until a page with assets was seen (the local mock has none), so it cannot fire in a fresh process on the first page."""
from core import block_detector, config, fetch


class AbnormalPage(ValueError):
    """The page parsed but is not a normal thread page; the message says why (no_assets / no_title)."""


def reasons(page, data):
    why = []
    sub = getattr(page, "subresources", None)
    if sub == 0 and fetch.ASSET_BASELINE["max"] >= config.ABNORMAL_ASSET_BASELINE_MIN:
        why.append("no_assets")
    if not str(getattr(data, "title", "") or "").strip():
        why.append("no_title")
    return why


def check_thread_page(page, data, *, data_dir=None):
    """Raise AbnormalPage (after saving the evidence) when the page is abnormal; return None otherwise."""
    why = reasons(page, data)
    if not why:
        return
    obs = {"status": getattr(page, "status", None), "url": getattr(page, "url", ""), "final_url": getattr(page, "final_url", ""), "ledger_id": getattr(page, "ledger_id", None),
           "subresources": getattr(page, "subresources", None)}
    try:
        ev = block_detector._safe_explain(getattr(page, "html", "") or "", "abnormal_page", obs)
        ev.update({"reason": "abnormal_page", "rule": "abnormal_page:" + "+".join(why), "part": "page", "kind": "stop_not_block", "asset_baseline": fetch.ASSET_BASELINE["max"]})
        block_detector.write_evidence(ev, getattr(page, "html", ""), data_dir=data_dir)
    except Exception:  # noqa: BLE001 - the evidence is a convenience; the stop below must happen anyway
        pass
    raise AbnormalPage("+".join(why))
