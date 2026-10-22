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
