# Phase 08 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P8.1 (HOOK) normalize_text: alef variants -> ا, ة -> ه, ى -> ي, diacritics stripped, lowercase
- [ ] P8.2 (HOOK) watchlist: alias = confirmed match; fuzzy >= 85% = hint only (never confirmed)
- [ ] P8.3 (AUTO) context signals (.ps, +970, shekel sign, West Bank, Gaza) are handled in code and Israel signals are a separate category
- [ ] P9.1 (HOOK) geo_classify thresholds: palestine >= 0.70; israel_only when Israel signal and Palestine <= 0.30; ambiguous when Israel signal and 0.30 < conf < 0.70; no Israel signal and < 0.70 = not_applicable
- [ ] P9.2 (HOOK) ambiguous results are written silently to geo_ambiguous_log (and only ambiguous ones)
- [ ] P9.5 (AUTO) geo thresholds 0.70 and 0.30 appear as named/numeric constants (no hidden magic)
- [ ] N8.MC (MANUAL) Owner confirms phase 8 (preliminary analysis, geo classification and reply filter on fixtures/mock)
