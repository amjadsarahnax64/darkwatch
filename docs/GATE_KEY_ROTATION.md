# Rotating the gate key (D-103) - commands for the OWNER

Why: `data/.gate_key` (the HMAC key of the signed gates) was committed by accident in `c79da56` and is on `origin/main`. The repo is private and nothing else secret is in it, but the key is treated as burned. A rotation makes the published key useless **without rewriting history**: every signed flag (`PILOT_GATE_OPEN.flag`, `SESSION_GATE_OPEN.flag`, `REPLY_ON.flag`) is bound to the key, so a flag forged or copied with the old key is rejected after the rotation. `PILOT_DONE.flag` and `SESSION_DONE.flag` are plain files (not signed) and are not affected.
I (the builder) never read the old or the new key. The tool below creates the new key with the same code that creates it on the first signed write: `secrets.token_bytes(32)`, `O_EXCL`, mode 0600, inside `data/` (ignored by git). The old key is MOVED to a directory of yours outside the repository.

All commands from `cd /home/Tesla/DarkWebProject/build_claude`.

## 0. Preconditions
```bash
pgrep -af "run_session|run_monitor"          # nothing running
ls data/*.flag                                # only PILOT_DONE.flag and SESSION_DONE.flag (NO SESSION_GATE_OPEN.flag / PILOT_GATE_OPEN.flag / REPLY_ON.flag)
git status --short                            # clean
```
If a gate is open the tool refuses; close it first (`.venv/bin/python tools/open_pilot_gate.py --session --close`).

## 1. FIRST stop tracking the key and the lock file (history is NOT rewritten)
```bash
git rm --cached data/.gate_key data/monitor.lock
git status --short                            # expect exactly: D  data/.gate_key and D  data/monitor.lock (the .gitignore entries are already committed); NO untracked key
git commit -m "untrack the gate key and the monitor lock (key rotated, old key burned)"
git ls-files data                             # expect: data/.gitkeep and data/PILOT_DONE.flag only
```
This comes BEFORE the rotation: while `data/.gate_key` is tracked, rotating would turn the NEW key into a modified tracked file that a `git add -A` / commit would publish. The tool refuses to rotate while the key is tracked. Do NOT run `git add -A` before this step is committed. The files stay on disk; only the index changes. The old key remains in git history and on the remote: that is why the rotation (step 3) matters; it is useless after it.


## 2. Dry run (changes nothing)
```bash
.venv/bin/python tools/rotate_gate_key.py --archive-dir ~/darkwatch_burned_keys
```
Expected: `current key: present, fingerprint <12 hex>` and `DRY RUN: nothing was changed. It would be moved to the archive and replaced.`

## 3. Rotate
```bash
.venv/bin/python tools/rotate_gate_key.py --archive-dir ~/darkwatch_burned_keys --apply
ls -l ~/darkwatch_burned_keys data/.gate_key
```
Expected: `old key moved to /home/<you>/darkwatch_burned_keys/gate_key.burned-<time> (mode 0600)`, `new key created: ... (mode 0600, 32 bytes), fingerprint <other 12 hex> (old <12 hex>)`. The archive directory is mode 700; `data/.gate_key` is `-rw-------` and 32 bytes. The tool refuses if the archive is inside the repository or `data/`, or if a signed flag is open. Keep the burned key somewhere safe or delete it later; it is only useful to prove the rotation below.

## 4. Prove old signed flags are rejected and the new key works
```bash
.venv/bin/python tools/rotate_gate_key.py --verify --old-key ~/darkwatch_burned_keys/gate_key.burned-*
```
(the glob must match exactly one file). Expected: all lines `PASS`: the current key is a regular owner-only 32-byte file; old and new differ; a flag signed with the OLD key validates under the old key (test setup is sound); **that OLD-signed flag is REJECTED under the NEW key**; the NEW key signs and validates a flag; no signed flag is open. It works in a temporary directory and writes nothing into `data/`.

## 5. The gate dry run still passes
```bash
.venv/bin/python tools/open_pilot_gate.py --session
```
Expected: every line `[OK]` and `all checks green (dry run: nothing written; use --open)` (it runs `acceptance --upto 13`, a few minutes). With no key on disk the code simply creates a new one at the next `--open`; with the new key in place the dry run does not need it. To see the new key in use end to end: open and close a session gate and check that it validates (`--session --open` then `--session --close`), only when you really want to run a session.

## 6. Push (your decision)
```bash
git push
```
After the push the remote tree no longer contains the key in its latest commit, but the OLD key is in history (burned, useless).

## What this does not do
- It does not remove the old key from git history or from clones that already fetched it.
- It does not touch `PILOT_DONE.flag` (tracked, unchanged) or any ledger.
- Signed flags written before the rotation (none are open now) stop validating: open a new session gate with `open_pilot_gate.py --session --open` as usual.
