"""acceptance_hooks.py  --  TEMPLATE.  Copy to <build>/acceptance_hooks.py and fill in.

WORKSPACE CONVENTION (not owner spec): the acceptance tool cannot know your module names, so
it calls these thin adapter functions.  The tool runs them in a SUBPROCESS using
<build>/.venv/bin/python with the build root as cwd and on sys.path.  Each adapter must call
YOUR real production code (not a copy), and must never touch the live site, the real proxy,
Discord, or the real data/ directory: use the arguments given (temp dirs) and inject fakes.

Rules for every hook:
  * return JSON-serialisable values only;
  * keep it small; if the production API differs, adapt HERE, never change the contract;
  * anything printed to stdout/stderr is captured (the block banner check reads it).

Required per phase (14-phase numbering; a missing hook = FAIL of the criterion that needs it):
  phase 2 : init_db
  phase 3 : rate_limiter_setup, rate_limiter_wait_turn, block_detector_reset, block_detector_observe,
            block_effects, startup_guard
  phase 4 : llm_failure_probe
  phase 7 : backfill_run
  phase 8 : normalize_text, watchlist_match, geo_classify
  phase 9 : reply_twice
  phase 12: live_gap_catchup
  phase 13: run_worker_once
"""

_DETECTOR = None


# ---------------------------------------------------------------- Phase 2
def init_db(db_path):
    """Create the full main schema (all tables, indices, views) in a NEW sqlite file at db_path.
    Must be idempotent (called twice on the same path). Return None."""
    from core import db
    db.init_db(db_path)

# ---------------------------------------------------------------- Phase 3
def rate_limiter_setup(data_dir):
    """Prepare the limiter so that its state lives in <data_dir>/rate_limiter.db.
    Return {"db_path": "<data_dir>/rate_limiter.db"}.  Idempotent."""
    import os
    from core import rate_limiter
    path = rate_limiter.configure(data_dir, scale=float(os.environ.get("ACCEPT_DELAY_SCALE", "1.0")))
    return {"db_path": str(path)}

def rate_limiter_wait_turn(kind):
    """Block until it is this caller's turn ("read" -> 2-5 s spacing, "reply" -> 5-15 s) using
    the limiter prepared by rate_limiter_setup in THIS process. Return None."""
    from core import rate_limiter
    rate_limiter.wait_turn(kind)

def block_detector_reset():
    """Forget all state (streak counters etc.)."""
    global _DETECTOR
    from core import block_detector
    _DETECTOR = block_detector.BlockDetector()

def block_detector_observe(obs):
    """obs = {"status": int, "url": str, "final_url": str, "html": str, "logged_in": bool}.
    Feed one HTTP/page observation. Return {"blocked": bool, "reason": str|None}.
    Must NOT trip on cookie banners, age gates, 404s, or a login redirect when logged_in is False."""
    global _DETECTOR
    if _DETECTOR is None:
        block_detector_reset()
    return _DETECTOR.observe(obs)

def block_effects(data_dir, observations):
    """Feed `observations` to the REAL block-handling path with Discord replaced by a counting
    fake and data_dir as the data directory. On a block the real path must create
    <data_dir>/BLOCKED.flag, 'send' a Discord alert and print a console banner.
    Return {"discord_alerts": <int number of alerts the fake received>}."""
    from core import block_detector
    sent = []
    monitor = block_detector.BlockMonitor(data_dir=data_dir, notify=lambda m: sent.append(m))
    for obs in observations:
        try:
            monitor.check(obs)
        except block_detector.BlockedError:
            break
    return {"discord_alerts": len(sent)}

def startup_guard(data_dir):
    """Run the REAL startup refusal check against data_dir.
    Return {"refused": True} if startup is refused because <data_dir>/BLOCKED.flag exists, else {"refused": False}."""
    from core import block_detector
    try:
        block_detector.guard_startup(data_dir)
        return {"refused": False}
    except block_detector.BlockedError:
        return {"refused": True}

# ---------------------------------------------------------------- Phase 4
def llm_failure_probe():
    """Call the REAL LLM client with a fake transport that ALWAYS fails and a recording sleep.
    Return {"calls": [{"model": str}, ...] in order, "sleeps": [seconds, ...],
            "raised": "<exception class name or None>"}.  Expect LLMUnavailableError."""
    import requests
    from core import config, llm_client

    class NoHealth:  # health isolated from the real data/ directory
        def is_available(self, model): return True
        def record_success(self, model): pass
        def record_failure(self, model, kind="other", error=""): pass

    calls, sleeps = [], []

    def failing(base_url, model, messages, max_tokens, timeout):
        calls.append({"model": model})
        raise requests.ConnectionError("fake transport down")

    raised = None
    try:
        # exercise the client on the full original 4-model chain (known models, original order);
        # the production default chain is smaller since owner decision D-015
        chain = list(config.LLM_KNOWN_MODELS[:4])
        llm_client.call_llm(chain[0], [{"role": "user", "content": "x"}], sensitive=False, chain=chain,
                            transport=failing, sleep=sleeps.append, health=NoHealth())
    except Exception as exc:  # noqa: BLE001
        raised = type(exc).__name__
    return {"calls": calls, "sleeps": sleeps, "raised": raised}

# ---------------------------------------------------------------- Phase 7
def backfill_run(total_pages, stop_after, state_dir):
    """Run the REAL backfill loop against a fake site with `total_pages` pages (page numbers 1..N),
    checkpoint state under state_dir. Stop cleanly after visiting `stop_after` pages (None = run to the end).
    Resuming with the same state_dir must continue from the checkpoint.
    Return {"visited": [page numbers in this run, in order], "methods": ["GET", ...]}."""
    import os
    from adapters.darkforums.list_scraper import ListPage, ThreadRow
    from adapters.darkforums.thread_scraper import ThreadData
    from core import backfill, db, dedup
    path = os.path.join(state_dir, "main.db")
    db.init_db(path)
    conn = db.connect(path)
    site_id = dedup.ensure_site(conn)
    visited, methods = [], []

    def list_source(page_no):
        methods.append("GET")
        visited.append(page_no)
        rows = [ThreadRow(f"t-{(page_no - 1) * 2 + i}", str((page_no - 1) * 2 + i), f"http://127.0.0.1:8765/Thread-Synthetic-{i}",
                          f"thread {page_no}-{i}") for i in (1, 2)]
        return ListPage(threads=rows, current_page=page_no, total_pages=total_pages)

    def thread_source(row):
        methods.append("GET")
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text=f"body of {row.title}")

    backfill.run_backfill(conn, site_id, list_source, thread_source, max_pages=stop_after)
    conn.close()
    return {"visited": visited, "methods": methods}

def live_gap_catchup(pages, known_ids):
    """Run the REAL live-monitor cycle against a fake site. `pages` = list of pages (newest first), each a
    list of source_post_id strings (newest first); `known_ids` = ids already stored.
    Return {"fetched_pages": int, "new_ids": [ids stored as new]}.
    Scan ALL of page 1 for unknown ids (a bumped old thread at the top must not hide new ones below it); fetch the next page only while the page contains no known id. Steady state (everything on page 1 already stored) fetches exactly 1 page."""
    from core import live_monitor
    known = set(map(str, known_ids))
    fetched, new = live_monitor.catch_up(lambda n: [str(i) for i in pages[n - 1]] if n <= len(pages) else [],
                                         key=lambda i: i, is_known=lambda i: i in known, max_pages=len(pages))
    return {"fetched_pages": fetched, "new_ids": new}

# ---------------------------------------------------------------- Phase 8
def normalize_text(text):
    """Return the watchlist-normalised text."""
    from core.normalize import normalize_text as _normalize
    return _normalize(text)

def watchlist_match(text, entries):
    """entries = [{"name": str, "aliases": [str, ...]}]. Return
    {"confirmed": [entry names matched by name/alias], "hints": [entry names matched only fuzzily (>= 85%)]}."""
    from core import watchlist
    result = watchlist.match(text, entries)
    return {"confirmed": result.confirmed, "hints": result.hints}

# ---------------------------------------------------------------- Phase 9
def reply_twice(db_path, thread_id):
    """Call the REAL reply routine twice for the same thread with a fake sender (db_path is an initialised main DB;
    use a temp data dir for the limiter). Return {"sent": [bool, bool]} -- whether each call actually 'sent'."""
    import os
    import tempfile
    from adapters.darkforums import reply, selectors
    from core import db, dedup, rate_limiter

    class FakeSender:  # the mock-shaped locked thread: placeholder before, revealed content after the (fake) POST
        def __init__(self):
            self.posted = False

        def fetch(self, url):
            return ("<div class='hidden-content'>secret</div>" if self.posted else "<div class='hidden-lock'>locked</div>")

        def post_reply(self, url, page_html, text):
            self.posted = True

    tmp_dir = tempfile.mkdtemp(prefix="dw_hook_")      # D-108: ALL flags (BLOCKED.flag, KILL_*, the reply switch) are read from this temp dir, never from the real data/ (a real BLOCKED.flag must not fail the hook)
    rate_limiter.configure(tmp_dir, scale=float(os.environ.get("ACCEPT_DELAY_SCALE", "1.0")))
    conn = db.connect(db_path)
    site_id = dedup.ensure_site(conn)
    conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status) VALUES (?, ?, ?, 'queued')",
                 (site_id, str(thread_id), "http://127.0.0.1:8765/Thread-Synthetic-5"))
    conn.commit()
    leak_id = conn.execute("SELECT id FROM leaks WHERE external_id = ?", (str(thread_id),)).fetchone()[0]
    sender, sent = FakeSender(), []
    for _ in range(2):
        sent.append(bool(reply.send_reply(conn, leak_id, sender=sender, sel=selectors.MOCK_REPLY_STRUCTURE, data_dir=tmp_dir).sent))
        conn.execute("UPDATE leaks SET hidden_content_status = 'queued' WHERE id = ?", (leak_id,))  # even if re-queued: never twice
        conn.commit()
    conn.close()
    return {"sent": sent}

# ---------------------------------------------------------------- Phase 8 (geo part)
def geo_classify(db_path, leak_id, palestine_conf, israel_strong):
    """Run the REAL geo classification + persistence. Return the label: 'palestine' | 'israel_only' | 'ambiguous' | 'not_applicable'.
    Owner table: conf >= 0.70 -> palestine; Israel signal and conf <= 0.30 -> israel_only; Israel signal and 0.30 < conf < 0.70 -> ambiguous;
    no Israel signal and conf < 0.70 -> not_applicable (israel_strong == 'Israel signal flag is true').
    Ambiguous must also write a row to geo_ambiguous_log (silently: no Discord)."""
    from core import db, dedup, leak_analyzer
    conn = db.connect(db_path)
    site_id = dedup.ensure_site(conn)
    row = conn.execute("SELECT id FROM leaks WHERE site_id = ? AND external_id = ?", (site_id, str(leak_id))).fetchone()
    pk = row[0] if row else conn.execute("INSERT INTO leaks (site_id, external_id) VALUES (?, ?)", (site_id, str(leak_id))).lastrowid
    conn.commit()
    label = leak_analyzer.save_geo_result(conn, pk, palestine_conf, bool(israel_strong))
    conn.close()
    return label

# ---------------------------------------------------------------- Phase 13 (integration)
def _declare_synthetic_leaks(db_path):
    """The acceptance seed queues images for leak ids that have no leak row. The production launcher treats such images as REAL and refuses them
    (fail closed), so the hook declares them synthetic the proper way: a loopback (mock) leak row whose external id is that leak id."""
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    try:
        ids = [r[0] for r in conn.execute("SELECT DISTINCT leak_id FROM leak_images")]
        if not ids:
            return
        conn.execute("INSERT OR IGNORE INTO sites (id, name, base_url) VALUES (1, 'acceptance', 'http://127.0.0.1:8765')")
        for lid in ids:
            conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status, images_json) SELECT 1, ?, ?, 'pending', '[]' "
                         "WHERE NOT EXISTS (SELECT 1 FROM leaks WHERE external_id = ?)", (str(lid), f"http://127.0.0.1:8765/Thread-Synthetic-{lid}", str(lid)))
        conn.commit()
    finally:
        conn.close()


def run_worker_once(agent, db_path, agents_dir):
    """agent in {"image","link"}.  Launch the agent's tools/worker.py THROUGH YOUR REAL LAUNCHER as a subprocess
    (--db db_path --once) with agents_dir/<agent>_agent as its cwd.
    Return {"returncode": int, "summary": <the worker's LAST stdout line parsed as JSON>}."""
    import os
    from pathlib import Path
    from core import agent_runner
    _declare_synthetic_leaks(db_path)
    previous = os.environ.get("DARKWATCH_AGENTS_DIR")
    os.environ["DARKWATCH_AGENTS_DIR"] = str(agents_dir)  # the REAL launcher resolves the agent root from here (never copied)
    try:
        result = agent_runner.run_worker(agent, str(db_path), args=("--once",), data_dir=Path(db_path).parent, timeout=600)
    finally:
        if previous is None:
            os.environ.pop("DARKWATCH_AGENTS_DIR", None)
        else:
            os.environ["DARKWATCH_AGENTS_DIR"] = previous
    return {"returncode": result.exit_code, "summary": result.summary}
