"""Unified text-LLM client for the local proxy (client only: 127.0.0.1:8080 belongs to the owner).

call_llm(model, messages, ...) NEVER has a default model. It tries the requested model with
3 attempts and growing backoff, then walks the rest of the configured chain; the circuit breaker
(model_health) skips models known to be down. LLMUnavailableError only when the chain is exhausted.
"""
import logging
import random
import time

import requests
from urllib.parse import urlparse

from core import config, site_guard
from core.model_health import ModelHealth

log = logging.getLogger(__name__)


class LLMUnavailableError(Exception):
    """Every model in the chain failed (3 attempts each) or was skipped as unhealthy."""


NO_RETRY_KINDS = ('not_found', 'payment')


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
    session = requests.Session()
    session.trust_env = False  # L6-14: never route leak text through HTTP(S)_PROXY from the environment
    resp = session.post(base_url.rstrip("/") + "/chat/completions", json={"model": model, "messages": messages, "max_tokens": max_tokens},
                        timeout=timeout, allow_redirects=False)  # a 30x must never forward the body (the leak text) to another server
    if resp.status_code != 200:
        raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
    try:
        text = resp.json()["choices"][0]["message"].get("content")
    except (KeyError, IndexError, ValueError) as exc:
        raise EmptyReply("unexpected response shape") from exc
    if not (text or "").strip():
        raise EmptyReply("empty content")
    return text, resp.json().get("model")


def _classify(exc):
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return _kind_for_status(exc.response.status_code)
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.ConnectionError):
        return "connection"
    return "other"


def call_llm(model, messages, max_tokens=1000, *, sensitive=True, chain=None, transport=None, sleep=time.sleep,
             health=None, base_url=None, attempts=None, timeout=None):
    """Return the reply text. `model` is required and is tried first, then the rest of the chain in order.

    sensitive=True (the default: fail toward caution) marks real leak text: only allow-listed models are used."""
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
    errors = []
    only_empty = True  # every failure so far was an EmptyReply
    for name in order:
        if not health.is_available(name):
            only_empty = False
            errors.append(f"{name}: skipped (unhealthy)")
            continue
        for attempt in range(attempts):
            try:
                result = transport(base_url, name, messages, max_tokens, timeout)
                text, returned = result if isinstance(result, tuple) else (result, None)
                # L6-12: for real leak text the answer must NAME an allow-listed model; a missing / empty / non-string `model` proves nothing
                if sensitive is not False and (not isinstance(returned, str) or returned.strip().lower() not in {m.lower() for m in config.llm_sensitive_allowlist()}):
                    _raise_mismatch_flag(name, returned)
                    # the proxy answered with another model than the one asked: discard the answer, never retry
                    # or fall back (the caller re-queues the item). Names only in the log, never any text.
                    log.warning("model mismatch for real leak text: asked %s, proxy returned %s; result discarded", name, returned)
                    raise ModelMismatchError(f"proxy returned {returned!r} for {name!r}; result discarded")
                health.record_success(name)
                return text
            except EmptyReply as exc:  # not an outage: no health charge, no point retrying quickly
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
