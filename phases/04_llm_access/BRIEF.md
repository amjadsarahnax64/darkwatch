# Phase 04 -- LLM access (step 4)

Goal: call_llm with 4-model chain, model_health, LLMUnavailableError only when chain exhausted; proxy 8080 client only.
Basis: 04_LLM_MODELS v2; step 4.

Exit criteria: `bash ../scripts/phase_section.sh 4` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 4`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Proxy URL comes from env LLM_PROXY_URL (default http://127.0.0.1:8080/v1), model always explicit, see GETTING_STARTED 'Proxies' and spec/project_docs/04_LLM_MODELS.md. Unit tests use a fake transport; the one real call is item P4.M1 and needs the owner's proxy up. Also write tools/test_models.sh: one minimal chat call per chain model through LLM_PROXY_URL, exit 0 even if the proxy is down (prints status). 'LLMUnavailableError after 3 attempts' = 3 attempts per model, walking the 4-model chain.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 4 — عميل البروكسي مع إعادة المحاولة
اكتب `core/llm_client.py` كما بـ `docs/04_LLM_MODELS.md` (يتضمن retry/backoff).
**تحقق:** استدعاء تجريبي يرجع نص رد فعلي، واختبار وهمي (mock) يثبت أن `LLMUnavailableError` تُرفع صح بعد فشل متكرر.

> [v2] السلسلة النصية الرباعية و`model_health` كما بـ`04_LLM_MODELS.md` v2. `LLMUnavailableError` فقط بعد استنفاد السلسلة. الاختبار على بروكسي وهمي؛ الاستدعاء الحقيقي بخطوة تحقق يدوية يوقّعها المالك. لا تلمس 8080/8081.

## Criteria

| P4.1 | AUTO | class LLMUnavailableError is defined | DECISIONS (LLM client: backoff then LLMUnavailableError) | F3 |
| P4.2 | AUTO | no default model: every LLM call must name its model explicitly | ARCH s2 (proxy has no default model; each call names it) | F3 |
| P4.3 | AUTO | LLM endpoint is the local proxy 127.0.0.1:8080 (configurable, client only) | ARCH s2, s3; START_HERE rule 5 | F3 |
| P4.4 | AUTO | text model chain order in config: ultra, super-120b, lightning-30b, gpt-oss-20b | owner decision (LLM text chain) | F3 |
| P4.5 | HOOK | failing transport: retries with backoff, walks the chain in order, ends in LLMUnavailableError after 3 attempts | owner decision (retry with backoff; LLMUnavailableError after 3); see OPEN_QUESTIONS Q-LLM3 | F3 |
| P4.M1 | MANUAL | Real call through the proxy 127.0.0.1:8080 works with an explicit model; proxies untouched | START_HERE rule 5 |  |
| P4.M2 | MANUAL | Owner confirms phase 4 | ARCH s2 |  |

