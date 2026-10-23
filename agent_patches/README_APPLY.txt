image_vision_policy.patch  (D-059, owner-approved option C)  -- NOT applied by the builder. The OWNER applies it:

  cd /home/Tesla/DarkWebProject/agents
  chmod -R u+w image_agent                                              # agents/ is read-only (0444): the owner unlocks it first
  patch -p1 --dry-run < ../build_claude/agent_patches/image_vision_policy.patch      # must print "checking file" x6, no FAILED
  patch -p1 < ../build_claude/agent_patches/image_vision_policy.patch
  # run the new test with the project interpreter (no network, no proxy):
  cd image_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_vp.db ../../build_claude/.venv/bin/python tests/test_vision_policy.py   # expect 20/20 passed
  cd /home/Tesla/DarkWebProject
  cp agents/MANIFEST.sha256 /tmp/agents_MANIFEST.before                  # backup OUTSIDE agents/ (an extra file inside would fail G2)
  python3 scripts/make_manifests.py /home/Tesla/DarkWebProject           # rewrites spec/, agents/ and supervisor/context_manifest manifests
  python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify  # expect: ok x3 (the spec and context manifests come out unchanged)
  chmod -R a-w agents                                                    # lock it again (optional, as before)
  # then tell the builder: "applied"
Files changed by the patch (6): image_agent/agent.py, core/llm_client.py, core/vision_steps.py, README.md, tests/run_all.py, tests/test_vision_policy.py (new).
Acceptance after applying: G2 (agents byte-identical to MANIFEST) FAILS until make_manifests is run, then PASSES; G8 (no agent code in the build) passes
(the patch is not a .py file and has no image_agent path component); G9 (no in-process agent import) and G10 (build never writes analysis columns) are
unaffected. To undo: patch -R -p1 with the same file, then make_manifests again.

--- PATCH 2: image_ocr_union.patch (small, applies ON TOP of image_vision_policy.patch; same procedure) ---
In strict mode the success path now keeps the local Tesseract text in the `vision_text` column (next to the model transcript in `extracted_text`), so
core/image_results.py can build the union and measure the disagreement. 2 files: image_agent/agent.py (+~25 lines: OCR text in vision_text; two models that agree against Tesseract are trusted), image_agent/tests/test_vision_policy.py (+3 checks; 22/22).
  cd /home/Tesla/DarkWebProject/agents && chmod -R u+w image_agent
  patch -p1 --dry-run < ../build_claude/agent_patches/image_ocr_union.patch && patch -p1 < ../build_claude/agent_patches/image_ocr_union.patch
  cd image_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_vp.db ../../build_claude/.venv/bin/python tests/test_vision_policy.py      # expect 22/22
  cd /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify && chmod -R a-w agents
Until it is applied the post-worker layer still works (it unions what exists: transcript only) and nothing else depends on it.

--- PATCH 3: image_vision_policy3.patch (applies ON TOP of patches 1 and 2; D-060) ---
(1) THREE allow-listed models in order (primary, fallback 1, fallback 2), each at most twice; (2) after a REFUSAL or masked text (`refused`, `[?]` placeholders) ONE retry on the
same model with the fixed honest purpose statement (constant PURPOSE_PREAMBLE in core/vision_steps.py; nothing from an image / transcript / model / env can change it); then the next
model; then Tesseract; then `unreadable`; (3) LOCAL-ONLY mode (DARKWATCH_VISION_LOCAL_ONLY=1, set by core/agent_runner.py when the allow-list is empty): no model call at all, Tesseract
(ara+eng) + deterministic Palestine cues, weak text -> unreadable (never "not Palestine"); (4) all models down: the row stays failed+retryable but hands over the local OCR text and cues.
3 files: image_agent/agent.py, core/vision_steps.py, tests/test_vision_policy.py (37 checks).
  cd /home/Tesla/DarkWebProject/agents && chmod -R u+w image_agent
  patch -p1 --dry-run < ../build_claude/agent_patches/image_vision_policy3.patch      # expect "checking file" x3, no FAILED
  patch -p1 < ../build_claude/agent_patches/image_vision_policy3.patch
  cd image_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_vp.db ../../build_claude/.venv/bin/python tests/test_vision_policy.py      # expect 37/37 passed
  cd /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify && chmod -R a-w agents
Verified by the builder on a TEMP COPY of agents/ (never in ../agents). Until it is applied, the agent keeps working with patches 1+2 (2 models, no preamble); with an EMPTY allow-list
real-leak images are REFUSED (the local-only mode needs patch 3).

--- PATCH 4: link_shortener_policy.patch (LinkAgent; D-067) ---
Owner decision: a URL shortener or a redirect-looking URL is NEVER benign, whatever Tier2 says. The agent still analyses it normally (never fetches it); with this patch the STORED verdict
is capped at suspicious (malicious stays malicious) and needs_manual_review=1. 2 files: link_agent/agent.py (helper + hook after the Tier2 aggregation), link_agent/tests/test_shortener_policy.py (new).
DarkWatch already enforces the rule WITHOUT this patch in its own layer (core/link_policy.py + link_review table + effective verdict + Needs attention + link_is_safe); the patch makes the agent's own
column agree.
  cd /home/Tesla/DarkWebProject/agents && chmod -R u+w link_agent
  patch -p1 --dry-run < ../build_claude/agent_patches/link_shortener_policy.patch      # expect "checking file" x2, no FAILED
  patch -p1 < ../build_claude/agent_patches/link_shortener_policy.patch
  cd link_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_lp.db ../../build_claude/.venv/bin/python tests/test_shortener_policy.py      # expect ALL PASSED (13 checks)
  cd /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify && chmod -R a-w agents
Verified by the builder on a TEMP COPY of agents/ (never in ../agents): the 4 existing LinkAgent test files that were run (dry_run, db_writer, tier2_runner, quarantine) still pass.
