# Phase 10 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P9.3 (AUTO) Discord is not used for leak/analysis output (operational emergencies only)
- [ ] P9.4 (AUTO) analysis writes leak_analysis/leaks only (INSERT/UPDATE there is fine; raw_leaks is never touched)
- [ ] P9.M1 (MANUAL) Preliminary pass on ALL leaks (no pre-filtering) and full pass on revealed leaks, through the proxy with the chain and model_health fallback/circuit breaker
- [ ] P9.M2 (MANUAL) Palestine pipeline behaviour on real samples (companies/countries extraction quality)
- [ ] P9.M3 (MANUAL) Owner confirms phase 9
- [ ] N10.M1 (MANUAL) israel_only leak after the FULL pass: Palestine confidence >= 0.70 -> reclassified palestine + Palestine pipeline + alert; otherwise stays israel_only silently (decision 16, tested on mock)
