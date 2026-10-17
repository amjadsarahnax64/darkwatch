# Phase 14 -- Evaluation (academic metrics)

Goal: evaluation/ scripts: classification accuracy, detection latency, FP/FN rate, crawl stability.
Basis: owner spec doc section 8.

Exit criteria: `bash ../scripts/phase_section.sh 14` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 14`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Scripts must run NOW on a small synthetic labelled set you create (tests/fixtures/eval_labelled.csv); document the CSV format in evaluation/README.md so the owner can later drop a real labelled set. Output a metrics table (accuracy, precision/recall, FP/FN rate, detection latency, crawl stability) as CSV + markdown. Metrics (proposed, owner may change): classification accuracy + macro-F1 of geo_classification vs labels; FP/FN rate of the reply filter (queued vs should-be-queued); detection latency = first_seen_at - posted_at (or the Live interval); crawl stability = share of pages without block/failure. evaluation/run_eval.py reads tests/fixtures/eval_labelled.csv and writes metrics.csv + metrics.md.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

(no steps in the original plan: academic evaluation requirement; see criteria below)

## Criteria

| N14.1 | AUTO | evaluation/ holds scripts for classification accuracy, detection latency, false positive/negative rate and crawl stability | owner spec doc (academic evaluation criteria) |  |
| N14.M1 | MANUAL | Evaluation numbers reviewed by owner for the academic report (needs a labelled real test set) | owner spec doc |  |
| N14.MC | MANUAL | Owner confirms phase 14 and the whole project: acceptance passes for phases 1-14 (--upto 14) | ARCH s2 |  |

