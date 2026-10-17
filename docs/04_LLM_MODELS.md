# البروكسي وخريطة استخدام النماذج  [v2]

> v2 (2026-10-08): الأصل محفوظ؛ التعديلات معلَّمة `[v2 L#]`. **البنّاء (Claude Code) لا يستخدم أي بروكسي لنفسه** — هو يعمل باشتراكه الخاص. البروكسي 8080 للمنطق الداخلي بالمشروع فقط [v2 B16]. **البروكسيات 8080 و8081: عميل فقط. ممنوع لمسها أو إعادة تشغيلها أو ربط سيرفر على منفذيها.**

## البروكسي المحلي (`~/.hermes/Proxy/`, يعمل على `http://127.0.0.1:8080`)
سكربت Flask يوزّع الطلبات على حتى 20 مفتاح NVIDIA (round-robin)، لأن الحد (rate limit) على الحساب وليس على المفتاح. عنده نقاط وهمية (`/v1/models` إلخ) لخداع أي أداة تتوقع خادم متوافق مع OpenAI. لا يفرض موديل معيّن — كل طلب يحدد الموديل الذي يريده صراحة.

هذا البروكسي **ليس حصرياً لـ Hermes Agent** — أي كود بالمشروع (الزاحف، محرك التحليل) يستدعيه مباشرة كـ endpoint عادي.

## [v2] سلسلة النماذج النصية (4) و`model_health` [L5825-5830, L8207, L12808]
ترتيب السلسلة بالـconfig (قابل لتعديله بمتغير بيئة):
1. `nvidia/nemotron-3-ultra-550b-a55b`
2. `nvidia/nemotron-3-super-120b-a12b`
3. `nvidia/nemotron-3.5-lightning-30b-a3b`
4. `openai/gpt-oss-20b` (آخرها عمداً: ليس من عائلة NVIDIA)

سلوك `call_llm()` v2: يجرّب النموذج المطلوب مع retry وbackoff؛ عند فشله ينتقل للتالي بالسلسلة؛ `model_health` (جدول بـ`darkwatch.db`) يتجاوز النموذج الميت مؤقتاً (دائرة قطع). **`LLMUnavailableError` تُرفع فقط لما تُستنفد السلسلة كلها** (بعد 3 محاولات على كل نموذج). كل استدعاء يمرّر اسم نموذجه (لا افتراضي). يجب أن يتعامل كل مُستدعٍ معها صراحةً (تسجيل بـ`scrape_runs.error_log`)، لا تجاهل صامت. ملاحظة: النموذج الذي يرد بمحتوى فارغ/مرفوض لا يُعاقَب بالـhealth كما لو انقطع (انظر ImageAgent `llm_client` كمرجع).

## `core/llm_client.py` — العميل الموحّد (مع إعادة محاولة)  [الأصل؛ v2 يضيف السلسلة فوقه]
```python
import time
import random
import requests

PROXY_URL = "http://127.0.0.1:8080/v1/chat/completions"


class LLMUnavailableError(Exception):
    pass


# [v2 review] SAMPLE ONLY: max_retries=3 here means 3 attempts PER MODEL; walk the 4-model chain (Phase 4 BRIEF).
def call_llm(model: str, messages: list, max_tokens: int = 1000,
             max_retries: int = 3) -> str:
    """كل استدعاء يجب أن يمرّر model صراحة — لا اعتماد على الافتراضي بالبروكسي.
    يعيد المحاولة مع تأخير متصاعد إذا كل المفاتيح كانت محظورة مؤقتاً أو البروكسي غير متاح."""
    last_error = None
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                PROXY_URL,
                json={"model": model, "messages": messages, "max_tokens": max_tokens},
                timeout=120,
            )
            if resp.status_code == 429:
                # كل الـ20 مفتاح كانوا مشغولين هالحظة
                raise requests.exceptions.RequestException("all keys rate limited")
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except requests.exceptions.RequestException as e:
            last_error = e
            time.sleep((2 ** attempt) + random.uniform(0, 1))
    raise LLMUnavailableError(
        f"فشل الاتصال بالبروكسي بعد {max_retries} محاولات: {last_error}"
    )
```
أي كود يستدعي `call_llm()` يجب أن يتعامل مع `LLMUnavailableError` بشكل صريح (تسجيل الخطأ بـ `scrape_runs.error_log` أو ما يعادله، وليس تجاهله بصمت).

## خريطة استخدام النماذج حسب المهمة

| المهمة | الموديل | ملاحظات |
|---|---|---|
| كتابة الكود (بروفايل `darkwatch` نفسه) | `nvidia/nemotron-3-ultra-550b-a55b` @ xhigh | مضبوط مسبقاً على البروفايل |
| التحليل الأولي السريع (preliminary) | `nvidia/nemotron-3-super-120b-a12b` | يشتغل على كل الأرشيف، محتاج سرعة. [v2 OPEN: ultra ذُكر مرة بـL4309؛ الافتراض super-120b] |
| التحليل الكامل (full) بعد كشف المخفي | `nvidia/nemotron-3-super-120b-a12b` أو `nvidia/nemotron-3-ultra-550b-a55b` | يشتغل على عدد أقل بكثير من التسريبات، ينفع نموذج أقوى |
| تحليل الصور المرفقة | **ImageAgent** (جاهز، `agents/image_agent`) — لا استدعاء مباشر | [v2 B17] قراءة الصورة عبر البروكسي الثاني 127.0.0.1:8081 (`claude-sonnet-5` ثم `gemini-3.7-flash` ثم `claude-opus-5.5`)، والتحليل النصي على 8080؛ المسار القديم (NVIDIA vision) صار احتياطاً داخل الإيجنت. `meta/llama-3.2-11b-vision-instruct` للمرجع التاريخي فقط. البنّاء لا يستدعي نماذج الرؤية بنفسه |
| فحص أمان المحتوى قبل عرضه (اختياري لاحقاً) | `nvidia/nemotron-3.5-content-safety` | طبقة حماية إضافية |
| ترجمة وصف غير عربي/إنجليزي (اختياري لاحقاً) | `nvidia/riva-translate-4b-instruct-v2` | |

> شغّل `scripts/test_models.sh` بشكل دوري للتأكد أن كل اسم موديل مستخدم بالكود ما زال متاحاً (يرجع 200). قائمة النماذج عند نيفيديا تتغيّر بمرور الوقت.

## ملاحظة على استدعاء البروفايل نفسه
إعداد بروفايل `darkwatch` موثّق بـ `PROFILE_SETUP.md` بجذر المشروع.

## [v2] قواعد إضافية
* **حدود الاختبار:** لا يُستدعى أي نموذج حقيقي قبل فيز 4 (آخرها يوم الاستدعاء الأول تجريبي بسيط). الاختبارات تستعمل transport وهمي (fake proxy).
* **الخصوصية:** إرسال لقطات تسريب **حقيقية** لمزوّد نموذج خارجي (البروكسي 8081) قرار مفتوح عند المالك. حتى يُحسم: صور اصطناعية فقط. مفتاح الإيقاف `DARKWATCH_EXTERNAL_VISION=0` يوقف المسار الأساسي الخارجي فقط؛ الاحتياط (fallback) ما زال يرسل للبروكسي العادي 8080 — لا تقل «محلي بالكامل».
* **مرجع التصميم:** `agents/image_agent/core/llm_client.py` و`model_health.py` (سلسلة، validator، دائرة قطع) — صمّم `core/llm_client.py` الرئيسي بنفس الروح لكن مستقلاً (ممنوع استيراد كود الإيجنتين).
