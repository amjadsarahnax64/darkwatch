# Phase 11 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P10.1 (AUTO) dashboard code exists and reads the urgent VIEW
- [ ] P10.2 (AUTO) dashboard is read-only on the DB (no INSERT/UPDATE/DELETE SQL)
- [ ] P10.3 (AUTO) dashboard port is configurable via env (parallel builds need distinct ports) and is not 8080/8081
- [ ] P10.M1 (MANUAL) Dashboard tested with a REAL server (not a framework test client): page loads, urgent list correct, geo_ambiguous not shown as urgent
- [ ] P10.M2 (MANUAL) Remote access is NOT built (deferred until 90% of the project)
- [ ] P10.M3 (MANUAL) Owner confirms phase 10
- [ ] N11.M1 (MANUAL) Dashboard shows israel_only leaks in a SEPARATE section with no alert or banner (owner decision 6); Palestine alerts appear separately
