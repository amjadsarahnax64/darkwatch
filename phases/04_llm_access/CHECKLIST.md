# Phase 04 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P4.1 (AUTO) class LLMUnavailableError is defined
- [ ] P4.2 (AUTO) no default model: every LLM call must name its model explicitly
- [ ] P4.3 (AUTO) LLM endpoint is the local proxy 127.0.0.1:8080 (configurable, client only)
- [ ] P4.4 (AUTO) text model chain order in config: ultra, super-120b, lightning-30b, gpt-oss-20b
- [ ] P4.5 (HOOK) failing transport: retries with backoff, walks the chain in order, ends in LLMUnavailableError after 3 attempts
- [ ] P4.M1 (MANUAL) Real call through the proxy 127.0.0.1:8080 works with an explicit model; proxies untouched
- [ ] P4.M2 (MANUAL) Owner confirms phase 4
