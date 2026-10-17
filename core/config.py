"""Central constants: kill switches, geo thresholds, ports, pacing defaults."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# The site base URL is ALWAYS the local mock; the real URL lives only in SITE_REAL_BASE_URL.
MOCK_BASE_URL = "http://127.0.0.1:8765"
MOCK_PORT = 8765
SITE_BASE_URL = MOCK_BASE_URL
SITE_REAL_BASE_URL_ENV = "SITE_REAL_BASE_URL"

DASHBOARD_PORT = int(os.environ.get("DASHBOARD_PORT", "8090"))
assert DASHBOARD_PORT not in (8080, 8081), "dashboard must never use the proxy ports"

# Kill switches. Auto-reply is OFF until the pilot gate opens (data/PILOT_GATE_OPEN.flag).
ENABLE_AUTO_REPLY = False
ENABLE_BACKFILL = True
ENABLE_LIVE_MONITOR = True
KILL_SWITCH_FILES = {
    "reply": DATA_DIR / "KILL_REPLY.flag",
    "backfill": DATA_DIR / "KILL_BACKFILL.flag",
    "live": DATA_DIR / "KILL_LIVE.flag",
}

# Geo classification thresholds (F7).
GEO_PALESTINE_MIN_CONFIDENCE = 0.70
GEO_ISRAEL_ONLY_MAX_PALESTINE_CONFIDENCE = 0.30

# Pacing defaults in seconds (F1, decision 18); adjustable here.
READ_DELAY_RANGE = (2, 5)
REPLY_DELAY_RANGE = (5, 15)

# --- LLM access (client only: the proxy on 8080 is started and owned by the owner) ---------------
LLM_PROXY_URL = os.environ.get("LLM_PROXY_URL", "http://127.0.0.1:8080/v1")
# Text model chain, first = primary. Override the order/primary with DARKWATCH_LLM_CHAIN
# (comma separated model names); the default is the original chain of 04_LLM_MODELS.md.
LLM_TEXT_CHAIN_DEFAULT = (
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3-super-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "openai/gpt-oss-20b",
)


def llm_text_chain():
    raw = os.environ.get("DARKWATCH_LLM_CHAIN", "")
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    return names or LLM_TEXT_CHAIN_DEFAULT


LLM_ATTEMPTS_PER_MODEL = 3
LLM_TIMEOUT_S = 120
