"""Main database (data/darkwatch.db): schema, connection helper, agent schema bootstrap.

Three tiers: raw_leaks (immutable scraped values) -> leaks + leak_analysis (+ sub tables)
-> urgent_leaks (a VIEW). leak_images / leak_links are owned by the agents: their init_db
creates them (loaded BY PATH under unique module names, never imported normally).
"""
import importlib.util
import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from core import config

log = logging.getLogger(__name__)

DB_PATH = config.DATA_DIR / "darkwatch.db"
BUSY_TIMEOUT_MS = 30000

RAW_SCRAPED_COLUMNS = (
    "source_post_id", "url", "title_raw", "body_text_raw", "author_raw", "posted_at", "scraped_at",
    "download_link_raw", "other_links_raw", "images_raw", "views_count", "replies_count",
    "content_hash", "scrape_run_id",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, base_url TEXT, requires_login BOOLEAN, notes TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY, site_id INTEGER REFERENCES sites(id), storage_state_path TEXT,
  created_at DATETIME, expires_at DATETIME,
  status TEXT CHECK (status IN ('valid','expired','unknown'))
);
CREATE TABLE IF NOT EXISTS scrape_runs (
  id INTEGER PRIMARY KEY, site_id INTEGER REFERENCES sites(id),
  mode TEXT CHECK (mode IN ('backfill_list','reveal_queue','live')),
  started_at DATETIME, finished_at DATETIME, leaks_found INTEGER, leaks_new INTEGER,
  status TEXT CHECK (status IN ('running','completed','halted_block','failed')), error_log TEXT
);
CREATE TABLE IF NOT EXISTS raw_leaks (
  id INTEGER PRIMARY KEY,
  source_post_id TEXT NOT NULL UNIQUE,
  url TEXT, title_raw TEXT, body_text_raw TEXT, author_raw TEXT,
  posted_at DATETIME, scraped_at DATETIME,
  download_link_raw TEXT, other_links_raw TEXT, images_raw TEXT,
  views_count INTEGER, replies_count INTEGER, content_hash TEXT,
  scrape_run_id INTEGER REFERENCES scrape_runs(id),
  reply_status TEXT NOT NULL DEFAULT 'not_attempted'
    CHECK (reply_status IN ('not_attempted','succeeded','failed')),
  hidden_body_text_raw TEXT, hidden_links_raw TEXT
);
CREATE INDEX IF NOT EXISTS idx_raw_leaks_content_hash ON raw_leaks(content_hash);
CREATE TABLE IF NOT EXISTS leaks (
  id INTEGER PRIMARY KEY, site_id INTEGER REFERENCES sites(id),
  external_id TEXT, raw_leak_id INTEGER REFERENCES raw_leaks(id),
  title TEXT, description TEXT, actor TEXT, published_at DATETIME,
  access_type TEXT, price_or_points TEXT, download_link TEXT,
  victim_country TEXT, victim_org TEXT, sector TEXT, record_count_estimate TEXT,
  raw_url TEXT, content_hash TEXT,
  images_json TEXT,
  origin TEXT NOT NULL DEFAULT 'live' CHECK (origin IN ('live','backfill')),
  reply_layer TEXT,
  needs_manual_attention BOOLEAN NOT NULL DEFAULT 0,
  reply_note TEXT,
  hidden_content_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (hidden_content_status IN ('not_applicable','pending','queued','revealed','skipped_low_interest','failed')),
  first_seen_at DATETIME, last_seen_at DATETIME
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_leaks_site_external ON leaks(site_id, external_id);
CREATE INDEX IF NOT EXISTS idx_leaks_content_hash ON leaks(content_hash);
CREATE TABLE IF NOT EXISTS leak_analysis (
  id INTEGER PRIMARY KEY, leak_id INTEGER NOT NULL REFERENCES leaks(id),
  pass_type TEXT CHECK (pass_type IN ('preliminary','full')),
  category TEXT, severity_score INTEGER, sector_tag TEXT,
  palestine_flag BOOLEAN, palestine_confidence FLOAT, palestine_reasoning TEXT,
  israel_signal_flag BOOLEAN, israel_signal_confidence FLOAT, geo_ambiguous BOOLEAN,
  geo_classification TEXT CHECK (geo_classification IN ('palestine','israel_only','ambiguous','not_applicable')),
  related_leak_ids TEXT, countries TEXT, companies_mentioned TEXT, data_types TEXT,
  matched_watchlist_terms TEXT, summary TEXT, evidence TEXT, model_used TEXT, analyzed_at DATETIME,
  needs_reanalysis BOOLEAN NOT NULL DEFAULT 0   -- D-064: 1 = produced by a non-primary model of the text chain; tools/requeue_degraded.py re-checks it with the primary
);
CREATE INDEX IF NOT EXISTS idx_leak_analysis_leak_id ON leak_analysis(leak_id);
CREATE INDEX IF NOT EXISTS idx_leak_analysis_geo ON leak_analysis(geo_classification);
-- the urgent_leaks view picks the LATEST analysis per leak: this index makes that lookup O(log n) (audit phase 11)
CREATE INDEX IF NOT EXISTS idx_leak_analysis_latest ON leak_analysis(leak_id, analyzed_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS geo_ambiguous_log (
  id INTEGER PRIMARY KEY, leak_id INTEGER REFERENCES leaks(id), created_at DATETIME,
  reviewed_at DATETIME, reviewer_note TEXT,
  source TEXT CHECK (source IN ('classification','reply_decision')),
  palestine_confidence FLOAT, israel_signal_confidence FLOAT, evidence TEXT
);
CREATE TABLE IF NOT EXISTS palestine_deep_analysis (
  id INTEGER PRIMARY KEY, leak_id INTEGER REFERENCES leaks(id),
  cause_analysis TEXT, impact_analysis TEXT, affected_entities TEXT, created_at DATETIME
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, leak_id INTEGER REFERENCES leaks(id),
  alert_type TEXT CHECK (alert_type IN
    ('palestine_leak','system_block','session_expired','captcha_detected','script_stopped')),
  severity TEXT CHECK (severity IN ('normal','critical')),
  message TEXT, created_at DATETIME, acknowledged BOOLEAN NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'new', state_updated_at DATETIME, state_note TEXT
);
-- one Palestine alert and one deep-analysis row per leak (a later full pass UPDATES the row, never a second alert)
CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_one_palestine_per_leak ON alerts(leak_id) WHERE alert_type = 'palestine_leak';
CREATE UNIQUE INDEX IF NOT EXISTS idx_deep_one_per_leak ON palestine_deep_analysis(leak_id);
CREATE TABLE IF NOT EXISTS watchlist_terms (
  id INTEGER PRIMARY KEY, term TEXT NOT NULL,
  term_type TEXT CHECK (term_type IN ('domain','company','city','bank','keyword','university',
    'hospital','government','telecom','currency','phone_prefix','israel_signal')),
  canonical TEXT, aliases_json TEXT, language TEXT CHECK (language IN ('ar','en')),
  hint_only BOOLEAN NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_watchlist_canonical ON watchlist_terms(term_type, canonical);
CREATE TABLE IF NOT EXISTS site_interactions (
  id INTEGER PRIMARY KEY, site_id INTEGER REFERENCES sites(id),
  leak_id INTEGER REFERENCES leaks(id), thread_id TEXT,
  action_type TEXT CHECK (action_type IN ('reply')), reply_variant TEXT,
  performed_at DATETIME, status TEXT CHECK (status IN ('success','failed'))
);
-- never a second successful reply on the same thread
CREATE UNIQUE INDEX IF NOT EXISTS idx_interactions_one_reply
  ON site_interactions(site_id, thread_id) WHERE action_type = 'reply' AND status = 'success';
-- claimed BEFORE a reply is posted and never released: a thread gets at most one reply attempt, ever (no race, no
-- double reply after a crash; a claim without a result means "maybe sent" = manual review)
CREATE TABLE IF NOT EXISTS reply_claims (
  site_id INTEGER NOT NULL, thread_id TEXT NOT NULL, leak_id INTEGER, claimed_at DATETIME,
  PRIMARY KEY (site_id, thread_id)
);
-- our review of an ImageAgent result (D-059 stage 2): the agent's own columns stay the agent's; this table holds OUR verdict (status `unreadable` is ours,
-- the agent writes failed + reason "unreadable:..."), the origin of the image and the references of the URLs found in it (hashes, never the URLs)
CREATE TABLE IF NOT EXISTS image_review (
  image_id INTEGER PRIMARY KEY, leak_id INTEGER, status TEXT NOT NULL CHECK (status IN ('analysed','unreadable','retryable','rejected')),
  origin TEXT, signals TEXT, union_chars INTEGER, disagreement REAL, url_refs TEXT, urls_found INTEGER, urls_enqueued INTEGER,
  source_analyzed_at REAL, reviewed_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_image_review_leak ON image_review(leak_id);
-- D-067: shorteners / redirect-looking links are NEVER benign. This table is OUR review of such links (the agent's row is never rewritten): effective verdict + why.
CREATE TABLE IF NOT EXISTS link_review (
  link_id INTEGER PRIMARY KEY, leak_id INTEGER, reason TEXT NOT NULL, agent_verdict TEXT, effective_verdict TEXT NOT NULL CHECK (effective_verdict IN ('suspicious','malicious')),
  needs_manual_review INTEGER NOT NULL DEFAULT 1, source_analyzed_at REAL, reviewed_at DATETIME
);
CREATE TABLE IF NOT EXISTS checkpoints (key TEXT PRIMARY KEY, value TEXT, updated_at DATETIME);
CREATE TABLE IF NOT EXISTS model_health (
  model TEXT PRIMARY KEY, consecutive_failures INTEGER NOT NULL DEFAULT 0,
  status TEXT CHECK (status IN ('healthy','unhealthy')), cooldown_until DATETIME, last_error TEXT
);

-- owner review state of an alert: new | seen | confirmed | false_positive (validated by triggers so migrated tables are covered too)
CREATE TRIGGER IF NOT EXISTS alerts_state_valid_insert BEFORE INSERT ON alerts
WHEN NEW.state NOT IN ('new','seen','confirmed','false_positive')
BEGIN SELECT RAISE(ABORT, 'invalid alert state'); END;
CREATE TRIGGER IF NOT EXISTS alerts_state_valid_update BEFORE UPDATE OF state ON alerts
WHEN NEW.state NOT IN ('new','seen','confirmed','false_positive')
BEGIN SELECT RAISE(ABORT, 'invalid alert state'); END;

-- raw layer is immutable: only reply_status / hidden_* may change; rows are never deleted
CREATE TRIGGER IF NOT EXISTS raw_leaks_no_scraped_update
BEFORE UPDATE OF source_post_id, url, title_raw, body_text_raw, author_raw, posted_at, scraped_at,
  download_link_raw, other_links_raw, images_raw, views_count, replies_count, content_hash,
  scrape_run_id ON raw_leaks
BEGIN SELECT RAISE(ABORT, 'raw_leaks scraped columns are immutable'); END;
-- a duplicate source_post_id is skipped (rowcount 0), also under INSERT OR REPLACE which would
-- otherwise overwrite the row without firing the delete trigger. Callers use
-- INSERT OR IGNORE and check cursor.rowcount (Backfill/Live race safe).
CREATE TRIGGER IF NOT EXISTS raw_leaks_no_replace
BEFORE INSERT ON raw_leaks
WHEN EXISTS (SELECT 1 FROM raw_leaks WHERE source_post_id = NEW.source_post_id)
BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS raw_leaks_no_delete
BEFORE DELETE ON raw_leaks
BEGIN SELECT RAISE(ABORT, 'raw_leaks rows are never deleted'); END;

-- 'urgent' is a VIEW (latest analysis per leak), never a table; israel_only has no banner/alert
DROP VIEW IF EXISTS urgent_leaks;
CREATE VIEW urgent_leaks AS
SELECT l.*, a.geo_classification AS geo_classification FROM leaks l
JOIN leak_analysis a ON a.leak_id = l.id
WHERE a.id = (SELECT id FROM leak_analysis WHERE leak_id = l.id ORDER BY analyzed_at DESC, id DESC LIMIT 1)
  AND a.geo_classification IN ('palestine','israel_only');
"""


_WARNED_PERMS = set()


def _side_files(path):
    return [Path(path), Path(str(path) + "-wal"), Path(str(path) + "-shm")]


def permission_report(db_path=None):
    """[(file name, octal mode)] of the database file and its -wal / -shm that are broader than 0600 (D-078: they hold real leak text)."""
    out = []
    for f in _side_files(db_path or DB_PATH):
        try:
            mode = f.stat().st_mode & 0o777
        except OSError:
            continue
        if mode & 0o177:
            out.append((f.name, oct(mode)))
    return out


def _secure_files(path):
    """Create the database (and its -wal) with mode 0600 BEFORE sqlite does, and tighten anything broader, warning once per path per process."""
    path = Path(path)
    for f in (path, Path(str(path) + "-wal")):
        if not f.exists():
            try:
                os.close(os.open(f, os.O_CREAT | os.O_RDWR, 0o600))
            except OSError:
                pass
    broader = permission_report(path)
    if broader:
        failed = []
        for f in _side_files(path):
            try:
                if f.exists():
                    os.chmod(f, 0o600)
            except OSError:
                failed.append(f.name)
        if str(path) not in _WARNED_PERMS:
            _WARNED_PERMS.add(str(path))
            log.warning("database files were broader than 0600 (%s): %s", ", ".join(f"{n} {m}" for n, m in broader),
                        "could not tighten " + ", ".join(failed) if failed else "tightened to 0600")


def connect(db_path=None):
    """Open a connection with WAL, busy_timeout and foreign keys. The database files are 0600 (created so; tightened with a warning when found broader)."""
    target = str(db_path or DB_PATH)
    if target != ":memory:" and not target.startswith("file:"):
        _secure_files(target)
    conn = sqlite3.connect(target, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    if target != ":memory:" and not target.startswith("file:"):
        _secure_files(target)          # the -shm exists now
    return conn


def _agents_dir():
    raw = os.environ.get("DARKWATCH_AGENTS_DIR") or "../agents"
    path = Path(raw)
    return path if path.is_absolute() else (config.ROOT / path).resolve()


def _load_by_path(unique_name, path):
    spec = importlib.util.spec_from_file_location(unique_name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _init_agent_tables(conn):
    """Run both agents' init_db (creates leak_images / leak_links). Loaded BY PATH, unique names."""
    agents = _agents_dir()
    for unique, sub in (("dw_image_db_writer", "image_agent"), ("dw_link_db_writer", "link_agent")):
        path = agents / sub / "core" / "db_writer.py"
        if path.is_file():
            _load_by_path(unique, path).init_db(conn)


def _migrate(conn):
    """Add columns introduced after a DB file was first created."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(watchlist_terms)")}
    if "hint_only" not in cols:
        conn.execute("ALTER TABLE watchlist_terms ADD COLUMN hint_only BOOLEAN NOT NULL DEFAULT 0")
    leak_cols = {r[1] for r in conn.execute("PRAGMA table_info(leaks)")}
    if "images_json" not in leak_cols:
        conn.execute("ALTER TABLE leaks ADD COLUMN images_json TEXT")
    if "origin" not in leak_cols:
        conn.execute("ALTER TABLE leaks ADD COLUMN origin TEXT NOT NULL DEFAULT 'live'")
    if "reply_layer" not in leak_cols:
        conn.execute("ALTER TABLE leaks ADD COLUMN reply_layer TEXT")
    analysis_cols = {r[1] for r in conn.execute("PRAGMA table_info(leak_analysis)")}
    if analysis_cols and "needs_reanalysis" not in analysis_cols:
        conn.execute("ALTER TABLE leak_analysis ADD COLUMN needs_reanalysis BOOLEAN NOT NULL DEFAULT 0")
    alert_cols = {r[1] for r in conn.execute("PRAGMA table_info(alerts)")}
    for column, ddl in (("state", "TEXT NOT NULL DEFAULT 'new'"), ("state_updated_at", "DATETIME"), ("state_note", "TEXT")):
        if column not in alert_cols:  # migration note: older databases get the alert-state columns here (D-040)
            conn.execute(f"ALTER TABLE alerts ADD COLUMN {column} {ddl}")
    if "needs_manual_attention" not in leak_cols:
        conn.execute("ALTER TABLE leaks ADD COLUMN needs_manual_attention BOOLEAN NOT NULL DEFAULT 0")
    if "reply_note" not in leak_cols:
        conn.execute("ALTER TABLE leaks ADD COLUMN reply_note TEXT")


def init_db(db_path=None):
    """Create the full main schema (idempotent). Returns None."""
    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
        _init_agent_tables(conn)
    finally:
        conn.close()


# ---- schema check and safe migration of older databases ------------------------------------------------------------
_REFERENCE = None


def _describe(conn):
    names = lambda kind: {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'", (kind,))}  # noqa: E731
    tables = {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in sorted(names("table"))}
    return {"tables": tables, "views": names("view"), "triggers": names("trigger"), "indexes": names("index")}


def _reference():
    """What a fresh database looks like (built once per process from SCHEMA + the agents' own init_db)."""
    global _REFERENCE
    if _REFERENCE is None:
        with tempfile.TemporaryDirectory(prefix="dw_schema_ref_") as folder:
            ref = Path(folder) / "ref.db"
            init_db(ref)
            conn = sqlite3.connect(str(ref))
            try:
                _REFERENCE = _describe(conn)
            finally:
                conn.close()
    return _REFERENCE


def schema_gaps(db_path=None):
    """Human-readable list of what an existing database lacks compared to the current schema (read-only check)."""
    path = Path(db_path) if db_path else DB_PATH
    if not path.is_file():
        return ["database file not found"]
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        have = _describe(conn)
    finally:
        conn.close()
    want, gaps = _reference(), []
    for table, columns in want["tables"].items():
        if table not in have["tables"]:
            gaps.append(f"missing table {table}")
        else:
            gaps += [f"missing column {table}.{c}" for c in columns if c not in have["tables"][table]]
    for kind, label in (("views", "view"), ("triggers", "trigger"), ("indexes", "index")):
        gaps += [f"missing {label} {n}" for n in sorted(want[kind] - have[kind])]
    return gaps


def migrate_if_needed(db_path=None, backup_dir=None):
    """Bring an older database up to the current schema. Idempotent. Only ADDS (tables, columns, indexes, triggers) and
    recreates the urgent_leaks view; a consistent backup copy is written FIRST. Returns the list of gaps that were fixed
    (empty when nothing was needed)."""
    path = Path(db_path) if db_path else DB_PATH
    if not path.is_file():
        init_db(path)
        return []
    gaps = schema_gaps(path)
    if not gaps:
        return []
    folder = Path(backup_dir) if backup_dir else path.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    backup = folder / f"{path.stem}-premigration-{time.strftime('%Y%m%d-%H%M%S')}.db"
    os.close(os.open(backup, os.O_CREAT | os.O_RDWR, 0o600))      # created 0600, never briefly world-readable
    src, dst = sqlite3.connect(f"file:{path}?mode=ro", uri=True), sqlite3.connect(str(backup))
    try:
        src.backup(dst)  # consistent copy even while another process has the database open
    finally:
        dst.close()
        src.close()
    backup.chmod(0o600)
    init_db(path)
    left = schema_gaps(path)
    if left:
        raise RuntimeError(f"migration incomplete, still missing: {left[:5]} (backup: {backup})")
    return gaps
