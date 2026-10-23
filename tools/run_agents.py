"""Run the ImageAgent / LinkAgent workers as separate processes against darkwatch.db (manual start). See core/agent_runner.py.

  .venv/bin/python tools/run_agents.py --db data/darkwatch.db --agent both --once      # drain both queues, raise alerts on trouble
  .venv/bin/python tools/run_agents.py --db data/darkwatch.db --agent image --stats
  .venv/bin/python tools/run_agents.py --db data/darkwatch.db --agent link --requeue   # maintenance: retryable rows back to the queue
Synthetic data only until the pilot; real images go to a vision model only through the proxy and only when the pilot gate is open
(--external-vision AND PILOT_GATE_OPEN.flag). LinkAgent Tier2 provider keys are passed only with --allow-tier2."""
import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import agent_runner, block_detector, db  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--data-dir")
    ap.add_argument("--agent", choices=["image", "link", "both"], default="both")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--stats", action="store_true")
    mode.add_argument("--requeue", action="store_true")
    ap.add_argument("--external-vision", action="store_true")
    ap.add_argument("--allow-tier2", action="store_true")
    ap.add_argument("--timeout", type=float, default=1800)
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else Path(args.db).parent
    db.migrate_if_needed(args.db)
    conn = db.connect(args.db)
    code = 0
    try:
        for agent in (["image", "link"] if args.agent == "both" else [args.agent]):
            kw = dict(data_dir=data_dir, timeout=args.timeout, external_vision=args.external_vision, allow_tier2=args.allow_tier2)
            try:
                if args.stats:
                    result = agent_runner.stats(agent, args.db, **kw)
                elif args.requeue:
                    result = agent_runner.requeue_retryable(agent, args.db, **kw)
                else:
                    result = agent_runner.run_worker(agent, args.db, args=("--once",), **kw)
            except subprocess.TimeoutExpired:  # one stuck worker must not stop the other agent
                print(json.dumps({"agent": agent, "exit": "timeout", "summary": {}, "alerts": ["agent_worker_exit"]}))
                agent_runner._alert(conn, "critical", f"agent_worker_exit: {agent} worker timed out after {args.timeout:.0f} s")
                code = 1
                continue
            kinds = agent_runner.handle_result(conn, result)
            if agent == "image" and not (args.stats or args.requeue):
                from core import image_results            # our post-worker layer: union, upgrade-only matching, URLs -> LinkAgent, unreadable -> attention
                try:
                    print(json.dumps({"image_review": image_results.process_images(conn)}))
                except sqlite3.Error as exc:               # a DB error in our layer is reported, never a traceback; rows stay unreviewed and are retried next run
                    print(json.dumps({"image_review_error": type(exc).__name__}))
                    code = max(code, 1)
            if agent == "link" and not (args.stats or args.requeue):
                from core import link_review            # D-067: shorteners / redirect-looking links are never benign
                try:
                    print(json.dumps({"link_review": link_review.process_links(conn)}))
                except sqlite3.Error as exc:
                    print(json.dumps({"link_review_error": type(exc).__name__}))
                    code = max(code, 1)
            print(json.dumps({"agent": agent, "exit": result.exit_code, "summary": result.summary, "alerts": kinds}, ensure_ascii=False))
            code = max(code, 1 if kinds and result.exit_code else 0)
    except block_detector.BlockedError as exc:
        print("STOPPED:", type(exc).__name__)
        return 2
    except agent_runner.AgentRunnerError as exc:
        print("ERROR:", exc)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
