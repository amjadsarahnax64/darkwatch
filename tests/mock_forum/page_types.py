"""D-107: page types a thread URL can answer with besides a normal thread (permission, removed, maintenance, CDN / rate-limit text, real challenge markup...), used by the mock forum
(control key `thread_page_type`) and by the detector table tests. Synthetic text only. The `themed` helpers wrap a message in the same chrome a MyBB board shows (header, navigation, footer,
css + js links) so the pages look like a site's own error pages; the `bare` ones are what a proxy / WAF / maintenance script answers."""

NAV = " ".join(f"<a href='/Forum-{n}'>Forum {n}</a>" for n in range(1, 40))
FOOT = "<div class='footer'>" + " ".join(f"<a href='/misc.php?page={n}'>Link {n}</a>" for n in range(1, 40)) + " Powered by MyBB. All times are GMT. </div>"


def themed(title, message, status_note=""):
    return (f"<html><head><title>Mock Forum - {title}</title><link rel='stylesheet' href='/static/global.css'><script src='/static/general.js'></script></head><body>"
            f"<div class='header'><a href='/'>Mock Forum</a> <div class='navigation'>{NAV}</div></div>"
            f"<table class='tborder'><thead><tr><td class='thead'><strong>Mock Forum</strong></td></tr></thead><tbody><tr><td class='trow1'>{message}</td></tr></tbody></table>"
            f"{FOOT}</body></html>")


NORMAL = ("<html><head><title>Mock Forum - Normal thread</title><link rel='stylesheet' href='/static/global.css'></head><body>"
          "<div class='post classic'><div class='post_body'>An ordinary post that happens to discuss captcha pages, Cloudflare 'just a moment' screens and 'verify you are human' prompts.</div></div></body></html>")

THREAD_NO_TITLE = "<html><body><div class='post classic'><div class='post_body'>A post with a body but the page has no title element and no thread header.</div></div></body></html>"
THREAD_WITH_ASSETS = ("<html><head><title>Mock Forum - Thread with assets</title><link rel='stylesheet' href='/static/a.css'><link rel='stylesheet' href='/static/b.css'><script src='/static/a.js'></script>"
                      "<script src='/static/b.js'></script></head><body><div class='post classic'><div class='post_body'>A normal thread page that loads css and js.</div></div></body></html>")

# name -> (html, http status)
PAGES = {
    "thread_post_without_title": (THREAD_NO_TITLE, 200),
    "thread_with_assets": (THREAD_WITH_ASSETS, 200),
    "normal_thread_talking_about_captchas": (NORMAL, 200),
    "permission_denied_themed": (themed("Error", "You do not have permission to access this page. If you are trying to view a hidden thread, please log in first."), 200),
    "permission_denied_bare": ("<html><head><title>Error</title></head><body>You do not have permission to access this page.</body></html>", 200),
    "removed_thread_themed": (themed("Error", "The specified thread does not exist or has been removed by a moderator."), 200),
    "removed_thread_bare": ("<html><body><p>The specified thread does not exist.</p></body></html>", 200),
    "awaiting_moderation_themed": (themed("Error", "This thread is awaiting moderation and is not visible yet."), 200),
    "maintenance_bare": ("<html><head><title>Maintenance</title></head><body><h1>Maintenance</h1><p>The board is currently offline for maintenance. Please check back soon.</p></body></html>", 200),
    "maintenance_bare_503": ("<html><head><title>Maintenance</title></head><body><h1>Maintenance</h1><p>The board is currently offline for maintenance. Please check back soon.</p></body></html>", 503),
    "cdn_bad_gateway_502": ("<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center></body></html>", 502),
    "cdn_error_520_text": ("<html><body>error code: 520</body></html>", 200),
    "rate_limit_text_bare": ("<html><body>Too many requests. Please slow down.</body></html>", 200),
    "rate_limit_text_themed_short": ("<html><head><title>Notice</title></head><body><div>Rate limit exceeded. Try again later.</div></body></html>", 200),
    "access_restricted_text_bare": ("<html><body>Access has been restricted for your account.</body></html>", 200),
    "account_banned_text_themed": (themed("Banned", "Your account has been banned. Contact the staff."), 200),
    "empty_200": ("", 200),
    "html_skeleton_only": ("<html><head></head><body></body></html>", 200),
    "challenge_cloudflare_markup": ("<html><head><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1'></script></head><body>Checking your browser before accessing</body></html>", 200),
    "challenge_ddosguard": ("<html><head><title>DDoS-Guard</title></head><body><script src='https://check.ddos-guard.net/check.js'></script>Checking your browser...</body></html>", 200),
    "challenge_captcha_widget": ("<html><head><title>Security check</title></head><body><div class='h-captcha' data-sitekey='x'></div></body></html>", 200),
    "challenge_verify_human_h1_long": ("<html><head><title>Check</title></head><body><h1>Verify you are human</h1>" + ("filler text " * 300) + "</body></html>", 200),
}


# D-113: the site's own closed-board page (owner observation 2026-10-26). The Telegram link is a placeholder; nothing may ever follow it.
CLOSED_BOARD_MESSAGE = ("This bulletin board is currently closed. The Administrator has specified the reason as to why below.<br>Forums is under Maintenance, we will be back soon. "
                        "For Updates: <a href='https://t.me/example_channel'>t.me/example_channel</a>")


def closed_board(extra=""):
    return themed("DarkForums - Board Closed", CLOSED_BOARD_MESSAGE + extra)
