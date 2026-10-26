"""D-107 ANALYSIS-ONLY mode: `tools/run_analysis.py --analysis-only` may analyse the leaks that are already stored (local text models on loopback proxies) while BLOCKED.flag exists.
The exemption is deliberately narrow:
  * it ignores ONLY BLOCKED.flag, and ONLY at the two places where leak text goes to the local models (core/llm_client._interrupt and the batch loops of core/leak_analyzer) through
    block_detector.guard_analysis_flags; every other guard (fetch_page, images, login, replies, the scheduler) still calls guard_all_flags and still refuses BLOCKED.flag;
  * any KILL_*.flag still stops it;
  * while it is on, every code path that can reach the site refuses (site_guard.check_url_allowed, fetch.fetch_page, fetch.fetch_image_bytes, the POST helper): `refuse_site()` raises.
The switch is process-local, off by default, and only the analysis CLI turns it on."""
_ON = False


class AnalysisOnlyRefused(RuntimeError):
    """A site path was reached while analysis-only mode is on."""


def enable():
    global _ON
    _ON = True


def disable():
    global _ON
    _ON = False


def is_on():
    return _ON


def refuse_site(what="a site request"):
    if _ON:
        raise AnalysisOnlyRefused(f"analysis-only mode: {what} is refused (no code path may reach the site while BLOCKED.flag is ignored)")
