# DESIGN NOTE (proposal, nothing implemented): fetching from third-party hosts

Status: **DRAFT FOR OWNER REVIEW, 2026-10-30 (D-115).** Until the owner has reviewed and approved this note, every item below stays **DISABLED**: no outbound request to a host other than the forum, no download of an image or file from outside the forum, no execution of downloaded content. Today's code already refuses all of it (core/site_guard.py allows the forum host only; the development window is GET of the forum host only).

## 1. Inventory: every way DarkWatch could contact a third party (what exists today)

| # | Path | Who fetches | Today |
|---|---|---|---|
| T1 | Forum pages (list, thread) | our fetcher, forum host only | allowed under a gate / session / development window |
| T2 | Images embedded in a thread, hosted ON the forum | `core/image_fetch.py` -> `fetch.fetch_image_bytes`, forum host only, png/jpeg/gif/webp, 8 MB cap, 3 per leak / 9 total during the pilot | exists, gate-controlled |
| T3 | Images hosted on OTHER hosts (image hosts, CDNs) | nobody | refused by the host check; **not built** |
| T4 | DNS lookup of the host of a link found in a post | LinkAgent (`resolve_dns=True`) inside its own process | exists in the agent; reveals interest in that host to the resolver and, for some setups, to the host's name servers |
| T5 | Tier2 reputation: URL sent to urlscan.io and Hybrid Analysis APIs | LinkAgent, only with API keys and `allow_tier2` | exists, **never tested against the real APIs** (README of the agent: UNVERIFIED); urlscan.io and Hybrid Analysis then fetch / detonate the link from THEIR side |
| T6 | Download of a file behind a link (archive, document, executable) | nobody | **never**; see section 5 |
| T7 | Model calls (text / vision) to the owner's local proxies 8080 / 8082 | us / the image agent | exists; loopback only; not a fetch of third-party content |

## 2. Proposed rules (what would be allowed once approved)

1. **Default OFF, signed switch.** A signed flag `THIRD_PARTY_OK.flag` (same HMAC scheme as the gates, written only by an owner command, expires after 6 h like the pilot gate) is the only thing that can turn T3/T4/T5 on. Absent = refused in code at the one choke point (`core/third_party.py`, new), not by convention. Nothing in this note is built before the owner says so.
2. **One choke point, one ledger.** Every third-party contact goes through a single function that checks the switch, the blocklists (section 4), the size limits (section 3), writes `data/third_party_requests.jsonl` (time, kind, host, purpose, result; never the full URL query, never bytes) BEFORE the request, and honours the stop flags (BLOCKED.flag, KILL_*.flag).
3. **Content is data.** Nothing fetched is executed, rendered in a browser we use for the forum, or parsed by anything but a hardened parser inside the sandbox.
4. **Operator review.** Section 6.

## 3. What would be fetched, from where, and the limits

| Kind | Source | Limits (proposal) | Notes |
|---|---|---|---|
| Image from a third-party host (T3) | an http(s) URL found in a visible post body | one GET, no cookies, no forum session, no Referer, image content types only (png/jpeg/gif/webp, sniffed from the bytes, not the header), 5 MB, 15 s total, max 2 redirects each re-checked against the blocklist and resolved to a public IP, 3 per leak, 9 per hour; first version: **only images the owner saves by hand** (section 7) | public IPs only: loopback, private, link-local (169.254.169.254), CGNAT and multicast ranges refused after DNS resolution (the agent's quarantine already does this for links) |
| DNS (T4) | link host | through ONE configured resolver (the owner chooses), A/AAAA only, 3 s timeout, cached per run; **proposal: OFF by default** (a lookup tells the resolver, and sometimes the host, that we are interested) | if OFF, the link is classified from the URL text alone (Tier1) and marked `needs_manual_review` when Tier1 escalates |
| Reputation (T5) | urlscan.io, Hybrid Analysis | URL with query and userinfo redacted (the agent already redacts), **private / unlisted scan visibility only** (a public urlscan result would publish that we looked: to be verified against the real API before use), max 10 submissions per hour, results only read back, keys in `.env` only | needs the owner's keys and a real-API check first (T5 is UNVERIFIED) |

## 4. Blocklists and refusals (always, even with the switch on)

- onion / i2p / loki and every non-http(s) scheme: classified only, never fetched (owner decision 10).
- IP-literal hosts, hosts that resolve to non-public addresses, userinfo URLs, ports other than 80/443, URL shorteners and redirectors (core/link_policy.py already marks them never benign): refused or sent to manual review.
- The forum's own host is not a third party (handled by the forum fetcher); the owner's proxies and the dashboard (8080, 8081, 8082, 8090) are never targets.
- A growing deny file `data/third_party_denylist.txt` (domains the owner adds; loaded at every call).

## 5. Files and executable content: no download, no execution

- **T6 stays disabled permanently** in this design: no archive, document, binary or script is downloaded from a link. A link to a file is reported (host, extension, redacted URL) and goes to the manual-review queue. If the owner later wants file analysis, it needs its own design: an offline VM or container with no network, a read-only mount, a size cap, hashing only (SHA-256 look-ups against reputation services instead of uploading), never on this machine's main environment.
- Images are the only non-forum bytes ever considered, and only after the sniffing, size and decoding checks; they are decoded in the existing isolated sanitizer process of the ImageAgent (`image_agent/core/sanitizer`, `isolated_runner`), never in the monitor process.

## 6. Harmful or illegal content: nothing is kept

- If the OCR / vision step or a keyword check flags an image or page as possibly illegal or harmful (for example sexual content involving minors, extremist violence, weapon-making instructions), the bytes are **deleted at once**, only a hash, the reason code and the time are kept, and the leak row gets `image_review` = `refused_content` with no preview on the dashboard.
- Nothing is rendered in the dashboard until an operator opens it on purpose: thumbnails off by default, one click to reveal, never auto-loaded.
- Storage: `data/third_party/<sha256>.<ext>`, mode 0600, gitignored, 30-day retention, never in backups of the repository, never pushed.

## 7. Operator review (how the owner stays in control)

1. **Queue, not auto-fetch (first version).** Links found in posts only appear in the dashboard "Links" page with the redacted URL, the Tier1 verdict and a **Fetch** button per item (default hidden behind the signed switch). No item is fetched without a click.
2. **Images the owner saves by hand.** The first image path is a folder `data/inbox/` the owner drops files into; the vision agent reads only that folder (no download at all). The 8082 vision route stays on its allow-list (empty by default for real images, D-060).
3. **Daily digest** of every third-party contact from the ledger (counts per kind and host) in the dashboard; any unusual host (not in the owner's approved list) is shown first.
4. **Kill:** `KILL_THIRD_PARTY.flag` (owner-created) stops everything at the choke point; BLOCKED.flag stops it too.

## 8. Implementation order after approval (each step: tests, auditor, gates, push)

1. `core/third_party.py` choke point + ledger + switch + blocklists, with tests that prove every refusal (no network in tests).
2. The inbox for hand-saved images and the vision agent reading it (no fetch).
3. DNS option and the dashboard queue with the Fetch button (still mock hosts only).
4. Tier2 against the real APIs only with the owner's keys and an explicit go.

## 9. Questions for the owner (nothing proceeds without answers)

1. Approve the principle: default OFF, signed switch, one choke point, ledger?
2. DNS lookups for link hosts: keep OFF (recommended) or allow through one resolver you name?
3. Tier2: do you want it at all? If yes, are you willing to supply keys and accept that urlscan.io / Hybrid Analysis see the (redacted) URL?
4. Third-party images: only hand-saved (recommended first) or also click-to-fetch later?
5. Retention for anything stored from third parties: 30 days OK?
