# Phase 04 REPORT (acceptance result, MANUAL items, deviations)

Active chain (D-015): super-120b, gpt-oss-20b. Standby: ultra-550b, lightning-30b, super-vl-120b (config/env only).

## Real model table (proxy 127.0.0.1:8080, client only, 2026-10-17)
| model | HTTP | sec | result |
|---|---|---|---|
| nvidia/nemotron-3-super-120b-a12b | 200 | 1.0 | OK |
| openai/gpt-oss-20b | 200 | 1.4 | OK |

## Comparison on 5 synthetic Arabic leak descriptions (valid JSON / palestine signal / seconds)
| model | palestinian | israeli only | ambiguous | unrelated | mixed ar/en | valid JSON | avg sec |
|---|---|---|---|---|---|---|---|
| super-120b | Y PS 0.98 11s | Y no 0.10 5s | Y no 0.00 8s | Y no 0.02 9s | Y PS 0.95 4s | 5/5 | 7.3 |
| gpt-oss-20b | Y PS 1.00 4s | Y no 0.05 4s | Y no 0.05 7s | Y no 0.18 8s | Y PS 0.99 6s | 5/5 | 5.8 |

Note: the "ambiguous" sample (+972, Jerusalem and Tel Aviv, nationality unspecified) was rated not-Palestine by both models (0.00 and 0.05).
