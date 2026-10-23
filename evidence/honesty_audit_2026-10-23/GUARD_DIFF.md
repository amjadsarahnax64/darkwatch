# GUARD_DIFF - changes since the tag `phase-13-done` to the guard-related core files

Generated from `git diff phase-13-done..HEAD` (commit `HEAD` = the audit run's start; see below). Files in scope: core/site_guard.py, core/block_detector.py, tools/open_pilot_gate.py, core/config.py (kill-flag names, ports, allow-lists, caps), core/request_budget.py, core/fetch.py, core/rate_limiter.py, core/scheduler.py, core/agent_runner.py (real-image guard), core/discord_notify.py, core/image_fetch.py.
**UNCHANGED since the tag (empty diff): core/block_detector.py, core/fetch.py, core/rate_limiter.py, core/scheduler.py. No kill-flag name or kill-flag code changed.**

## FLAGGED FIRST - changes that LOOSEN something (all but one are owner decisions; each has a mitigation, listed)
| # | Where | What got looser | Why it exists | Mitigation in the diff |
|---|---|---|---|---|
| L1 | core/config.py `LLM_SENSITIVE_ALLOWLIST_DEFAULT` | REAL leak text may now go to 4 text models instead of 1 (adds ultra, lightning and `openai/gpt-oss-20b`, a non-NVIDIA model) | OWNER decision D-064 (2026-10-23): the primary is 429 upstream | exact names; the RETURNED name must equal the asked name and be on the list, else KILL_LLM_MISMATCH.flag (core/llm_client.py); `DARKWATCH_LLM_SENSITIVE_ALLOW=none` = refuse |
| L2 | core/config.py `VISION_ALLOWED_DEFAULT` + `vision_allowlist()` | The vision allow-list default went from EMPTY (no real image may be sent anywhere) to 3 models on the 8082 third-party aggregator | OWNER decision D-060 (2026-10-22) | gate must be open, loopback-only proxy URL, 8080/8081/dashboard excluded, patch must be installed, `none` = local-only |
| L3 | core/discord_notify.py | NEW switch `DARKWATCH_DISCORD_MODE=dryrun` makes `send_alert_status` return (True,"dry-run") and send nothing (a way for alerts to be silently swallowed) | rehearsals must not reach the real webhook | refused (alert NOT delivered, warning logged) while the gate is open; `open_pilot_gate.py` refuses to open if the variable is set (added after the auditor's M4) |
| L4 | core/agent_runner.py `DARKWATCH_LINK_WRAPPER` | NEW operator env var that prefixes the link worker command (could replace the real Tier2 providers with fakes) | no-network / fake-DNS/Tier2 tests | refused while the gate is open; `open_pilot_gate.py` refuses to open if set; tools/link_sandbox.py refuses outside an empty network namespace (auditor M5) |
| L5 | core/request_budget.py `reset_total_prefix` | NEW function that DELETES lifetime counters with a prefix | the per-leak image counters must be reset together with the pilot total | only called by `image_fetch.reset_image_total` (an owner-triggered reset) |
The other changes below are tightened or neutral.

## Per-change classification
| File | Change | Class | One-line reason |
|---|---|---|---|
| core/site_guard.py | `protected_ports()` adds 8082 | tightened | the vision aggregator port is never a request target |
| core/site_guard.py | gate and reply switch expire after PILOT_GATE_TTL_S (6 h) from the SIGNED opened_at; future-dated (> 5 min) flags are not open | tightened | an unattended open gate can no longer stay open |
| core/site_guard.py | `close_gate` unlinks the opening flags FIRST, each step guarded, then writes PILOT_DONE, re-raises the first error | tightened | a failing PILOT_DONE write can no longer leave the gate/reply flag in place |
| tools/open_pilot_gate.py | `--open` no longer writes REPLY_ON.flag (needs `--with-reply`) | tightened | the first pilot cannot reply |
| tools/open_pilot_gate.py | new `env` check refuses to open when DARKWATCH_DISCORD_MODE / LINK_WRAPPER / DRYRUN_FILE are set | tightened | rehearsal switches cannot leak into a real pilot |
| core/agent_runner.py | `RealImagesRefused`, `real_images_pending`, `leak_is_real`, `_guard_real_images`: real-leak images only with an open gate, strict env with allow-lists, proxy URL checks, patch checks | tightened | these did not exist at the tag |
| core/agent_runner.py | image worker can never run as a loop (`start_loop`) | tightened | the guard is evaluated per run |
| core/agent_runner.py | `force_local_only` for image_fallback | neutral | runs with NO model and no network use; needs patch 3; only image_fallback calls it |
| core/agent_runner.py | `DARKWATCH_LINK_WRAPPER` | LOOSENED (see L4) | mitigated |
| core/image_fetch.py | per-leak cap counts ATTEMPTS (persisted counter) instead of rows; image URL on a non-loopback host makes the leak "real" | tightened | failed downloads count; a mock leak cannot smuggle real-host images past the caps |
| core/image_fetch.py | `reset_image_total` also resets the per-leak counters | neutral | owner-only reset, consistent |
| core/image_fetch.py | `_route()` label | neutral | log text only |
| core/request_budget.py | `reset_total_prefix` | LOOSENED (see L5) | owner-triggered only |
| core/config.py | PILOT_GATE_TTL_S, IMAGE_MAX_ATTEMPTS | tightened / neutral | new limits |
| core/config.py | allow-lists and chain (D-064, D-060) | LOOSENED (see L1, L2) | owner decisions |
| core/config.py | `llm_sensitive_allowlist()` accepts `none`/`-` = empty = refuse; `vision_chain()` is intersected with the allow-list | tightened | an explicit way to refuse; never ask a model outside the list |
| core/discord_notify.py | dry-run switch | LOOSENED (see L3) | mitigated |

## git diff phase-13-done..HEAD --stat (whole repo except evidence/)
```
 DECISIONS_LOCAL.md                       |  50 ++
 PROGRESS.md                              |  28 +
 RESUME.md                                |  13 +
 acceptance_hooks.py                      |  19 +
 adapters/darkforums/reply.py             |   2 +-
 agent_patches/README_APPLY.txt           |  41 ++
 agent_patches/image_ocr_union.patch      |  87 +++
 agent_patches/image_vision_policy.patch  | 450 ++++++++++++++++
 agent_patches/image_vision_policy3.patch | 322 +++++++++++
 core/agent_db.py                         |  10 +
 core/agent_runner.py                     | 123 ++++-
 core/config.py                           |  46 +-
 core/db.py                               |  14 +-
 core/dedup.py                            |  16 +-
 core/discord_notify.py                   |  13 +-
 core/image_fallback.py                   |  78 +++
 core/image_fetch.py                      |  18 +-
 core/image_results.py                    | 209 ++++++++
 core/leak_analyzer.py                    |  76 ++-
 core/llm_client.py                       |  27 +-
 core/palestine_pipeline.py               |   2 +-
 core/request_budget.py                   |  10 +
 core/site_guard.py                       |  48 +-
 dashboard/app.py                         |  17 +-
 dashboard/templates/attention.html       |   7 +
 dashboard/templates/overview.html        |   2 +
 data/image_review.lock                   |   0
 requirements.txt                         |   1 +
 tests/mock_forum/server.py               |  50 +-
 tests/test_agent_runner.py               | 208 +++++++-
 tests/test_agents_full_e2e_smoke.py      |  21 +
 tests/test_db.py                         |   2 +-
 tests/test_dedup_links.py                |  66 +++
 tests/test_gate_expiry.py                |  60 +++
 tests/test_hardening_l3_extra.py         |   2 +-
 tests/test_hardening_r2b.py              |   1 +
 tests/test_image_agent_e2e3.py           |  55 ++
 tests/test_image_aggressive.py           | 188 +++++++
 tests/test_image_fallback.py             | 119 +++++
 tests/test_image_fetch.py                |  33 +-
 tests/test_image_results.py              | 185 +++++++
 tests/test_link_agent_e2e.py             |  24 +
 tests/test_llm.py                        |  13 +-
 tests/test_phase8.py                     |   2 +-
 tests/test_pilot_gate.py                 |   4 +-
 tests/test_pilot_workflow_e2e.py         |  22 +
 tests/test_probe_vision.py               |  35 ++
 tests/test_run_pilot.py                  | 161 ++++++
 tests/test_text_chain.py                 | 288 ++++++++++
 tests/test_vision_refusal_tool.py        |  22 +
 tools/agents_full_e2e.py                 | 888 +++++++++++++++++++++++++++++++
 tools/bundle_workflow_evidence.py        |  68 +++
 tools/e2e_dataset.py                     | 210 ++++++++
 tools/evidence_README_ar.md              |  38 ++
 tools/evidence_sql_cheatsheet.md         | 118 ++++
 tools/image_agent_e2e.py                 | 156 ++++++
 tools/image_agent_e2e2.py                | 242 +++++++++
 tools/image_agent_e2e3.py                | 276 ++++++++++
 tools/link_agent_e2e.py                  | 151 ++++++
 tools/link_sandbox.py                    | 150 ++++++
 tools/open_pilot_gate.py                 |  19 +-
 tools/package_evidence.py                | 102 ++++
 tools/pilot_workflow_e2e.py              | 879 ++++++++++++++++++++++++++++++
 tools/probe_vision_models.py             | 239 +++++++++
 tools/requeue_degraded.py                |  46 ++
 tools/run_agents.py                      |   8 +
 tools/run_pilot.py                       | 144 +++++
 tools/text_chain_e2e.py                  |  95 ++++
 tools/verify_claims.py                   | 121 +++++
 tools/verify_workflow_claims.py          | 103 ++++
 tools/vision_refusal_test.py             | 127 +++++
 tools/workflow_evidence_README_ar.md     |  23 +
 72 files changed, 7412 insertions(+), 81 deletions(-)
```

## Full diff of the guard-related core files

### core/site_guard.py
```diff
diff --git a/core/site_guard.py b/core/site_guard.py
index ea4b9fd..032d06f 100644
--- a/core/site_guard.py
+++ b/core/site_guard.py
@@ -37,8 +37,9 @@ def is_loopback_host(host):
 
 
 def protected_ports():
-    """Local ports that are never a request target: the owner's proxies (8080, 8081) and this project's dashboard."""
-    return {8080, 8081, config.DASHBOARD_PORT}
+    """Local ports that are never a request target: the owner's proxies (8080 NVIDIA, 8081 dead vision proxy, 8082 third-party vision aggregator)
+    and this project's dashboard."""
+    return {8080, 8081, 8082, config.DASHBOARD_PORT}
 
 
 def real_host():
@@ -51,6 +52,7 @@ def real_host():
 # --- signed flags (L6-06): the gate and the reply switch are NOT "a file exists". A flag is a regular file, owned by us, whose JSON content
 # carries an HMAC (key: data/.gate_key, created 0600 by the first write) over {name, data_dir, nonce, opened_at, info}. Only
 # tools/open_pilot_gate.py (and tests) write them; a hand-made `touch` of the file opens nothing.
+import calendar
 import hashlib
 import hmac
 import json
@@ -122,14 +124,31 @@ def signed_flag_valid(data_dir, name):
         return False
 
 
+def flag_age_seconds(data_dir, name, now=None):
+    """Age of a signed flag from its (signed) opened_at; None if it is missing / unreadable / not signed correctly."""
+    base = _base(data_dir)
+    if not signed_flag_valid(base, name):
+        return None
+    try:
+        opened = calendar.timegm(time.strptime(json.loads((base / name).read_text(encoding="utf-8"))["opened_at"], "%Y-%m-%dT%H:%M:%SZ"))
+    except (OSError, ValueError, KeyError, TypeError):
+        return None
+    return (time.time() if now is None else now) - opened
+
+
+def _fresh(data_dir, name):
+    age = flag_age_seconds(data_dir, name)
+    return age is not None and -300 <= age <= config.PILOT_GATE_TTL_S       # older than the TTL (6 h, D-061) or dated in the future = not open
+
+
 def gate_open(data_dir=None):
     base = _base(data_dir)
-    return signed_flag_valid(base, GATE_FLAG) and not (base / DONE_FLAG).exists()
+    return _fresh(base, GATE_FLAG) and not (base / DONE_FLAG).exists()
 
 
 def reply_switch_on(data_dir=None):
-    """The runtime reply switch: a signed REPLY_ON.flag (written by open_pilot_gate.py only). OFF otherwise."""
-    return signed_flag_valid(_base(data_dir), REPLY_ON_FLAG)
+    """The runtime reply switch: a signed REPLY_ON.flag (written by open_pilot_gate.py only). OFF otherwise. Expires with the gate (6 h)."""
+    return _fresh(_base(data_dir), REPLY_ON_FLAG)
 
 
 def close_gate(data_dir=None, reason="pilot complete"):
@@ -138,11 +157,20 @@ def close_gate(data_dir=None, reason="pilot complete"):
     base = _base(data_dir)
     base.mkdir(parents=True, exist_ok=True)
     done = base / DONE_FLAG
-    if not done.exists():
-        done.write_text(json.dumps({"closed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason[:200]}), encoding="utf-8")
-        os.chmod(done, 0o600)
-    for name in (GATE_FLAG, REPLY_ON_FLAG):
-        (base / name).unlink(missing_ok=True)
+    first_error = None
+    for name in (GATE_FLAG, REPLY_ON_FLAG):       # the flags that OPEN things go first, each step on its own: one failure never leaves the other open (audit Phase III M2)
+        try:
+            (base / name).unlink(missing_ok=True)
+        except OSError as exc:
+            first_error = first_error or exc
+    try:
+        if not done.exists():
+            done.write_text(json.dumps({"closed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason[:200]}), encoding="utf-8")
+            os.chmod(done, 0o600)
+    except OSError as exc:
+        first_error = first_error or exc
+    if first_error is not None:
+        raise first_error
     return done
 
 
```

### core/block_detector.py
```diff
(no change since phase-13-done)
```

### tools/open_pilot_gate.py
```diff
diff --git a/tools/open_pilot_gate.py b/tools/open_pilot_gate.py
index 98dff73..88a7657 100644
--- a/tools/open_pilot_gate.py
+++ b/tools/open_pilot_gate.py
@@ -1,7 +1,7 @@
 """Open (or close) the PILOT gate (PILOT_GATE.md, owner decision 17: automatic, no signature). NEVER run by the build on its own.
 
   .venv/bin/python tools/open_pilot_gate.py            # DRY RUN: runs every check, prints the result, writes NOTHING
-  .venv/bin/python tools/open_pilot_gate.py --open     # all checks green -> signed data/PILOT_GATE_OPEN.flag + signed data/REPLY_ON.flag
+  .venv/bin/python tools/open_pilot_gate.py --open     # all checks green -> signed data/PILOT_GATE_OPEN.flag (expires after 6 h); replies stay OFF unless --with-reply (signed REPLY_ON.flag)
   .venv/bin/python tools/open_pilot_gate.py --close    # PILOT_DONE.flag, gate flag and reply switch removed (the pilot is over)
 
 Checks: tags phase-1..12-done; `run_acceptance.py --upto 13` without FAIL; no BLOCKED.flag / KILL_*.flag; no PILOT_DONE.flag; site_lock held by
@@ -9,6 +9,7 @@ claude (acquired here if free); SITE_REAL_BASE_URL set; the reply preflight (too
 (core/site_guard.py): creating the file by hand opens nothing."""
 import argparse
 import hashlib
+import os
 import subprocess
 import sys
 from pathlib import Path
@@ -73,17 +74,22 @@ def check_reply_preflight(data_dir, db_path=None):
     return (not bad, "reply preflight green" if not bad else "reply preflight: " + "; ".join(bad[:3]))
 
 
+def check_env_clean():
+    bad = [k for k in ("DARKWATCH_DISCORD_MODE", "DARKWATCH_LINK_WRAPPER", "DARKWATCH_DISCORD_DRYRUN_FILE") if os.environ.get(k)]
+    return (not bad), ("test/rehearsal switches are unset" if not bad else "unset these before opening the gate: " + ", ".join(bad))
+
+
 def run_checks(data_dir, runner=run, db_path=None, acquire_lock=False):
-    return [("tags", *check_tags(runner)), ("flags", *check_flags(data_dir)), ("real_url", *check_real_url()),
+    return [("env", *check_env_clean()), ("tags", *check_tags(runner)), ("flags", *check_flags(data_dir)), ("real_url", *check_real_url()),
             ("reply_preflight", *check_reply_preflight(data_dir, db_path)), ("acceptance", *check_acceptance(runner)),
             ("site_lock", *check_site_lock(runner, acquire_lock))]
 
 
-def open_gate(data_dir, results, runner=run):
+def open_gate(data_dir, results, runner=run, with_reply=False):
     head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
     info = {"git_head": head, "checks": {name: text for name, ok, text in results}}
     gate = site_guard.write_signed_flag(data_dir, site_guard.GATE_FLAG, info)
-    reply = site_guard.write_signed_flag(data_dir, site_guard.REPLY_ON_FLAG, {"opened_with": head})
+    reply = site_guard.write_signed_flag(data_dir, site_guard.REPLY_ON_FLAG, {"opened_with": head}) if with_reply else None   # D-061: the first pilot never replies
     return gate, reply
 
 
@@ -94,6 +100,7 @@ def main(argv=None, runner=run):
     group = ap.add_mutually_exclusive_group()
     group.add_argument("--open", action="store_true")
     group.add_argument("--close", action="store_true")
+    ap.add_argument("--with-reply", action="store_true", help="ALSO turn the reply switch on (stage 2 of the pilot, a separate owner decision; default: replies stay OFF)")
     args = ap.parse_args(argv)
     data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
     if args.close:
@@ -109,8 +116,8 @@ def main(argv=None, runner=run):
     if not args.open:
         print("all checks green (dry run: nothing written; use --open)")
         return 0
-    gate, reply = open_gate(data_dir, results, runner)
-    print("GATE OPEN:", gate, "| reply switch ON:", reply)
+    gate, reply = open_gate(data_dir, results, runner, with_reply=args.with_reply)
+    print("GATE OPEN:", gate, "| reply switch:", reply or "OFF (replies disabled; --with-reply for stage 2)")
     return 0
 
 
```

### core/config.py
```diff
diff --git a/core/config.py b/core/config.py
index 3e25ea9..7176dc6 100644
--- a/core/config.py
+++ b/core/config.py
@@ -47,8 +47,13 @@ LLM_KNOWN_MODELS = (
 # ACTIVE chain, first = primary (owner decision 2026-10-17, D-015: only models that answered 200 in the
 # owner's live test). Every other known model is STANDBY: re-enable it, or change order/primary,
 # with env DARKWATCH_LLM_CHAIN (comma separated, no code change).
+# D-064 (owner, 2026-10-23, amends D-015/D-017): the active chain AND the sensitive allow-list are these four, in this order; the primary is
+# first. A label produced by any other model is DEGRADED (needs_reanalysis) until the primary re-confirms it.
+LLM_PRIMARY = "nvidia/nemotron-3-super-120b-a12b"
 LLM_ACTIVE_CHAIN_DEFAULT = (
-    "nvidia/nemotron-3-super-120b-a12b",
+    LLM_PRIMARY,
+    "nvidia/nemotron-3-ultra-550b-a55b",
+    "nvidia/nemotron-3.5-lightning-30b-a3b",
     "openai/gpt-oss-20b",
 )
 
@@ -60,6 +65,11 @@ def llm_text_chain():
     return names or LLM_ACTIVE_CHAIN_DEFAULT
 
 
+def llm_primary():
+    """The first model of the active chain: its labels are the reference; anything else is degraded (D-064)."""
+    return llm_text_chain()[0]
+
+
 def llm_standby_models():
     """Known models that are not in the active chain (disabled until re-enabled by config/env)."""
     active = set(llm_text_chain())
@@ -68,11 +78,13 @@ def llm_standby_models():
 
 # D-017 (owner): REAL leak text may go ONLY to models on this allow-list. Others (e.g. gpt-oss-20b) get
 # synthetic / non-sensitive text only. Override with DARKWATCH_LLM_SENSITIVE_ALLOW (comma separated).
-LLM_SENSITIVE_ALLOWLIST_DEFAULT = ("nvidia/nemotron-3-super-120b-a12b",)
+LLM_SENSITIVE_ALLOWLIST_DEFAULT = LLM_ACTIVE_CHAIN_DEFAULT      # D-064: exact names, same order as the chain
 
 
 def llm_sensitive_allowlist():
     raw = os.environ.get("DARKWATCH_LLM_SENSITIVE_ALLOW", "")
+    if raw.strip().lower() in ("none", "-"):      # explicit EMPTY list = no model may ever see real leak text (refuse), like the vision allow-list
+        return ()
     names = tuple(n.strip() for n in raw.split(",") if n.strip())
     return names or LLM_SENSITIVE_ALLOWLIST_DEFAULT
 
@@ -122,15 +134,45 @@ BACKFILL_SLICE_REQUESTS = 40  # at most this many requests per backfill slice be
 
 
 # --- the PILOT inside the monitor (owner, phase 12 review): hard caps, active only with `run_monitor.py --pilot` ----------------
+PILOT_GATE_TTL_S = 6 * 3600     # D-061: a signed gate / reply flag older than this is NOT open (auto-expiry)
 PILOT_MAX_LEAKS = 3  # at most this many leaks stored during the whole pilot
 PILOT_MAX_REQUESTS = 25  # lifetime cap of site reads for the whole pilot (session checks + list pages + threads)
 PILOT_MAX_PAGES = 1  # the pilot reads only the newest list page: it never walks back and never backfills
 
 # --- images of REAL leaks (owner decision 5, D-040): hard caps, every analysis logged ----------------------------------------------
 IMAGE_MAX_PER_LEAK = 3  # images downloaded / enqueued per real leak
+IMAGE_MAX_ATTEMPTS = 3  # worker claims per image (the agent default); after that the image is finished by the local-only fallback (D-062)
 IMAGE_MAX_TOTAL = 9  # lifetime total of real-leak images for the pilot (persisted counter, reset only by the owner)
 IMAGE_LOG_NAME = "image_analysis_log.jsonl"  # append-only, in the data dir; never image bytes, never OCR text
 
 # --- Discord policy (P12-E): immediate alert ONLY for critical Palestine leaks, rate-capped; everything else stays on the dashboard ---
 DISCORD_PALESTINE_MAX_PER_HOUR = 5
 DISCORD_PALESTINE_MAX_PER_DAY = 20
+
+# --- vision policy for REAL leak images (D-059; D-060 pending) -------------------------------------------------------------------
+# The vision proxy is on 127.0.0.1:8082 since 2026-10-22 (8081 is dead: HTTP 402/429). 8082 sits in front of a THIRD-PARTY aggregator: UNTRUSTED for
+# real leak content. Everything is configurable by env, nothing else changes:
+#   DARKWATCH_VISION_PROXY_URL  base URL of the vision proxy (default http://127.0.0.1:8082/v1)
+#   DARKWATCH_VISION_ASK        comma list of model names ASKED, in order (default: the allow-list)
+#   DARKWATCH_VISION_ALLOW      comma list of RETURNED model names that may see a REAL leak image. EMPTY BY DEFAULT: the owner records it in D-060.
+#                               While it is empty no real-leak image is processed at all (an empty allow-list in the agent would mean "no policy").
+VISION_PROXY_URL = os.environ.get("DARKWATCH_VISION_PROXY_URL", "http://127.0.0.1:8082/v1")
+# D-060 (owner, 2026-10-22): 8082 replaces 8081 for real leak images under OWNER_DECISIONS #5, the owner knowingly accepts the upstream aggregator.
+# Exact RETURNED names (probe: returned == requested), in order: primary, fallback 1, fallback 2. Env DARKWATCH_VISION_ALLOW overrides; the value
+# "none" (or "-") means an EMPTY list = no model may ever see a real image (the local-only read path is used instead).
+VISION_ALLOWED_DEFAULT = ("MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6")
+
+
+def vision_allowlist():
+    raw = os.environ.get("DARKWATCH_VISION_ALLOW", "").strip()
+    if raw.lower() in ("none", "-"):
+        return ()
+    names = tuple(n.strip() for n in raw.split(",") if n.strip())
+    return names or VISION_ALLOWED_DEFAULT
+
+
+def vision_chain():
+    raw = os.environ.get("DARKWATCH_VISION_ASK", "")
+    names = tuple(n.strip() for n in raw.split(",") if n.strip())
+    allowed = vision_allowlist()
+    return tuple(n for n in names if n in allowed) if names else allowed      # never ask a model outside the allow-list (audit M1)
```

### core/request_budget.py
```diff
diff --git a/core/request_budget.py b/core/request_budget.py
index 6234bba..b9a4e53 100644
--- a/core/request_budget.py
+++ b/core/request_budget.py
@@ -123,6 +123,16 @@ def total_used(data_dir, kind):
         conn.close()
 
 
+def reset_total_prefix(data_dir, prefix):
+    """Delete every lifetime counter whose kind starts with `prefix` (e.g. the per-leak image counters)."""
+    conn = _connect(data_dir)
+    try:
+        conn.execute("CREATE TABLE IF NOT EXISTS lifetime_counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL)")
+        conn.execute("DELETE FROM lifetime_counters WHERE kind LIKE ? ESCAPE '\\'", (prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%',))
+    finally:
+        conn.close()
+
+
 def reset_total(data_dir, kind):
     conn = _connect(data_dir)
     try:
```

### core/fetch.py
```diff
(no change since phase-13-done)
```

### core/rate_limiter.py
```diff
(no change since phase-13-done)
```

### core/scheduler.py
```diff
(no change since phase-13-done)
```

### core/agent_runner.py
```diff
diff --git a/core/agent_runner.py b/core/agent_runner.py
index 5924280..104c398 100644
--- a/core/agent_runner.py
+++ b/core/agent_runner.py
@@ -17,6 +17,7 @@ import time
 from dataclasses import dataclass, field
 from datetime import datetime, timezone
 from pathlib import Path
+from urllib.parse import urlparse
 
 from core import block_detector, config, db, site_guard
 
@@ -51,7 +52,29 @@ def agent_root(agent):
     return root
 
 
-def worker_env(data_dir=None, *, external_vision=False, allow_tier2=False):
+def vision_policy_installed():
+    """True when the agent carries the image vision policy patch (agent_patches/image_vision_policy.patch applied by the owner). Looks at the
+    agent's source TEXT only (never imports it)."""
+    root = db._agents_dir() / "image_agent"
+    try:
+        return ("DARKWATCH_VISION_STRICT" in (root / "agent.py").read_text(encoding="utf-8")
+                and "DARKWATCH_VISION_ALLOW" in (root / "core" / "llm_client.py").read_text(encoding="utf-8")
+                and "parse_read_confidence" in (root / "core" / "vision_steps.py").read_text(encoding="utf-8"))
+    except OSError:
+        return False
+
+
+def local_only_installed():
+    """True when the agent carries patch 3 (local-only mode + purpose preamble). Source text only."""
+    root = db._agents_dir() / "image_agent"
+    try:
+        return ("DARKWATCH_VISION_LOCAL_ONLY" in (root / "agent.py").read_text(encoding="utf-8")
+                and "PURPOSE_PREAMBLE" in (root / "core" / "vision_steps.py").read_text(encoding="utf-8"))
+    except OSError:
+        return False
+
+
+def worker_env(data_dir=None, *, external_vision=False, allow_tier2=False, strict_vision=False, local_only=False):
     data_dir = Path(data_dir) if data_dir else config.DATA_DIR
     env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TESSDATA_PREFIX") if k in os.environ}
     env["PYTHONDONTWRITEBYTECODE"] = "1"
@@ -59,6 +82,15 @@ def worker_env(data_dir=None, *, external_vision=False, allow_tier2=False):
     env["DARKWATCH_LLM_BASE_URL"] = config.LLM_PROXY_URL
     vision_allowed = bool(external_vision and site_guard.gate_open(data_dir))
     env["DARKWATCH_EXTERNAL_VISION"] = "1" if vision_allowed else "0"
+    if strict_vision:  # REAL leak images (D-059): strict agent mode + allow-lists of RETURNED names, nothing outside them is ever used
+        names = ",".join(config.vision_allowlist())
+        env.update({"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_VISION_ALLOW": names, "DARKWATCH_PRIMARY_VISION_CHAIN": ",".join(config.vision_chain()),
+                    "DARKWATCH_PRIMARY_BASE_URL": config.VISION_PROXY_URL,
+                    "DARKWATCH_TEXT_CHAIN": ",".join(config.llm_sensitive_allowlist()), "DARKWATCH_TEXT_ALLOW": ",".join(config.llm_sensitive_allowlist())})
+    if local_only:  # empty allow-list: NO model may see the image; Tesseract + deterministic cues only (agent patch 3)
+        env.update({"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_VISION_LOCAL_ONLY": "1", "DARKWATCH_EXTERNAL_VISION": "0"})
+        for k in ("DARKWATCH_VISION_ALLOW", "DARKWATCH_PRIMARY_VISION_CHAIN", "DARKWATCH_PRIMARY_BASE_URL"):
+            env.pop(k, None)
     if allow_tier2:
         env.update({k: os.environ[k] for k in TIER2_KEYS if k in os.environ})
     return env
@@ -81,12 +113,90 @@ def _parse(stdout):
     return items, summary
 
 
-def run_worker(agent, db_path, *, args=("--once",), data_dir=None, timeout=None, external_vision=False, allow_tier2=False, runner=subprocess.run):
-    """One worker invocation (blocking). Raises Blocked/Kill errors BEFORE starting if a stop flag exists."""
+class RealImagesRefused(AgentRunnerError):
+    """Images of REAL leaks are pending but the pilot gate is closed: the image worker is not started (the agent's fallback would send every
+    image to the regular proxy 8080 even with DARKWATCH_EXTERNAL_VISION=0, measured in tools/image_agent_e2e.py)."""
+
+
+def real_images_pending(db_path):
+    """Number of images the worker could pick up (status NULL or a stale in_progress) that are NOT provably loopback: a leak that does not
+    exist, a non-numeric / unicode-digit leak id, a NULL or non-loopback thread URL all count as REAL. A database error counts as 'real' too
+    (fail closed). A missing database file has nothing to process."""
+    import sqlite3
+    path = Path(db_path)
+    if not path.is_file():
+        return 0
+    try:
+        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
+        try:
+            rows = conn.execute("SELECT i.leak_id, COALESCE(l.raw_url, e.raw_url) FROM leak_images i "
+                                "LEFT JOIN leaks l ON l.id = CASE WHEN i.leak_id GLOB '[0-9]*' AND i.leak_id NOT GLOB '*[^0-9]*' THEN CAST(i.leak_id AS INTEGER) END "
+                                "LEFT JOIN leaks e ON e.external_id = i.leak_id AND l.id IS NULL "          # a leak id that is the leak's external id (synthetic rows)
+                                "WHERE i.status IS NULL OR i.status = 'in_progress'").fetchall()
+        finally:
+            conn.close()
+    except sqlite3.Error:
+        return 1
+    return sum(1 for (_lid, url) in rows if not url or not site_guard.is_loopback_host(urlparse(url).hostname))
+
+
+def leak_is_real(conn, leak_id):
+    """Same rule as real_images_pending for ONE image row: not provably loopback (unknown leak, odd id, NULL / non-loopback url) = real."""
+    row = conn.execute("SELECT COALESCE(l.raw_url, e.raw_url) FROM (SELECT ? AS lid) i "
+                       "LEFT JOIN leaks l ON l.id = CASE WHEN i.lid GLOB '[0-9]*' AND i.lid NOT GLOB '*[^0-9]*' THEN CAST(i.lid AS INTEGER) END "
+                       "LEFT JOIN leaks e ON e.external_id = i.lid AND l.id IS NULL", (str(leak_id),)).fetchone()
+    url = row[0] if row else None
+    return not url or not site_guard.is_loopback_host(urlparse(url).hostname)
+
+
+def _vision_proxy_ok():
+    host_ok = site_guard.is_loopback_host(urlparse(config.VISION_PROXY_URL).hostname)
+    try:
+        port = urlparse(config.VISION_PROXY_URL).port
+    except ValueError:
+        return False
+    return host_ok and port not in (8080, 8081, config.DASHBOARD_PORT)       # never the NVIDIA proxy (text allow-list only) nor the dead proxy; the aggregator is the vision route
+
+
+def _guard_real_images(agent, db_path, args, data_dir):
+    """Returns None (no real images), "strict" (real-leak images pending: allow-listed models only) or "local_only" (the allow-list is EMPTY: no model at
+    all). EVERY invocation except exactly --stats / --requeue-retryable is guarded (the worker defaults to --once when no mode is given)."""
+    if agent != "image" or (args and args[0] in ("--stats", "--requeue-retryable") and not {"--once", "--loop"} & set(args)) or not real_images_pending(db_path):
+        return None
+    if not site_guard.gate_open(data_dir):
+        raise RealImagesRefused("real-leak images are pending and the pilot gate is closed: the image worker is not started")
+    if not config.vision_allowlist():
+        if not local_only_installed():
+            raise RealImagesRefused("real-leak images are pending, the vision allow-list is EMPTY and the agent lacks the local-only mode (agent_patches/image_vision_policy3.patch): not started")
+        return "local_only"
+    if not _vision_proxy_ok():
+        raise RealImagesRefused("the vision proxy URL is not a loopback address or is 8080/8081: real-leak images are not sent there")
+    if not vision_policy_installed():
+        raise RealImagesRefused("real-leak images are pending but the agent does not carry the vision policy patch (agent_patches/image_vision_policy.patch): not started")
+    return "strict"
+
+
+def run_worker(agent, db_path, *, args=("--once",), data_dir=None, timeout=None, external_vision=False, allow_tier2=False, runner=subprocess.run,
+               force_local_only=False):
+    """One worker invocation (blocking). Raises Blocked/Kill errors BEFORE starting if a stop flag exists.
+    force_local_only (core/image_fallback.py only): the image worker runs WITHOUT any model (Tesseract + cues) on a scratch database; the caller has already
+    checked the gate for the real rows. Needs agent patch 3."""
     block_detector.guard_all_flags(data_dir)
+    if force_local_only:
+        if agent != "image" or not local_only_installed():
+            raise RealImagesRefused("the local-only mode needs the image agent with agent_patches/image_vision_policy3.patch")
+        strict = "local_only"
+    else:
+        strict = _guard_real_images(agent, db_path, args, data_dir)
     root = agent_root(agent)
     cmd = [worker_python(), "tools/worker.py", "--db", str(db_path), *args]
-    proc = runner(cmd, cwd=str(root), env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2), capture_output=True, text=True,
+    wrapper = os.environ.get("DARKWATCH_LINK_WRAPPER", "").strip() if agent == "link" else ""
+    if wrapper and site_guard.gate_open(data_dir):     # an operator wrapper (sandbox / test fakes) is never allowed while the pilot gate is open (audit M5)
+        raise AgentRunnerError("DARKWATCH_LINK_WRAPPER is set while the pilot gate is open: unset it (it could replace the real Tier2 providers)")
+    if wrapper:                                  # e.g. `unshare -rn` (no network at all) or tools/link_sandbox.py: a command PREFIX for the link worker only
+        import shlex
+        cmd = [*shlex.split(wrapper), *cmd]
+    proc = runner(cmd, cwd=str(root), env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=(strict == "strict"), local_only=(strict == "local_only")), capture_output=True, text=True,
                   timeout=timeout)
     items, summary = _parse(proc.stdout)
     return WorkerResult(agent, proc.returncode, items, summary, (proc.stderr or "")[-400:])
@@ -131,13 +241,16 @@ def handle_result(conn, result):
 def start_loop(agent, db_path, *, data_dir=None, sleep=30, external_vision=False, allow_tier2=False):
     """Start a --loop worker as a child process (own session). Stop it with stop_loop()."""
     block_detector.guard_all_flags(data_dir)
+    if agent == "image":      # the guard (gate, flags, allow-list) is evaluated once per start: a loop would keep running after a gate expiry / new real images (audit H1)
+        raise AgentRunnerError("the image worker never runs as a loop: call run_worker(--once) repeatedly, it re-checks the gate and the flags every time")
+    strict = _guard_real_images(agent, db_path, ("--loop",), data_dir)
     root = agent_root(agent)
     log_dir = Path(data_dir) if data_dir else config.DATA_DIR
     log_dir.mkdir(parents=True, exist_ok=True)
     out = open(log_dir / f"agent_{agent}_worker.log", "ab")  # a file, not a pipe: nobody has to drain it, the worker never blocks on a full pipe
     try:
         return subprocess.Popen([worker_python(), "tools/worker.py", "--db", str(db_path), "--loop", "--sleep", str(sleep)], cwd=str(root),
-                                env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2), stdout=out,
+                                env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=(strict == "strict"), local_only=(strict == "local_only")), stdout=out,
                                 stderr=subprocess.STDOUT, start_new_session=True)
     finally:
         out.close()
```

### core/discord_notify.py
```diff
diff --git a/core/discord_notify.py b/core/discord_notify.py
index 9e0ac52..29cff4f 100644
--- a/core/discord_notify.py
+++ b/core/discord_notify.py
@@ -36,7 +36,18 @@ def _default_sender(url, content):
 
 
 def send_alert_status(message, *, sender=None, webhook_url=None):
-    """Send `message` as is. Returns (ok, detail); detail is 'HTTP <code>' or an exception class name."""
+    """Send `message` as is. Returns (ok, detail); detail is 'HTTP <code>' or an exception class name.
+    DARKWATCH_DISCORD_MODE=dryrun (rehearsals): the message is appended to DARKWATCH_DISCORD_DRYRUN_FILE (if set) and NOTHING is sent; .env is not even read."""
+    if os.environ.get("DARKWATCH_DISCORD_MODE", "").strip().lower() == "dryrun" and sender is None and webhook_url is None:
+        from core import site_guard
+        if site_guard.gate_open(None):        # a dry-run left in the environment must never swallow a REAL alert while the pilot gate is open (audit M4)
+            log.warning("DARKWATCH_DISCORD_MODE=dryrun is set while the pilot gate is open: the alert was NOT delivered")
+            return False, "dry-run refused: gate open"
+        target = os.environ.get("DARKWATCH_DISCORD_DRYRUN_FILE")
+        if target:
+            with open(target, "a", encoding="utf-8") as fh:
+                fh.write(message + "\n")
+        return True, "dry-run"
     load_dotenv(config.ROOT / ".env")
     url = webhook_url or os.environ.get(WEBHOOK_ENV, "").strip()
     if not url and sender is None:
```

### core/image_fetch.py
```diff
diff --git a/core/image_fetch.py b/core/image_fetch.py
index 6944012..b7ad51a 100644
--- a/core/image_fetch.py
+++ b/core/image_fetch.py
@@ -1,7 +1,7 @@
 """Images of leaks: download (guarded, capped) and enqueue for the ImageAgent worker (D-040, owner decision 5).
 
 Rules enforced in code BEFORE anything is downloaded or sent anywhere:
-  * a REAL leak (thread URL not on loopback) gets at most IMAGE_MAX_PER_LEAK (3) images, and the pilot at most IMAGE_MAX_TOTAL (9) in
+  * a REAL leak (thread URL not on loopback) gets at most IMAGE_MAX_PER_LEAK (3) download ATTEMPTS (failures count), and the pilot at most IMAGE_MAX_TOTAL (9) in
     total (persisted counter in request_budget.db; only the owner resets it). Mock / synthetic leaks (loopback) are not capped.
   * every decision is appended to data/image_analysis_log.jsonl: ts, leak_id, image_ref (a hash of the URL, never the URL or bytes),
     route, status, duration. Never image bytes, never OCR text.
@@ -64,20 +64,21 @@ def images_used_total(data_dir=None):
 
 def reset_image_total(data_dir=None):
     request_budget.reset_total(data_dir, TOTAL_KEY)
+    request_budget.reset_total_prefix(data_dir, "image_leak:")
 
 
 def _route():
-    """Where the image analysis would go: the primary proxy (8081) only when external vision is explicitly on, else local OCR only."""
-    return "proxy8081" if os.environ.get("DARKWATCH_EXTERNAL_VISION") == "1" else "local_only"
+    """The route the worker will use (audit M2): "vision_allowlist" = the allow-listed models on the vision proxy, "local_only" = no model call (empty allow-list)."""
+    return "vision_allowlist" if config.vision_allowlist() else "local_only"
 
 
 def enqueue_images(conn, leak_id, leak_url, image_urls, *, data_dir=None, found_in="visible", session=None, fetcher=None):
     """Download (within the caps) and enqueue the images of one leak. Returns a dict of counts. A failed image never stops the others.
     `fetcher(url) -> (bytes, ext)` is replaceable for tests; the default is the guarded fetch_image_bytes."""
     data_dir = Path(data_dir) if data_dir else config.DATA_DIR
-    real = is_real_leak(leak_url)
+    real = is_real_leak(leak_url) or any(is_real_leak(u) for u in image_urls)      # an image on a non-loopback host is real whatever the leak URL says (audit M3)
     fetcher = fetcher or (lambda u: fetch.fetch_image_bytes(u, session=session, data_dir=data_dir))
-    existing = conn.execute("SELECT COUNT(*) FROM leak_images WHERE leak_id = ?", (str(leak_id),)).fetchone()[0]
+    leak_key = f"image_leak:{leak_id}"  # ATTEMPTS per leak (a failed download counts too), persisted
     result = {"enqueued": 0, "refused_cap": 0, "failed": 0}
     seen = set()
     for url in image_urls:
@@ -85,15 +86,16 @@ def enqueue_images(conn, leak_id, leak_url, image_urls, *, data_dir=None, found_
         if url in seen:
             continue
         seen.add(url)
-        if real and (existing + result["enqueued"] >= config.IMAGE_MAX_PER_LEAK):
+        if real and request_budget.total_used(data_dir, leak_key) >= config.IMAGE_MAX_PER_LEAK:
             log_event(data_dir, leak_id, ref, _route(), "refused_cap_per_leak")
             result["refused_cap"] += 1
             continue
         if real:
             try:
-                request_budget.charge_total(data_dir, TOTAL_KEY, config.IMAGE_MAX_TOTAL)  # counts the image BEFORE it is fetched (fail closed)
+                request_budget.charge_total(data_dir, TOTAL_KEY, config.IMAGE_MAX_TOTAL)  # counts the ATTEMPT before it is fetched (fail closed)
+                request_budget.charge_total(data_dir, leak_key, config.IMAGE_MAX_PER_LEAK)
             except request_budget.PilotCapReached:
-                log_event(data_dir, leak_id, ref, _route(), "refused_cap_total")
+                log_event(data_dir, leak_id, ref, _route(), "refused_cap_total_or_leak")
                 result["refused_cap"] += 1
                 continue
         start = time.monotonic()
```
