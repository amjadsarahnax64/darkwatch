"""Re-evaluate stored leaks whose text carries the site's hidden-content placeholder (D-077, D-081). No site contact, no .env.

  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db                              # DRY RUN (default): lists what it would do, writes nothing, no model call
  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db --apply                      # writes the code-only row of leaks with NOTHING visible (no title, no text); no model call
  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db --use-model --leak t-106363  # DRY RUN of the model analysis of ONE leak
  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db --use-model --apply --leak t-106363   # REAL model call(s) (text chain through the model ledger and its caps)

Actions per leak: nothing_visible (code-only row), needs_model (placeholder + a title / visible text and no analysis yet), code_only_analysis (an earlier code-only row; the model
analysis is added as the newest row), placeholder_plus_content / already_analysed (a model already saw it: never touched). With --use-model the model judges only the VISIBLE part
(title, visible text, author, date, URL words; the notice itself is never sent) and the stored analysis is marked PARTIAL. Idempotent: a leak a model already analysed is skipped.
`--leak` takes a leak id or its external id (e.g. t-106363) and can be repeated; without it every eligible leak is processed."""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db, hidden_placeholder, leak_analyzer, watchlist  # noqa: E402


def classify(conn, only=None):
    """[(leak_id, external_id, title, action)]."""
    out = []
    for leak in conn.execute("SELECT id, external_id, title, description FROM leaks ORDER BY id"):
        if only and str(leak["id"]) not in only and leak["external_id"] not in only:
            continue
        if not hidden_placeholder.detect(leak["description"]):
            continue
        row = conn.execute("SELECT model_used, category FROM leak_analysis WHERE leak_id = ? AND pass_type = 'preliminary' ORDER BY analyzed_at DESC, id DESC LIMIT 1", (leak["id"],)).fetchone()
        if row is None:
            action = "nothing_visible" if hidden_placeholder.nothing_visible(leak["title"], leak["description"]) else (
                "needs_model" if hidden_placeholder.only_placeholder(leak["title"], leak["description"]) else "placeholder_plus_content")
        elif row["model_used"] is None and row["category"] == "hidden content only":
            action = "code_only_analysis"
        else:
            action = "already_analysed"
        out.append((leak["id"], leak["external_id"], leak["title"], action))
    return out


def show_analysis(conn, leak_id):
    row = conn.execute("SELECT * FROM leak_analysis WHERE leak_id = ? ORDER BY analyzed_at DESC, id DESC LIMIT 1", (leak_id,)).fetchone()
    status = conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (leak_id,)).fetchone()
    if row is None:
        return "no analysis row"
    return (f"category={row['category']!r} geo={row['geo_classification']} severity={row['severity_score']} palestine_confidence={row['palestine_confidence']} "
            f"model_used={row['model_used']} needs_reanalysis={row['needs_reanalysis']} partial_marker={hidden_placeholder.is_partial_summary(row['summary'])} "
            f"summary_chars={len(row['summary'] or '')} reply_status={status[0]} reply_layer={status[1]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    ap.add_argument("--use-model", action="store_true", help="analyse the VISIBLE part with the text model (real calls with --apply)")
    ap.add_argument("--apply-partial-rule", action="store_true", help="D-089: list (dry run) or, with --apply, QUEUE the already-archived hidden-content leaks whose visible part names no clear non-Palestinian geography")
    ap.add_argument("--leak", action="append", help="leak id or external id (repeatable)")
    args = ap.parse_args(argv)
    if not Path(args.db).is_file():
        print("database not found:", args.db)
        return 2
    only = set(args.leak) if args.leak else None
    conn = db.connect(args.db) if args.apply else sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = classify(conn, only)
    for leak_id, ext, title, action in rows:
        print(f"leak {leak_id} ({ext}): {action}  ({(title or '')[:60]!r})")
    if not rows:
        print("no matching leak carries the hidden-content placeholder")
    if args.apply_partial_rule:
        entries = watchlist.load_entries(conn)
        todo_q = []
        for leak in conn.execute("SELECT * FROM leaks ORDER BY id"):
            if only and str(leak["id"]) not in only and leak["external_id"] not in only:
                continue
            verdict = leak_analyzer.stored_partial_rule(conn, leak, entries)
            if verdict is None:
                continue
            print(f"leak {leak['id']} ({leak['external_id']}): partial rule -> {verdict[0]}  (countries {verdict[1]})")
            if verdict[0] == "queue":
                todo_q.append(leak["id"])
        print(f"{'APPLY' if args.apply else 'DRY RUN'}: {len(todo_q)} leak(s) {'queued' if args.apply else 'would be queued'} (layer d_partial)")
        if args.apply:
            with conn:
                for lid in todo_q:
                    conn.execute("UPDATE leaks SET hidden_content_status = 'queued', reply_layer = 'd_partial' WHERE id = ? AND hidden_content_status = 'skipped_low_interest'", (lid,))
        return 0
    code = [r for r in rows if r[3] == "nothing_visible"]
    model = [r for r in rows if r[3] in ("needs_model", "code_only_analysis")]
    if not args.apply:
        print(f"DRY RUN: {len(code)} leak(s) would get the code-only row (nothing visible); " + (f"{len(model)} leak(s) would be analysed by the MODEL on the visible part (1 call each, more on fallback)"
              if args.use_model else f"{len(model)} leak(s) need a model analysis (use --use-model; the normal analysis run also does it)") + ". Use --apply to write.")
        return 0
    entries = watchlist.load_entries(conn)
    for leak_id, _ext, _title, _action in code:
        leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (leak_id,)).fetchone()
        leak_analyzer.analyze_placeholder_only(conn, leak, entries)
        print(f"leak {leak_id}: code-only row written (no model) -> {show_analysis(conn, leak_id)}")
    if args.use_model:
        os.environ["DARKWATCH_MODEL_PURPOSE"] = "hidden-only visible-part analysis (tools/reevaluate_hidden.py)"       # the label in the model ledger
        for leak_id, _ext, _title, _action in model:
            leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (leak_id,)).fetchone()
            outcome = leak_analyzer.reanalyze_code_only(conn, leak, entries)
            print(f"leak {leak_id}: outcome={outcome.status} {outcome.reason[:80]} -> {show_analysis(conn, leak_id)}")
    print(f"APPLIED: {len(code)} code-only, {len(model) if args.use_model else 0} model")
    return 0


if __name__ == "__main__":
    sys.exit(main())
