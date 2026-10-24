"""D-086: session expiry versus block (B) and proactive renewal (C), on the local mock only. No real site, no proxy, no model."""
import json
import os
import stat
import time

import pytest
import requests

from adapters.darkforums import auth, selectors
from core import block_detector, config, fetch, live_monitor, rate_limiter, relogin, request_budget, site_guard
from core.live_monitor import SessionExpired, SessionLost

SEL = selectors.load()


def control(mock, **kw):
    requests.post(mock.base_url + "/__mock/control", json=kw, timeout=5)


def posts(mock):
    return requests.get(mock.base_url + "/__mock/state", timeout=5).json()["login_posts"]


class Env:
    def __init__(self, site, mock, sid="t1", allow=1, reads=60):
        self.site, self.mock, self.sid = site, mock, sid
        self.path = str(site / "s.json")
        rate_limiter.configure(site, scale=0.0, pilot_cap=reads, cap_kind=f"session:{sid}")
        self.probe = relogin.ExpiryProbe(SEL, site, sid)
        self.policy = relogin.ReloginPolicy(site, sid, allow, session_reads_cap=reads)
        self.monitor = block_detector.BlockMonitor(data_dir=site, detector=block_detector.BlockDetector(status_streak_limit=0), expiry_probe=self.probe, notify=lambda m: None)

    def login(self):
        assert auth.login(self.path, data_dir=self.site, notify=lambda m: None) is True

    def ensure(self):
        return relogin.ensure_session_supervised(self.path, policy=self.policy, probe=self.probe, base_url=config.SITE_BASE_URL, data_dir=self.site,
                                                 monitor=self.monitor, sel=SEL, notify=lambda m: None)

    def age(self, days):
        """Make the saved session look `days` old (the sidecar's creation time)."""
        meta = relogin.read_meta(self.path)
        meta["created_at"] = time.time() - days * 86400
        meta.pop("from_mtime", None)
        open(self.path + relogin.META_SUFFIX, "w").write(json.dumps(meta))

    def valid(self):
        return auth.check_session(self.path, data_dir=self.site, monitor=self.monitor).valid


@pytest.fixture
def env(site, mock):
    e = Env(site, mock)
    yield e
    rate_limiter.configure(None)


# ------------------------------------------------------------------ metadata: names and times, never values
def test_the_sidecar_holds_names_and_expiry_times_but_never_a_value(env):
    env.login()
    state = json.loads(open(env.path).read())
    values = [c["value"] for c in state["cookies"] if c.get("value")]
    assert values
    text = open(env.path + relogin.META_SUFFIX).read()
    assert not any(v in text for v in values)
    meta = json.loads(text)
    assert {c["name"] for c in meta["cookies"]} == {c["name"] for c in state["cookies"]} and all(set(c) == {"name", "domain", "expires"} for c in meta["cookies"])
    assert stat.S_IMODE(os.stat(env.path + relogin.META_SUFFIX).st_mode) == 0o600 and abs(meta["created_at"] - time.time()) < 60
    assert all(not any(v in json.dumps(c) for v in values) for c in relogin.cookie_meta(env.path))


def test_renewal_is_due_only_for_a_known_close_expiry_or_a_measured_age(env):
    env.login()
    names = SEL["login_cookie_names"]
    assert relogin.renewal_due(env.path, names) == (False, relogin.renewal_due(env.path, names)[1]) and "age 0.0" in relogin.renewal_due(env.path, names)[1]
    meta = relogin.read_meta(env.path)
    assert relogin.known_expiry(meta, names) is not None                              # the mock cookie is persistent (30 days)
    due, why = relogin.renewal_due(env.path, names, now=time.time() + 29.5 * 86400)
    assert due and "known cookie expiry" in why
    due, why = relogin.renewal_due(env.path, names, now=time.time() + 10 * 86400, lead=60)
    assert not due                                                                    # 10 days old, expiry 20 days away, threshold 14 days
    due, why = relogin.renewal_due(env.path, names, now=time.time() + 15 * 86400, lead=60)
    assert due and "session age 15.0 days" in why
    only_session_cookie = {"created_at": time.time(), "cookies": [{"name": "sid", "domain": "x", "expires": None}]}
    assert relogin.known_expiry(only_session_cookie, names) is None                  # a session cookie: the server decides - unknown, never guessed


def test_a_session_from_before_the_sidecar_uses_the_file_time(env):
    env.login()
    os.unlink(env.path + relogin.META_SUFFIX)
    meta = relogin.read_meta(env.path)
    assert meta["from_mtime"] is True and abs(meta["created_at"] - os.stat(env.path).st_mtime) < 1


# ------------------------------------------------------------------ B: expiry versus block
def test_B_a_mid_cycle_expiry_is_a_session_expired_never_a_block(env, site, mock):
    env.login()
    assert env.ensure() .startswith("valid")
    control(mock, expire_sessions=True)
    with pytest.raises(SessionExpired):
        fetch.fetch_page(config.SITE_BASE_URL + "/forumdisplay.php?fid=1", session_path=env.path, logged_in=True, data_dir=site, monitor=env.monitor)
    assert not (site / "BLOCKED.flag").exists()


def test_B_the_second_expiry_in_the_same_session_stays_a_block(env, site, mock):
    env.login()
    env.ensure()
    control(mock, expire_sessions=True)
    with pytest.raises(SessionExpired):
        fetch.fetch_page(config.SITE_BASE_URL + "/forumdisplay.php?fid=1", session_path=env.path, logged_in=True, data_dir=site, monitor=env.monitor)
    env.login()                                                                      # (the owner logged in by hand in between)
    env.ensure()
    control(mock, expire_sessions=True)
    with pytest.raises(block_detector.BlockedError):
        fetch.fetch_page(config.SITE_BASE_URL + "/forumdisplay.php?fid=1", session_path=env.path, logged_in=True, data_dir=site, monitor=env.monitor)
    assert (site / "BLOCKED.flag").exists()


def test_B_without_a_valid_check_in_the_same_cycle_it_is_a_block(env, site, mock):
    env.login()                                                                      # no ensure(): the probe never saw a valid session check
    control(mock, expire_sessions=True)
    with pytest.raises(block_detector.BlockedError):
        fetch.fetch_page(config.SITE_BASE_URL + "/forumdisplay.php?fid=1", session_path=env.path, logged_in=True, data_dir=site, monitor=env.monitor)
    assert (site / "BLOCKED.flag").exists()


LOGIN_FORM = ("<html><head><title>Login</title></head><body><form method='post' action='/member.php'><input name='username'><input type='password' name='password'>"
              "<button>Login</button></form></body></html>")
LOGIN_URL = "https://forum.example.invalid/member.php?action=login"
PAGE_URL = "https://forum.example.invalid/forumdisplay.php?fid=1"


def obs(**kw):
    base = {"status": 200, "url": PAGE_URL, "final_url": LOGIN_URL, "html": LOGIN_FORM, "logged_in": True}
    base.update(kw)
    return base


def fresh_monitor(tmp_path, valid=True):
    probe = relogin.ExpiryProbe(SEL, tmp_path, "neg")
    probe.mark_cycle_valid(valid)
    return block_detector.BlockMonitor(data_dir=tmp_path, detector=block_detector.BlockDetector(status_streak_limit=0), expiry_probe=probe, notify=lambda m: None), probe


def test_B_the_strict_conditions_all_hold_for_a_real_shaped_expiry(tmp_path):
    mon, probe = fresh_monitor(tmp_path)
    with pytest.raises(SessionExpired):
        mon.check(obs())
    assert not (tmp_path / "BLOCKED.flag").exists() and request_budget.total_used(tmp_path, "session_expired:neg") == 1


CLOUDFLARE = "<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing the site. <form><input name='username'><input type='password' name='password'></form></body></html>"
CAPTCHA_LOGIN = LOGIN_FORM.replace("</form>", "<div class='g-recaptcha'></div></form><script src='https://www.google.com/recaptcha/api.js'></script>")
CAPTCHA_IMG = LOGIN_FORM.replace("</form>", "<img src='/captcha.php?x=1'><input name='imagestring'></form>")
BLOCKED_TEXT = LOGIN_FORM.replace("<title>Login</title>", "<title>Access denied - you have been blocked</title>")


@pytest.mark.parametrize("case", [
    {"status": 403}, {"status": 429}, {"status": 503, "html": CLOUDFLARE}, {"html": CLOUDFLARE}, {"html": CAPTCHA_LOGIN}, {"html": CAPTCHA_IMG}, {"html": BLOCKED_TEXT},
    {"html": "<html><body>Please log in</body></html>"},                          # not the known login form
    {"html": LOGIN_FORM.replace("name='username'", "name='user'")},                # a form with other fields
], ids=lambda c: next(iter(c)) + str(c.get(next(iter(c)), ""))[:12])
def test_B_real_shaped_blocks_and_odd_pages_stay_blocks(tmp_path, case):
    mon, probe = fresh_monitor(tmp_path)
    with pytest.raises(block_detector.BlockedError) as raised:
        mon.check(obs(**case))
    assert not isinstance(raised.value, SessionExpired)
    assert request_budget.total_used(tmp_path, "session_expired:neg") == 0           # nothing was consumed by a block
    assert (tmp_path / "BLOCKED.flag").exists()


@pytest.mark.parametrize("case", [{"final_url": "https://forum.example.invalid/index.php"}, {"url": LOGIN_URL}], ids=["not-a-login-redirect", "asked-for-the-login-page"])
def test_B_pages_that_are_not_a_login_redirect_are_neither_a_block_nor_an_expiry(tmp_path, case):
    mon, probe = fresh_monitor(tmp_path)
    mon.check(obs(**case))
    assert not (tmp_path / "BLOCKED.flag").exists() and request_budget.total_used(tmp_path, "session_expired:neg") == 0


def test_B_an_unknown_state_is_a_block_even_for_a_perfect_page(tmp_path):
    mon, probe = fresh_monitor(tmp_path, valid=False)
    with pytest.raises(block_detector.BlockedError):
        mon.check(obs())


# ------------------------------------------------------------------ C: proactive renewal
def file_bytes(path):
    return open(path, "rb").read()


def test_C_a_due_session_is_renewed_at_the_boundary_verified_swapped_and_backed_up(env, site, mock):
    env.login()
    env.age(20)
    old = file_bytes(env.path)
    before = posts(mock)
    result = env.ensure()
    assert result.startswith("renewed") and posts(mock) - before == 1                 # ONE login POST
    new = file_bytes(env.path)
    assert new != old and env.valid()
    backups = sorted(site.glob("s.json.bak-*"))
    assert len(backups) == 1 and file_bytes(backups[0]) == old and stat.S_IMODE(os.stat(backups[0]).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(env.path).st_mode) == 0o600 and abs(relogin.read_meta(env.path)["created_at"] - time.time()) < 60
    assert not list(site.glob("s.json.new*"))
    assert env.policy.used() == 1 and tuple(request_budget.usage(site, "relogin")) == (1, 1)             # counted in the session counter AND the rolling renewal cap


def test_C_the_renewal_costs_exactly_four_document_reads_counted_against_the_session(env, site, mock):
    env.login()
    env.age(20)
    used = request_budget.total_used(site, "session:t1")
    env.ensure()
    assert request_budget.total_used(site, "session:t1") - used == 4                  # boundary check + login page + login POST + verification


def test_C_the_old_session_stays_in_use_until_the_new_one_is_verified(env, site, mock):
    env.login()
    env.age(20)
    seen = {}
    real = auth.check_session

    def spy(path, **kw):
        if str(path).endswith(".new"):
            seen["old_still_valid"] = real(env.path, data_dir=site, monitor=env.monitor).valid       # at verification time the saved session is untouched and works
            seen["old_bytes_unchanged"] = file_bytes(env.path) == seen.setdefault("before", file_bytes(env.path))
        return real(path, **kw)
    seen["before"] = file_bytes(env.path)
    auth_check = auth.check_session
    try:
        auth.check_session = spy
        env.ensure()
    finally:
        auth.check_session = auth_check
    assert seen["old_still_valid"] and seen["old_bytes_unchanged"]


def test_C_a_failed_verification_keeps_the_old_session_and_makes_no_second_attempt(env, site, mock, monkeypatch):
    env.login()
    env.age(20)
    old = file_bytes(env.path)
    real = auth.check_session
    monkeypatch.setattr(auth, "check_session", lambda path, **kw: auth.SessionStatus(False, "not verified") if str(path).endswith(".new") else real(path, **kw))
    before = posts(mock)
    result = env.ensure()
    assert result.startswith("verification_failed") and posts(mock) - before == 1
    assert file_bytes(env.path) == old and not list(site.glob("s.json.bak-*")) and not list(site.glob("s.json.new*"))
    assert env.valid()                                                               # the old session still works
    again = env.ensure()
    assert again.startswith("valid") and "not allowed" in again and posts(mock) - before == 1     # due again, but the single renewal is spent: no retry


def test_C_a_login_that_hands_out_an_invalid_session_ends_the_session_and_keeps_the_old_file(env, site, mock):
    env.login()
    env.age(20)
    old = file_bytes(env.path)
    control(mock, break_new_sessions=True)                                           # the login "works" but its session is not valid: the login itself sees an unexpected page
    before = posts(mock)
    with pytest.raises(SessionLost, match="no second attempt"):
        env.ensure()
    assert posts(mock) - before == 1 and file_bytes(env.path) == old and not list(site.glob("s.json.new*")) and not list(site.glob("s.json.bak-*"))
    assert env.valid() and not env.policy.check()[0]


def test_C_when_a_new_login_invalidates_the_old_session_the_swap_still_leaves_a_working_session(env, site, mock):
    env.login()
    env.age(20)
    old_state = file_bytes(env.path)
    control(mock, single_session=True)
    assert env.ensure().startswith("renewed")
    assert env.valid()                                                               # the NEW state works
    (site / "old.json").write_bytes(old_state)
    assert not auth.check_session(str(site / "old.json"), data_dir=site, monitor=env.monitor).valid       # the old one was killed by the site, as the option says


def test_C_when_the_site_kills_the_old_session_and_the_new_login_fails_the_session_ends(env, site, mock):
    env.login()
    env.age(20)
    control(mock, single_session=True, break_new_sessions=True)
    with pytest.raises(SessionLost):
        env.ensure()
    assert not env.valid()                                                           # both are gone
    with pytest.raises(SessionLost, match="may not be renewed"):
        env.ensure()                                                                 # the single renewal is spent: no second login


def test_C_reactive_login_at_the_boundary_needs_the_owners_permission(site, mock):
    e = Env(site, mock, allow=0)
    e.login()
    control(mock, expire_sessions=True)
    before = posts(mock)
    with pytest.raises(SessionLost, match="allow-relogin is 0"):
        e.ensure()
    assert posts(mock) == before                                                     # NO login attempt at all
    rate_limiter.configure(None)
    e2 = Env(site, mock, sid="t2", allow=1)
    assert e2.ensure().startswith("renewed (reactive)") and e2.valid()
    assert posts(mock) - before == 1
    rate_limiter.configure(None)


@pytest.mark.parametrize("what", ["twofactor", "rejected", "network"])
def test_C_every_failure_of_a_renewal_ends_the_session_with_no_second_attempt(site, mock, monkeypatch, what):
    e = Env(site, mock)
    e.login()
    e.age(20)
    old = file_bytes(e.path)
    before = posts(mock)
    if what == "twofactor":
        control(mock, mode="twofactor")
    elif what == "rejected":
        monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    else:
        real = fetch.fetch_page

        def down(url, **kw):
            if kw.get("method") == "POST":
                raise ConnectionError("network down")
            return real(url, **kw)
        monkeypatch.setattr(fetch, "fetch_page", down)
    with pytest.raises(SessionLost):
        e.ensure()
    assert posts(mock) - before <= 1 and e.policy.used() == 1 and file_bytes(e.path) == old and not list(site.glob("s.json.new*"))
    monkeypatch.undo()
    control(mock, mode="normal")
    assert not e.policy.check()[0]                                                   # a second attempt is impossible
    rate_limiter.configure(None)


def test_C_a_captcha_on_the_login_page_is_a_block_and_stops_everything(site, mock):
    e = Env(site, mock)
    e.login()
    e.age(20)
    control(mock, mode="captcha")
    with pytest.raises(block_detector.BlockedError):
        e.ensure()
    assert (site / "BLOCKED.flag").exists()
    control(mock, mode="normal")
    rate_limiter.configure(None)


# ------------------------------------------------------------------ the caps
def test_the_caps_allow_flag_session_day_login_cap_and_reads(site):
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:c1")
    assert not relogin.ReloginPolicy(site, "c1", 0).check()[0]
    assert relogin.ReloginPolicy(site, "c1", 5).allow == config.RELOGIN_MAX_PER_SESSION == 1          # the owner's ceiling, whatever is asked
    p = relogin.ReloginPolicy(site, "c1", 1, session_reads_cap=60)
    assert p.check() == (True, "allowed")
    p.consume()
    assert not p.check()[0] and "already used" in p.check()[1]
    with pytest.raises((request_budget.PilotCapReached, request_budget.BudgetExhausted)):
        p.consume()
    q = relogin.ReloginPolicy(site, "c2", 1, session_reads_cap=60)
    assert not q.check()[0] and "rolling cap" in q.check()[1]                                         # 1 per hour, even for another session
    r = relogin.ReloginPolicy(site, "c3", 1, session_reads_cap=3)
    assert "document reads left" in r.check()[1] or "rolling cap" in r.check()[1]
    for _ in range(3):
        auth._note_login_failure(site)
    assert not relogin.ReloginPolicy(site, "c4", 1).check()[0]
    rate_limiter.configure(None)


def test_the_daily_cap_is_two_per_24_hours(site):
    for _ in range(config.RELOGIN_MAX_PER_DAY):
        request_budget.charge(site, "relogin", hour_cap=10, day_cap=config.RELOGIN_MAX_PER_DAY)
    with pytest.raises(request_budget.BudgetExhausted):
        request_budget.charge(site, "relogin", hour_cap=10, day_cap=config.RELOGIN_MAX_PER_DAY)


def test_open_pilot_gate_stores_the_owners_allow_relogin_in_the_signed_flag(site, monkeypatch):
    from tools import open_pilot_gate
    ok = lambda *a, **k: (True, "stubbed")      # noqa: E731
    for name in ("check_tags", "check_acceptance", "check_site_lock"):
        monkeypatch.setattr(open_pilot_gate, name, ok)
    monkeypatch.setattr(open_pilot_gate, "check_real_url", lambda: (True, "set"))
    monkeypatch.setattr(open_pilot_gate, "check_env_clean", lambda: (True, "clean"))
    runner = lambda cmd, **k: type("R", (), {"stdout": "abc\n", "returncode": 0})()      # noqa: E731
    base = ["--data-dir", str(site)]
    assert open_pilot_gate.main(base + ["--session", "--allow-relogin", "2", "--open"], runner=runner) == 2          # over the ceiling
    assert open_pilot_gate.main(base + ["--allow-relogin", "1", "--open"], runner=runner) == 2                       # only for a session
    assert not (site / site_guard.SESSION_GATE_FLAG).exists()
    assert open_pilot_gate.main(base + ["--session", "--open"], runner=runner) == 0
    assert site_guard.session_info(site)["allow_relogin"] == 0                                                      # default 0
    assert open_pilot_gate.main(base + ["--session", "--allow-relogin", "1", "--open"], runner=runner) == 0
    assert site_guard.session_info(site)["allow_relogin"] == 1


# ---- audit M4: an error / ban banner on the login page is not a plain expiry
@pytest.mark.parametrize("banner", ["<div class='error'>Your account has been suspended.</div>", "<p>Too many failed attempts, try later</p>", "<div class=\"notice\">Please wait</div>",
                                    "<p>This IP is banned</p>", "<span>access forbidden</span>"])
def test_B_a_login_page_with_an_error_or_ban_banner_stays_a_block(tmp_path, banner):
    mon, probe = fresh_monitor(tmp_path)
    with pytest.raises(block_detector.BlockedError):
        mon.check(obs(html=LOGIN_FORM.replace("<form", banner + "<form", 1)))
    assert (tmp_path / "BLOCKED.flag").exists() and request_budget.total_used(tmp_path, "session_expired:neg") == 0


def test_the_image_fetch_in_a_session_process_also_needs_the_session_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example.invalid")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "s1"})
    site_guard.activate_session("s1")
    rate_limiter.configure(tmp_path, scale=0.0)
    with pytest.raises(site_guard.RealSiteRefused, match="session's own read counter"):
        fetch.fetch_image_bytes("https://forum.example.invalid/a.png", data_dir=tmp_path)
    rate_limiter.configure(None)
