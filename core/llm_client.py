"""Unified text-LLM client for the local proxy (client only: 127.0.0.1:8080 belongs to the owner).

call_llm(model, messages, ...) NEVER has a default model. It tries the requested model with
3 attempts and growing backoff, then walks the rest of the configured chain; the circuit breaker
(model_health) skips models known to be down. LLMUnavailableError only when the chain is exhausted.
"""
import json
import logging
import os
import random
import threading
import time

import requests
from urllib.parse import urlparse

from core import block_detector, config, model_ledger, site_guard
from core.model_health import ModelHealth

log = logging.getLogger(__name__)


class LLMText(str):
    """The reply text; `.model_used` names the model that REALLY answered (D-064: every label stores which model produced it). Behaves as a plain str."""
    model_used = None


class LLMUnavailableError(Exception):
    """Every model in the chain failed (3 attempts each) or was skipped as unhealthy."""


NO_RETRY_KINDS = ('not_found', 'payment', 'rate_limit')     # a 429 is not retried on the same model (its cooldown starts, the chain moves on at once)


INTERRUPT = None  # set by the monitor: a callable that raises MonitorStop / BlockedError when a stop was requested (L4-07)
MAX_REPLY_BYTES = 4_000_000  # a proxy answer larger than this is refused (L4-08)


def _interrupt(sensitive=True):
    """Raise (MonitorStop / BlockedError / KillFlagError) when the owner or the system wants everything to stop. Checked between
    attempts and every 0.5 s while an LLM call is in flight, so a hung proxy never delays --stop or a KILL flag."""
    if INTERRUPT is not None:
        INTERRUPT()
    if sensitive:  # synthetic text (model comparisons, tests) is not stopped by a flag; real leak text always is
        block_detector.guard_analysis_flags(None)


def _call_interruptible(transport, args, deadline, sensitive=True):
    """Run the transport in a worker thread and wait in 0.5 s slices: flags are honoured at once, and the whole attempt has a hard
    deadline (a slow-drip proxy cannot stretch a per-read timeout for ever). An abandoned worker ends on its own socket timeout."""
    box = {}

    def work():
        try:
            box["result"] = transport(*args)
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
            box["error"] = exc
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(0.5)
        if not worker.is_alive():
            break
        try:
            _interrupt(sensitive)
        except BaseException:
            model_ledger.interrupt_open("interrupted")     # D-074: the call in flight is recorded as interrupted before the stop propagates
            raise
        if time.monotonic() > deadline:
            model_ledger.interrupt_open("timeout")
            raise requests.Timeout("LLM attempt exceeded its total time limit")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _mismatch_flag():
    return config.DATA_DIR / "KILL_LLM_MISMATCH.flag"


def _raise_mismatch_flag(asked, returned):
    """L6-13: persist the fact (names only, never text): any KILL_*.flag stops the monitor and the site traffic, and call_llm refuses
    sensitive calls until the owner deletes it, so a misrouting proxy is not re-sent leak text every cycle."""
    try:
        _mismatch_flag().parent.mkdir(parents=True, exist_ok=True)
        _mismatch_flag().write_text(f"asked={asked!r} returned={returned!r}\n", encoding="utf-8")
    except OSError:
        pass


class ModelMismatchError(LLMUnavailableError):
    """Real leak text came back from a model that is not on the allow-list (D-017, detection after the fact)."""


class LLMContentError(LLMUnavailableError):
    """Every answer was a 200 OK with no usable content (a content-filter refusal, an empty completion): the PROXY works, this item
    does not. Callers count it as a failure of the item (capped), never as an outage that stops a whole batch (L4-03)."""


class EmptyReply(Exception):
    """200 OK with no usable content: a content problem, not an outage (never charged to health)."""


def _kind_for_status(status):
    if status == 404:
        return "not_found"
    if status == 402:
        return "payment"
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "server"
    return "other"


def _http_transport(base_url, model, messages, max_tokens, timeout):
    """Real transport: returns the reply text. Raises requests.RequestException / EmptyReply."""
    with model_ledger.tracked(base_url, os.environ.get("DARKWATCH_MODEL_PURPOSE", "pipeline text analysis"), model) as led:    # D-066: every real call is in data/model_calls.jsonl
        return _http_transport_inner(base_url, model, messages, max_tokens, timeout, led)


def _http_transport_inner(base_url, model, messages, max_tokens, timeout, led):
    session = requests.Session()
    session.trust_env = False  # L6-14: never route leak text through HTTP(S)_PROXY from the environment
    try:
        resp = session.post(base_url.rstrip("/") + "/chat/completions", json={"model": model, "messages": messages, "max_tokens": max_tokens},
                            timeout=timeout, allow_redirects=False, stream=True)  # a 30x must never forward the body (the leak text) to another server
    except requests.Timeout:
        led.status = "timeout"
        raise
    except requests.RequestException:
        led.status = "connection_error"
        raise
    led.status = resp.status_code
    if resp.status_code != 200:
        raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
    deadline = time.monotonic() + timeout
    chunks, size = [], 0
    for chunk in resp.iter_content(65536):  # L4-08: bounded size and a TOTAL time limit (timeout= is only per read)
        size += len(chunk)
        if size > MAX_REPLY_BYTES:
            resp.close()
            raise EmptyReply("reply too large")
        if time.monotonic() > deadline:
            resp.close()
            raise requests.Timeout("reply too slow")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks).decode("utf-8", "replace"))
    except ValueError as exc:
        led.outcome = "unexpected_shape"
        raise EmptyReply("unexpected response shape") from exc
    led.returned = body.get("model") if isinstance(body, dict) and isinstance(body.get("model"), str) else None      # recorded even when the content is empty
    try:
        text = body["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        led.outcome = "unexpected_shape"
        raise EmptyReply("unexpected response shape") from exc
    if not (text or "").strip():
        led.outcome = "empty_reply"                  # HTTP 200 but no content: explicit in the ledger, with the returned model name when the reply carried one
        raise EmptyReply("empty content")
    return text, led.returned


def _classify(exc):
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return _kind_for_status(exc.response.status_code)
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.ConnectionError):
        return "connection"
    return "other"


def _item_key(messages):
    """A short hash of the prompt: the identity of the ITEM being analysed, for model health only (no text is stored)."""
    import hashlib
    try:
        return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
    except (TypeError, ValueError):
        return None


def call_llm(model, messages, max_tokens=1000, *, sensitive=True, chain=None, transport=None, sleep=time.sleep,
             health=None, base_url=None, attempts=None, timeout=None, validator=None):
    """Return the reply text. `model` is required and is tried first, then the rest of the chain in order.

    sensitive=True (the default: fail toward caution) marks real leak text: only allow-listed models are used.
    validator(text) -> truthy/raises: an unusable answer (e.g. invalid JSON) moves on to the NEXT model of the chain (D-064), not charged to health.
    The returned str carries `.model_used`."""
    if not model:
        raise ValueError("call_llm: model must be named explicitly")
    chain = list(chain or config.llm_text_chain())
    order = [model] + [m for m in chain if m != model]
    if sensitive is not False:  # only an explicit False marks synthetic text; 0/None/"" stay sensitive
        # D-017: real leak text only to allow-listed models; if none of them can answer, fail (the caller
        # re-queues the item). Never fall back to a model outside the list.
        allowed = set(config.llm_sensitive_allowlist())
        order = [m for m in order if m in allowed]
        if not order:
            raise LLMUnavailableError("no allow-listed model for real leak text in the active chain")
    transport = transport or _http_transport
    base_url = base_url or config.LLM_PROXY_URL
    if sensitive is not False:
        if not site_guard.is_loopback_host(urlparse(base_url).hostname):  # L6-14: real leak text only to a LOCAL proxy
            raise LLMUnavailableError("the LLM proxy URL is not a loopback address: real leak text is never sent there")
        if _mismatch_flag().exists():  # L6-13: after a wrong-model answer nothing is sent until the owner clears the flag
            raise ModelMismatchError(f"{_mismatch_flag().name} exists: the proxy answered with a non-allow-listed model; owner must check and delete it")
    health = health if health is not None else ModelHealth()
    attempts = attempts or config.LLM_ATTEMPTS_PER_MODEL
    base_url = base_url or config.LLM_PROXY_URL
    timeout = timeout or config.LLM_TIMEOUT_S
    total_deadline = time.monotonic() + config.LLM_TOTAL_DEADLINE_S
    errors = []
    only_empty = True  # every failure so far was an EmptyReply
    for name in order:
        if not health.is_available(name):
            only_empty = False
            errors.append(f"{name}: skipped (unhealthy)")
            continue
        for attempt in range(attempts):
            _interrupt(sensitive is not False)
            if time.monotonic() > total_deadline:
                errors.append("total time limit reached")
                break
            try:
                result = _call_interruptible(transport, (base_url, name, messages, max_tokens, timeout),
                                             min(total_deadline, time.monotonic() + timeout + 5), sensitive is not False)
                text, returned = result if isinstance(result, tuple) else (result, None)
                # L6-12: for real leak text the answer must NAME an allow-listed model; a missing / empty / non-string `model` proves nothing
                # D-064: the answer must name the model that was ASKED (and it must be allow-listed): a different name, even an allow-listed one, fails closed
                if sensitive is not False and (not isinstance(returned, str) or returned.strip().lower() != name.lower()
                                               or returned.strip().lower() not in {m.lower() for m in config.llm_sensitive_allowlist()}):
                    _raise_mismatch_flag(name, returned)
                    # the proxy answered with another model than the one asked: discard the answer, never retry
                    # or fall back (the caller re-queues the item). Names only in the log, never any text.
                    log.warning("model mismatch for real leak text: asked %s, proxy returned %s; result discarded", name, returned)
                    raise ModelMismatchError(f"proxy returned {returned!r} for {name!r}; result discarded")
                if validator is not None:
                    try:
                        ok = validator(text)
                    except Exception:  # noqa: BLE001 - any validator exception = unusable answer
                        ok = False
                    if not ok:
                        errors.append(f"{name}: invalid_reply")
                        break                                      # next model; a content problem is not an outage (no health charge)
                health.record_success(name)
                out = LLMText(text)
                out.model_used = name
                return out
            except model_ledger.ModelCallCapReached as exc:    # the per-session cap of real calls is used up: nothing more is sent to any model of this proxy
                raise LLMUnavailableError(str(exc)) from None
            except EmptyReply as exc:  # no point retrying quickly; D-094: RECORDED in model_health (kind `empty`: 3 in a row = 2 minutes out), a success resets it
                health.record_failure(name, "empty", "empty_reply", item_key=_item_key(messages))
                errors.append(f"{name}: {exc}")
                break
            except requests.RequestException as exc:
                only_empty = False
                kind = _classify(exc)
                health.record_failure(name, kind, f"{type(exc).__name__}")
                errors.append(f"{name}: {kind}")
                if kind in NO_RETRY_KINDS:  # retrying a missing model / exhausted quota cannot help
                    break
                if attempt < attempts - 1:
                    sleep((2 ** attempt) + random.uniform(0, 1))
    if errors and only_empty:
        raise LLMContentError("all models returned no usable content: " + "; ".join(errors))
    raise LLMUnavailableError("all models failed: " + "; ".join(errors))
