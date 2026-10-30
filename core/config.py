"""Central constants: kill switches, geo thresholds, ports, pacing defaults."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DARKWATCH_DATA_DIR") or ROOT / "data")  # tests point this at a temp dir: they never touch the real data/

# The site base URL is ALWAYS the local mock; the real URL lives only in SITE_REAL_BASE_URL.
MOCK_BASE_URL = "http://127.0.0.1:8765"
MOCK_PORT = 8765
SITE_BASE_URL = MOCK_BASE_URL
SITE_REAL_BASE_URL_ENV = "SITE_REAL_BASE_URL"

DASHBOARD_PORT = int(os.environ.get("DASHBOARD_PORT", "8090"))
if DASHBOARD_PORT in (8080, 8081):  # an explicit raise: `python -O` strips asserts (L3-10)
    raise RuntimeError("dashboard must never use the proxy ports")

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
# Known text models in the ORIGINAL chain order of 04_LLM_MODELS.md (ultra, super, lightning, gpt-oss),
# plus the vl model (probe/compare candidate only, never part of the chain).
LLM_KNOWN_MODELS = (
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3-super-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "openai/gpt-oss-20b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
)
# ACTIVE chain, first = primary (owner decision 2026-10-17, D-015: only models that answered 200 in the
# owner's live test). Every other known model is STANDBY: re-enable it, or change order/primary,
# with env DARKWATCH_LLM_CHAIN (comma separated, no code change).
# D-064 (owner, 2026-10-23, amends D-015/D-017): the active chain AND the sensitive allow-list are these four, in this order; the primary is
# first. A label produced by any other model is DEGRADED (needs_reanalysis) until the primary re-confirms it.
LLM_PRIMARY = "nvidia/nemotron-3-super-120b-a12b"
LLM_ACTIVE_CHAIN_DEFAULT = (
    LLM_PRIMARY,
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "openai/gpt-oss-20b",
)


def llm_text_chain():
    """The active chain: env DARKWATCH_LLM_CHAIN if set, else the default active chain."""
    raw = os.environ.get("DARKWATCH_LLM_CHAIN", "")
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    return names or LLM_ACTIVE_CHAIN_DEFAULT


def llm_primary():
    """The first model of the active chain: its labels are the reference; anything else is degraded (D-064)."""
    return llm_text_chain()[0]


def llm_standby_models():
    """Known models that are not in the active chain (disabled until re-enabled by config/env)."""
    active = set(llm_text_chain())
    return tuple(m for m in LLM_KNOWN_MODELS if m not in active)


# D-017 (owner): REAL leak text may go ONLY to models on this allow-list. Others (e.g. gpt-oss-20b) get
# synthetic / non-sensitive text only. Override with DARKWATCH_LLM_SENSITIVE_ALLOW (comma separated).
LLM_SENSITIVE_ALLOWLIST_DEFAULT = LLM_ACTIVE_CHAIN_DEFAULT      # D-064: exact names, same order as the chain


def llm_sensitive_allowlist():
    raw = os.environ.get("DARKWATCH_LLM_SENSITIVE_ALLOW", "")
    if raw.strip().lower() in ("none", "-"):      # explicit EMPTY list = no model may ever see real leak text (refuse), like the vision allow-list
        return ()
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    return names or LLM_SENSITIVE_ALLOWLIST_DEFAULT


LLM_ATTEMPTS_PER_MODEL = 3
LLM_TIMEOUT_S = 120
LLM_TOTAL_DEADLINE_S = 300  # hard limit for ONE call_llm (all attempts and models together)

# --- kill switches (constants above + flag files) -----------------------------------------------
def is_killed(name):
    """True if the kill-switch flag file for 'reply' | 'backfill' | 'live' exists."""
    return KILL_SWITCH_FILES[name].exists()


def reply_allowed(data_dir=None):
    """Auto-reply runs only if the switch is on and not killed. The switch is the signed data/REPLY_ON.flag that only
    tools/open_pilot_gate.py writes (L6-06); the module constant ENABLE_AUTO_REPLY stays False in the repository (a test pins it) and
    exists only so tests can force the switch."""
    from core import site_guard
    return (bool(ENABLE_AUTO_REPLY) or site_guard.reply_switch_on(data_dir)) and not is_killed("reply")


# --- reply pacing (Owner decision 18; defaults, tune via DECISIONS_LOCAL) -------------------------------------
# Gap 5-15 s between replies comes from the limiter (kind 'reply', READ/REPLY_DELAY_RANGE above). The caps live in
# the reply layer, not inside wait_turn.
REPLY_MAX_PER_HOUR = 20
REPLY_MAX_PER_DAY = 120
REPLY_FIRST_HOUR_MAX = 10  # ramp: during the first hour after the very first reply
REPLY_PAUSE_EVERY = (8, 12)  # a random pause after this many replies
REPLY_PAUSE_SECONDS = (60, 180)
REPLY_VARIANTS_FILE = ROOT / "config" / "reply_variants.yaml"


# --- Live Monitor and request budget (phase 12; the owner may change these numbers) ----------------------------
LIVE_INTERVAL_SECONDS = 1800  # 30 minutes between live cycles (F6)
REAL_MIN_INTERVAL_S = 1500  # D-101/D-102 (1500 x 0.8 jitter = 1200 s at worst): against a non-loopback (real) host --interval below this is refused (the default stays LIVE_INTERVAL_SECONDS +-LIVE_JITTER); mock runs may use any interval
LIVE_JITTER = 0.20  # each interval is drawn from +-20% (24-36 minutes)
LIVE_MAX_NEW_THREADS = 40  # new threads fetched per cycle (the rest waits for the next cycle)
LIVE_MAX_GAP_PAGES = 5  # pages walked back per cycle while a page holds no known source_post_id
MONITOR_RESTART_DELAY_MAX = 300  # after downtime: ONE cycle after a random 0-300 s delay, never a catch-up burst
SITE_5XX_STOP_AFTER = 2         # D-111: this many consecutive FAILED cycles that ended in an HTTP 5xx stop the monitor / session (a safe stop, not a block)
RETRY_AFTER_MAX_S = 3600        # D-111: a Retry-After longer than this is capped (the monitor waits at least that long, never more)
MONITOR_FAILURE_LIMIT = 3  # consecutive failed (non-block) cycles that stop the monitor with an alert
MONITOR_BACKOFF_MINUTES = (5, 10, 20)
# Budget of ALL site reads (live + backfill + session checks), rolling windows, persisted in data/request_budget.db
READ_MAX_PER_HOUR = 120
READ_MAX_PER_DAY = 1500
BACKFILL_HOURLY_RESERVE = 30  # backfill runs only while at least this many requests of the hour remain (kept for live)
BACKFILL_SLICE_REQUESTS = 40  # at most this many requests per backfill slice between live cycles (about 2 pages)


# --- the PILOT inside the monitor (owner, phase 12 review): hard caps, active only with `run_monitor.py --pilot` ----------------
PILOT_GATE_TTL_S = 6 * 3600     # D-061: a signed gate / reply flag older than this is NOT open (auto-expiry)
DEV_WINDOW_TTL_S = 8 * 3600       # D-114: the owner's one-command DEVELOPMENT WINDOW (signed, GET-only, own fetcher only) is open at most this long
PILOT_MAX_LEAKS = 3  # at most this many leaks stored during the whole pilot
PILOT_MAX_REQUESTS = 25  # lifetime cap of site reads for the whole pilot (session checks + list pages + threads)
# D-073: the caps above (and READ_MAX_PER_HOUR / DAY) count DOCUMENT reads (one fetch_page = one read). The sub-resources a browser loads with a page
# (css / js / xhr...) are counted separately and only guarded by tripwires: more than this many for ONE document, or this many per rolling hour, and the rest are aborted.
SUBRESOURCE_MAX_PER_DOCUMENT = 60
SUBRESOURCE_MAX_PER_HOUR = 3000
WATCH_MIN_BASELINE_ROWS = 10   # D-093 (audit M1): a watch baseline from fewer rows than this is refused (a damaged / interstitial page would mark almost nothing as seen)
# D-103 (owner): two-stage catch-up for --watch sessions (docs/WATCH_CATCHUP_PROPOSAL.md). Stage 1 (baseline cycle): up to --catchup threads ABOVE the highest STORED thread id and started within
# WATCH_CATCHUP_MAX_AGE_DAYS are fetched; Stage 2 (every later cycle): up to WATCH_STAGE2_MAX_PER_CYCLE never-seen threads BELOW the floor are fetched when their start date (from the list row) is that recent.
# A row without a readable start date is never fetched by either stage.
WATCH_CATCHUP_MAX_AGE_DAYS = 7
WATCH_CATCHUP_DEFAULT = 3       # --catchup default for --watch (D-107: 3 for the first run after the 2026-10-26 block); 0 switches stage 1 off
WATCH_CATCHUP_DELAY_S = (8, 20)  # D-107: random pause between two stage 1 thread reads on a REAL host (loopback / mock runs use none)
WATCH_CATCHUP_CEILING = 10      # --catchup can never exceed this
WATCH_STAGE2_MAX_PER_CYCLE = 3
# D-109: a thread page that PARSES but looks abnormal is not stored and stops stage 1 (a stop, not a block): no css/js at all although this process has already seen pages with assets,
# or no title. ABNORMAL_ASSET_BASELINE_MIN = how many sub-resources a page of this process must have shown before "zero sub-resources" counts as abnormal (the mock never does).
ABNORMAL_ASSET_BASELINE_MIN = 3
ABNORMAL_PAGES_PER_CYCLE = 2     # a watch cycle stops reading threads after this many abnormal pages (a site-wide degradation must not be read to the end)
# D-109 catch-up PRIORITY (never exclusion): labelled leak threads first. Prefix labels counted as leak threads (compared upper-case):
WATCH_LEAK_PREFIXES = ("DATABASE", "DOCUMENTS")
WATCH_SPAM_MAX_VIEWS = 60       # an unlabelled thread with 0 replies and at most this many views is ranked down (still fetched when slots remain)
WATCH_AUTO_PAGES_CEILING = 3    # the automatic extra list page (only when the page boundary is crossed, only with --pages >= 2) never goes beyond this many pages
MAIN_DOCUMENT_MAX_HOPS = 5   # D-087 (audit M1): one document read may follow at most this many redirect / navigation hops (each is ledgered); further ones are aborted
# D-083: supervised sessions after the pilot (tools/run_session.py). DEFAULTS, and the CEILINGS the owner's flags can never exceed (enforced in code).
SESSION_DEFAULTS = {"minutes": 60, "leaks": 10, "reads": 60, "pages": 1}
SESSION_CEILINGS = {"minutes": 240, "leaks": 50, "reads": 200, "pages": 3}
# D-086: session renewal (B + C proactive). Hard caps: ONE renewal per supervised session (owner opt-in --allow-relogin N, default 0, N <= RELOGIN_MAX_PER_SESSION), at most
# one per hour and RELOGIN_MAX_PER_DAY per rolling 24 h (kind `relogin` in request_budget.db), on top of the global login-failure cap (auth.MAX_LOGIN_ATTEMPTS = 3).
RELOGIN_MAX_PER_SESSION = 1
RELOGIN_MAX_PER_DAY = 2
RELOGIN_AGE_THRESHOLD_S = 14 * 86400   # renew a session older than this at a cycle boundary. NOT a measured server limit: the real session was valid at 6.19 days (docs/AUTO_RELOGIN_PROPOSAL.md)
RELOGIN_LEAD_S = 86400                 # renew when the earliest persistent login-cookie expiry is closer than this
RELOGIN_MIN_READS_LEFT = 5             # a renewal costs 3 document reads (login page, POST, verification): never started with fewer left in the session
PILOT_MAX_PAGES = 1  # the pilot reads only the newest list page: it never walks back and never backfills

# --- images of REAL leaks (owner decision 5, D-040): hard caps, every analysis logged ----------------------------------------------
IMAGE_MAX_PER_LEAK = 3  # images downloaded / enqueued per real leak
IMAGE_REQUEUE_MIN_SPACING_S = 200   # D-066: requeues of image rows are spaced by MORE than the longest model cooldown (180 s); env DARKWATCH_REQUEUE_SPACING_S is a TEST hook (open_pilot_gate refuses it)
IMAGE_MAX_ATTEMPTS = 3  # worker claims per image (the agent default); after that the image is finished by the local-only fallback (D-062)
IMAGE_MAX_TOTAL = 9  # lifetime total of real-leak images for the pilot (persisted counter, reset only by the owner)
IMAGE_LOG_NAME = "image_analysis_log.jsonl"  # append-only, in the data dir; never image bytes, never OCR text

# --- Discord policy (P12-E): immediate alert ONLY for critical Palestine leaks, rate-capped; everything else stays on the dashboard ---
DISCORD_PALESTINE_MAX_PER_HOUR = 5
DISCORD_PALESTINE_MAX_PER_DAY = 20

# --- vision policy for REAL leak images (D-059; D-060 pending) -------------------------------------------------------------------
# The vision proxy is on 127.0.0.1:8082 since 2026-10-22 (8081 is dead: HTTP 402/429). 8082 sits in front of a THIRD-PARTY aggregator: UNTRUSTED for
# real leak content. Everything is configurable by env, nothing else changes:
#   DARKWATCH_VISION_PROXY_URL  base URL of the vision proxy (default http://127.0.0.1:8082/v1)
#   DARKWATCH_VISION_ASK        comma list of model names ASKED, in order (default: the allow-list)
#   DARKWATCH_VISION_ALLOW      comma list of RETURNED model names that may see a REAL leak image. EMPTY BY DEFAULT: the owner records it in D-060.
#                               While it is empty no real-leak image is processed at all (an empty allow-list in the agent would mean "no policy").
VISION_PROXY_URL = os.environ.get("DARKWATCH_VISION_PROXY_URL", "http://127.0.0.1:8082/v1")
# D-060 (owner, 2026-10-22): 8082 replaces 8081 for real leak images under OWNER_DECISIONS #5, the owner knowingly accepts the upstream aggregator.
# Exact RETURNED names (probe: returned == requested), in order: primary, fallback 1, fallback 2. Env DARKWATCH_VISION_ALLOW overrides; the value
# "none" (or "-") means an EMPTY list = no model may ever see a real image (the local-only read path is used instead).
VISION_ALLOWED_DEFAULT = ("MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6")


def vision_allowlist():
    raw = os.environ.get("DARKWATCH_VISION_ALLOW", "").strip()
    if raw.lower() in ("none", "-"):
        return ()
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    return names or VISION_ALLOWED_DEFAULT


def vision_chain():
    raw = os.environ.get("DARKWATCH_VISION_ASK", "")
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    allowed = vision_allowlist()
    return tuple(n for n in names if n in allowed) if names else allowed      # never ask a model outside the allow-list (audit M1)
