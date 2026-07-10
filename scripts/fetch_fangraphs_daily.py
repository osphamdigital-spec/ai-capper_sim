#!/usr/bin/env python
"""
scripts/fetch_fangraphs_daily.py

PART 1 of 2 -- OWNER RUNS THIS, IN A HEADED WINDOW, IN POWERSHELL.
CC (Claude Code) cannot run this: FanGraphs' leaderboard sits behind a
Cloudflare Turnstile that needs one human click. This script pauses once,
you clear it by hand, and it reuses that solved session for every remaining
date -- one click for an entire season's worth of daily snapshots.

WHAT THIS DOES
--------------
For a --group (pitchers|hitters) and a date range, hits the FanGraphs
"major-league leaders" endpoint once per calendar date with
startdate=<season opener>&enddate=<D>&month=1000 -- FanGraphs' own as-of-date
mechanism (CONFIRMED working against a live render: this returns each
player's CUMULATIVE line from the season opener THROUGH date D, not a
season-final line), exactly the as-of-date semantics this whole project's
leakage rule (docs/INPUT_CONTRACT.md) requires. D never exceeds "yesterday"
(today's game hasn't necessarily finished, so today is never a safe as-of
date) -- this script refuses to request a future or today's date.

The season opener anchor and the default fetch range both come from the DB:
`SELECT min(slate_date) FROM games WHERE year=season AND is_final` (the real
Opening Day, per the games table this project already trusts), so the fetch
never wastes requests scraping the empty pre-season window. If DATABASE_URL
is unreachable, the script does NOT hard-require it -- it falls back to
requiring an explicit --start instead of guessing a date. --start/--end
still override the loop range explicitly when given; the FanGraphs anchor
itself always uses the true DB-discovered season opener regardless (so a
partial re-fetch, e.g. just one week, doesn't understate cumulative lines).

CLOUDFLARE CHALLENGE HANDLING -- a real Cloudflare/Turnstile interstitial
(detected explicitly: page title, challenge markers, or the results table
simply never rendering) is easy to misread as "no games that date" if you
only check for an empty table -- FanGraphs data is CUMULATIVE from the
season opener, so once the loop starts at the real first game date (see
below), NO in-range date can ever legitimately have zero rows. A blocked/
empty read on or after the season opener is therefore always treated as a
challenge: this script does NOT write a file, pauses (no timeout) for you to
clear it by hand in the Chrome window, and retries the same date a bounded
number of times before giving up loudly with no file written (so a re-run
retries it). The only date range where a genuinely empty table is trusted as
real is before the DB-discovered season opener (only reachable if you pass
an explicit --start earlier than Opening Day).

It does NOT touch the database. It dumps one raw CSV per date to
data/fangraphs/{group}/{YYYY-MM-DD}.csv and stops. scripts/load_fangraphs_from_files.py
(no browser, CC-run) reads those files and does the DB work.

Two requests per date (both against the same solved session). A single
combined custom-column ("c,<id>,...") request was considered to halve
Cloudflare exposure, but this repo does not have verified custom-column ids
for the raw counting stats (only the rate ids below are verified) -- adding
unverified ids to the same request that carries the already-trusted rate
columns risks corrupting both halves instead of just one, so it stays two
separate requests with the retry/backoff hardening below rather than a
guessed combination. Revisit if/when the counting-stat ids get verified
individually the way the rate ids were.
  1. RATE_TYPE   -- season-cumulative rate columns this repo has already
                    verified render correctly (see VERIFIED IDS below):
                    IP, K/9, BB/9, K-BB%, xFIP, SIERA, gmLI, LD%, GB%, FB%
                    (pitchers) / PA, AVG, OBP, SLG, OPS, wOBA, wRC+, BB%, K%
                    (hitters).
  2. COUNT_TYPE  -- the FanGraphs "Standard" counting-stat preset (TBF, IP,
                    K, BB, HR, H, R, ER, HBP for pitchers / PA, AB, H, 2B,
                    3B, HR, R, RBI, BB, SO, HBP, SB, CS, SF for hitters) --
                    needed so trailing windows can be built by differencing
                    two cumulative snapshots.

VERIFIED IDS -- the RATE_TYPE custom column ids below (36, 37, 217, 62, 122,
13, 70, 47, 48, 49 for pitchers; 6, 23, 34, 35, 37, 38, 39, 50, 61 for
hitters) are NOT a guess -- they're the exact ids already live and validated
in scripts/mlb_data_refresh.py (see its validate_pitchers / validate_splits
header assertions), reused here unchanged.

STILL UNVERIFIED -- COUNT_TYPE = "0" is FanGraphs' Standard counting-stat
preset. type="8" was tried first (per this repo's earlier attempt) and
CONFIRMED WRONG by the owner's first --dry-run-headers: it silently rendered
FanGraphs' Dashboard view (rates + WAR, no raw counts at all) instead of a
counting-stat set -- the give-away was seeing W/L/SV/G/GS and ERA/FIP/WAR
with no TBF/K/BB/HR/H/R/ER anywhere in the merged header. type="0" has not
yet been confirmed the same way. Run with --dry-run-headers FIRST (fetches
exactly one date -- the real, DB-discovered season opener, guaranteed
non-empty -- prints the resulting column headers, writes nothing) and
confirm TBF/IP/K/BB/HR (pitchers) or PA/AB/H/BB/SO/HR (hitters) are actually
present before doing a real range. If "0" is ALSO wrong, don't guess a third
preset number -- switch COUNT_TYPE to the "c,<id>,<id>,..." custom-column
form the *_RATE_TYPE constants above already use successfully, with
explicit ids for each counting stat (verified one at a time, the same way
the rate ids were). Everything downstream (extraction, CSV shape, part 2's
loader) is agnostic to exactly which ids/preset produced the columns, since
it reads by header name -- only the COUNT_TYPE constant needs to change.
Every populated date this script writes still gets validated against
REQUIRED_{PITCHER,HITTER}_COLS and will raise loudly (not write a partial/
wrong file) if a column silently disappears mid-range -- e.g. FanGraphs
changing a preset -- rather than fabricate the rest of the season quietly.
The FIRST populated (non-empty) date of every real run also prints its full
merged header prominently, precisely because COUNT_TYPE has still only ever
been exercised manually / via dry run, never end-to-end by a real run.

Usage (PowerShell, from repo root):
    python scripts/fetch_fangraphs_daily.py --group pitchers --dry-run-headers --season 2024
    python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024
    python scripts/fetch_fangraphs_daily.py --group hitters --season 2024
    python scripts/fetch_fangraphs_daily.py --group pitchers --start 2024-04-01 --end 2024-04-07

    # No browser needed -- scans already-dumped CSVs for files corrupted by
    # a misclassified Cloudflare challenge (0-row markers on a post-opener
    # date, or files whose count columns are entirely blank) and deletes
    # them so the next real run re-fetches those dates:
    python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024 --repair

Re-running is idempotent: any date whose CSV already exists is skipped, so a
killed/interrupted run just resumes.
"""

import argparse
import csv
import io
import os
import random
import socket
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright, Error as PlaywrightError

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "data" / "fangraphs"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

CHROME_PROFILE = REPO_ROOT / "data" / "chrome-profile"
CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEBUG_PORT = 9222

# Randomized delay between requests (seconds) -- a fixed ~2s interval is
# itself a fingerprint Cloudflare can key a challenge off of; a random
# range is cheap insurance and was requested after repeated challenges hit
# a fixed-delay run.
REQUEST_DELAY_MIN_S = 3.0
REQUEST_DELAY_MAX_S = 10.0


def polite_delay():
    time.sleep(random.uniform(REQUEST_DELAY_MIN_S, REQUEST_DELAY_MAX_S))


# How many times to retry a single date's fetch after a detected challenge
# (or a suspicious 0-row read on a post-opener date) before giving up loudly
# with no file written.
MAX_CHALLENGE_RETRIES = 5

# The single reused tab leaks renderer memory across hundreds of sequential
# navigations in a long run and eventually crashes ("Aw, Snap!" / target
# crashed) -- distinct from a Cloudflare challenge (see PageCrashed / recovery
# path below). How many times to close the dead page, open a fresh one on the
# SAME browser/context (the persistent profile / solved Turnstile session
# lives at the context level, not the page, so this doesn't lose it), and
# retry the same date before giving up loudly with no file written.
MAX_CRASH_RECOVERIES = 3

# Proactively recycle the tab every N dates (close + reopen) to release
# accumulated renderer memory before it gets a chance to crash on its own.
RECYCLE_EVERY_N_DATES = 25

# FanGraphs' leaderboard only has ~1500 rostered players; the previous
# 2000000000 "show everything" value forces the renderer to build one giant
# DOM table per request, which is exactly the kind of per-page memory load
# that contributes to the tab crash above. 5000 is a safe cap well above the
# real player count with no truncation risk -- verified with --dry-run-headers
# that the full list still comes back.
PAGEITEMS = 5000

# ── VERIFIED custom-column ids, reused unchanged from mlb_data_refresh.py ──
PITCHER_RATE_TYPE = "c,13,36,37,47,48,49,62,70,122,217"
#                      IP K/9 BB/9 LD% GB% FB% xFIP gmLI SIERA K-BB%
HITTER_RATE_TYPE = "c,6,23,34,35,37,38,39,50,61"
#                     PA AVG BB% K% OBP SLG OPS wOBA wRC+

# ── UNVERIFIED preset -- confirm with --dry-run-headers, see module docstring ──
# type=8 was tried first and confirmed WRONG (owner's first dry run): it
# renders FanGraphs' Dashboard view (rates + WAR, no raw counts) instead of
# a counting-stat set. type=0 is FanGraphs' Standard preset (raw counting
# totals: W/L/ERA/G/GS/IP/TBF/H/R/ER/HR/BB/SO for pitchers;
# G/PA/AB/H/2B/3B/HR/R/RBI/BB/SO/SB/CS for hitters) -- still needs a
# --dry-run-headers confirmation before a real run, same as type=8 did.
# If this is ALSO wrong, don't guess a third preset number -- switch to the
# "c,<id>,<id>,..." custom-column form the verified *_RATE_TYPE constants
# above already use successfully, with explicit ids for each counting stat.
COUNT_TYPE = "0"  # FanGraphs "Standard" counting-stat preset

REQUIRED_PITCHER_RATE_COLS = {"IP", "K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "LD%", "GB%", "FB%"}
# TBF and strikeouts-column NAME are the actually-unverified part of the count
# preset (FanGraphs' "Standard" pitching set may label strikeouts "SO" rather
# than "K", and may not expose TBF/BF at all) -- checked with OR-candidates
# below instead of a rigid required-set, so a real rendering difference still
# fails loudly without over-fitting to a guessed exact header.
REQUIRED_PITCHER_COUNT_COLS = {"IP", "BB", "HR"}
PITCHER_COUNT_K_CANDIDATES = ("K", "SO")
PITCHER_COUNT_TBF_CANDIDATES = ("TBF", "BF")
REQUIRED_HITTER_RATE_COLS = {"PA", "BB%", "K%", "wOBA", "wRC+"}
REQUIRED_HITTER_COUNT_COLS = {"PA", "AB", "H", "BB", "HR"}
HITTER_COUNT_SO_CANDIDATES = ("SO", "K")

# The exact column set the (verified) rate-only request renders -- used by
# --repair to tell "count columns" apart from rate columns in an already-
# dumped merged CSV, so it can spot files where every count column came back
# blank (the signature of a challenge silently corrupting only the count
# half of a date).
KNOWN_RATE_COLS_BY_GROUP = {
    "pitchers": {"#", "Name", "Team", "IP", "K/9", "BB/9", "LD%", "GB%", "FB%", "xFIP", "gmLI", "SIERA", "K-BB%"},
    "hitters": {"#", "Name", "Team", "PA", "AVG", "BB%", "K%", "OBP", "SLG", "OPS", "wOBA", "wRC+"},
}


# ─────────────────────────────────────────────────────────────────────────────
# Chrome lifecycle -- identical pattern to scripts/mlb_data_refresh.py so the
# owner reuses the same logged-in / already-solved-Turnstile profile.
# ─────────────────────────────────────────────────────────────────────────────
def is_port_open(host, port, timeout=1):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def kill_chrome():
    print("  Closing all Chrome processes...")
    result = subprocess.run(["taskkill", "/F", "/IM", "chrome.exe"], capture_output=True, text=True)
    print("  Chrome processes terminated." if result.returncode == 0 else "  (No Chrome processes found or already closed)")
    time.sleep(3)


def launch_chrome():
    print(f"  Launching Chrome with remote debugging on port {DEBUG_PORT}...")
    print(f"  Profile: {CHROME_PROFILE.resolve()}")
    proc = subprocess.Popen(
        [
            CHROME_PATH,
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={CHROME_PROFILE.resolve()}",
            "--no-first-run",
            "--no-default-browser-check",
            "--restore-last-session",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    time.sleep(2)
    for _ in range(60):
        if is_port_open("127.0.0.1", DEBUG_PORT, timeout=2):
            print("  Chrome is ready and listening on port 9222.")
            return proc
        if proc.poll() is not None:
            _, stderr = proc.communicate()
            raise RuntimeError(f"Chrome exited immediately (code {proc.returncode}).\nSTDERR: {stderr.decode('utf-8', errors='ignore')[:500]}")
        time.sleep(0.5)
    proc.kill()
    raise RuntimeError("Chrome did not start listening on port 9222 within 30 seconds.")


def get_season_first_game_date(season: int):
    """SELECT min(slate_date) FROM games WHERE year=season AND is_final --
    the real Opening Day for this season, so the fetch never wastes requests
    on the empty pre-season window. Returns None (never raises) if
    DATABASE_URL is unreachable or psycopg2 isn't installed -- this script
    must not hard-require the DB; callers fall back to --start."""
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    try:
        import psycopg2
        conn = psycopg2.connect(db_url, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT min(slate_date) FROM games "
                    "WHERE extract(year from slate_date) = %s AND is_final",
                    (season,),
                )
                (result,) = cur.fetchone()
            return result
        finally:
            conn.close()
    except Exception as e:
        print(f"  NOTE: couldn't look up season {season}'s first game date from the DB ({e}).")
        return None


def ensure_chrome():
    if is_port_open("127.0.0.1", DEBUG_PORT):
        print("  Chrome already listening on port 9222.")
        return
    print("Chrome needs to be relaunched with remote debugging.")
    print("WARNING: This will close all Chrome windows. Save any work!")
    if input("Press Enter to continue, or type 'no' to cancel: ").strip().lower() == "no":
        sys.exit(0)
    kill_chrome()
    launch_chrome()


# ─────────────────────────────────────────────────────────────────────────────
# URL building
# ─────────────────────────────────────────────────────────────────────────────
def build_url(group: str, type_param: str, season: int, opener: str, as_of: str) -> str:
    # qual=1 (not 0) drops phantom all-zero rows for rostered players who
    # haven't played as-of this date -- a player simply absent from the date's
    # data is the correct "hasn't played yet" signal (cumulative differencing
    # already treats an absent earlier date as a zero baseline). Also shrinks
    # the payload -- less Cloudflare exposure.
    # month=1000 signals "use startdate/enddate for a custom range" on
    # FanGraphs' leaderboard -- also UNVERIFIED against a live render (see
    # module docstring / --dry-run-headers). If a dry run comes back with
    # season-final numbers instead of an as-of-`as_of` cumulative line, this
    # is the other constant to check.
    stats = "sta" if group == "pitchers" else "bat"
    return (
        "https://www.fangraphs.com/leaders/major-league?"
        f"pos=all&lg=all&ind=0&pageitems={PAGEITEMS}&sortcol=0&sortdir=default"
        f"&team=0&stats={stats}&qual=1&v_cr=202301"
        f"&season1={season}&season={season}"
        f"&startdate={opener}&enddate={as_of}"
        f"&type={type_param}&month=1000"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Extraction
# ─────────────────────────────────────────────────────────────────────────────
JS_LEADER_TABLE = """(() => {
// Explicit Cloudflare/Turnstile challenge detection, checked BEFORE the
// generic table search -- a challenge interstitial can otherwise be
// misread as "table not found" (ambiguous with a real page failure) or,
// worse, a stray unrelated table on the challenge page can coincidentally
// match the loose Name/Team header check below and get misread as a
// legitimately-empty results table.
const title = (document.title || '');
const bodyText = document.body ? document.body.innerText.slice(0, 800) : '';

// Renderer/tab crash ("Aw, Snap!") checked FIRST and separately from a
// Cloudflare challenge below -- a crashed tab has no Turnstile to clear and
// must not fall into the unbounded manual-clear wait. See PageCrashed /
// TabManager.recycle() in Python.
if (bodyText.includes('Aw, Snap') || bodyText.includes('Aw Snap')) {
  return 'ERROR:_CRASHED';
}

const hasChallengeMarkup = !!(
  document.querySelector('iframe[src*="challenges.cloudflare.com"]') ||
  document.querySelector('#cf-challenge-running') ||
  document.querySelector('.cf-turnstile') ||
  document.querySelector('#challenge-form')
);
if (title.includes('Just a moment') ||
    bodyText.includes('Verifying you are human') ||
    bodyText.includes('Checking your browser') ||
    hasChallengeMarkup) {
  return 'ERROR:_CHALLENGE';
}

const tables = document.querySelectorAll('table');
// No row-count threshold here (was >20) -- a date with zero games played as
// of the cutoff legitimately renders a table with headers and zero (or a
// couple of header-only) data rows on dates before the season opener, and
// that must be distinguishable from "no table at all" (page failed to
// load), not conflated with it. (Post-opener 0-row reads are handled in
// Python -- see MAX_CHALLENGE_RETRIES -- since cumulative data can never be
// empty once the season has started.)
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return text.includes('Name') && text.includes('Team');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""


class PageCrashed(Exception):
    """The Chrome TAB itself died (renderer out-of-memory / "Aw, Snap!"),
    NOT a Cloudflare challenge -- there is no Turnstile to clear, so this
    must never fall into the unbounded manual-clear wait. Recoverable: close
    the dead page and open a fresh one on the SAME browser/context (the
    persistent profile / solved-Turnstile session lives at the context
    level, not the page), then retry. See TabManager.recycle() and
    MAX_CRASH_RECOVERIES."""


# Substrings Playwright raises when the underlying tab/renderer has died,
# as opposed to "Execution context was destroyed" (a normal, transient
# same-page navigation event that safe_evaluate already retries past).
_CRASH_ERROR_SIGNATURES = (
    "Target crashed",
    "Target page, context or browser has been closed",
    "Target closed",
    "has been closed",
)


def _looks_like_crash(err_text: str) -> bool:
    return any(sig in err_text for sig in _CRASH_ERROR_SIGNATURES)


def is_page_crashed(page) -> bool:
    """Cheap, non-evaluating crash check -- safe to call even when the
    page's JS context is dead. A closed page or a chrome-error:// URL (the
    "Aw, Snap!" interstitial) both mean the tab crashed, not that a
    Cloudflare challenge is showing (that page is still fully alive/evaluable)."""
    try:
        if page.is_closed():
            return True
        return page.url.startswith("chrome-error://")
    except PlaywrightError:
        return True


def safe_evaluate(page, js_code):
    for _ in range(20):
        try:
            result = page.evaluate(js_code)
        except PlaywrightError as e:
            msg = str(e)
            if _looks_like_crash(msg) or is_page_crashed(page):
                raise PageCrashed(msg) from e
            if "Execution context was destroyed" in msg:
                time.sleep(0.5)
                continue
            raise
        if result == "ERROR:_CRASHED":
            raise PageCrashed("page body shows the 'Aw, Snap!' crash screen")
        return result
    return "ERROR:_NO_TABLE_FOUND"


_WAIT_SENTINELS = ("ERROR:_NO_TABLE_FOUND", "ERROR:_CHALLENGE")

# FanGraphs paints the results table's headers immediately, then populates
# rows a moment later via JS -- on almost every post-opener date the FIRST
# read lands in that header-only shell window, not a real challenge. Give it
# this long (within the SAME navigation, no re-goto) to finish populating
# before falling back to the full challenge/retry path.
SHELL_POPULATE_TIMEOUT_MS = 20000


def wait_for_table(page, timeout_ms, expect_rows=False):
    """Poll until the JS returns real table text, or a sentinel (challenge
    detected / no table found) once the timeout elapses. Both sentinels mean
    "not ready" during polling -- the caller decides what to do about it.

    expect_rows=True additionally treats a rendered-but-still-header-only
    table (<=1 line, i.e. no data rows yet) as "not ready" and keeps polling
    -- up to SHELL_POPULATE_TIMEOUT_MS measured from the moment the header
    shell was first seen, not from the start of the whole wait -- to resolve
    FanGraphs' shell-then-populate race within this single navigation. Only
    once that budget is exhausted does it give up and return the header-only
    result, letting the caller's existing challenge/retry logic (a real
    re-navigation) take over -- that path still correctly handles a genuine
    stuck page or Cloudflare block.
    """
    start = time.time()
    shell_seen_at = None
    while (time.time() - start) * 1000 < timeout_ms:
        result = safe_evaluate(page, JS_LEADER_TABLE)
        if result in _WAIT_SENTINELS:
            shell_seen_at = None
            time.sleep(0.5)
            continue
        if expect_rows and len(tsv_to_rows(result)) <= 1:
            if shell_seen_at is None:
                shell_seen_at = time.time()
            if (time.time() - shell_seen_at) * 1000 < SHELL_POPULATE_TIMEOUT_MS:
                time.sleep(0.5)
                continue
            return result  # shell never populated in time -- hand back as-is
        return result
    return safe_evaluate(page, JS_LEADER_TABLE)  # one last read for the final verdict


def tsv_to_rows(raw: str):
    """Parsed FanGraphs leaderboard text -> list of row-lists, header first."""
    lines = [l for l in raw.splitlines() if l.strip()]
    return [l.split("\t") for l in lines]


class TabManager:
    """Owns the single reused Chrome tab. The persistent profile / solved
    Cloudflare session lives at the browser CONTEXT level, not the page --
    so closing and reopening just the page (never the whole browser) both
    releases the leaked renderer memory that causes the "Aw, Snap!" tab
    crash on long runs AND keeps the already-solved Turnstile session."""

    def __init__(self, context):
        self.context = context
        self.page = context.pages[0] if context.pages else context.new_page()

    def recycle(self, reason: str):
        print(f"  [tab] {reason} -- closing and reopening the tab to free renderer memory...")
        try:
            if not self.page.is_closed():
                self.page.close()
        except PlaywrightError:
            pass  # already dead -- fine, we're replacing it anyway
        self.page = self.context.new_page()


def fetch_leaderboard(tabs: TabManager, url: str, allow_legit_empty: bool):
    """Navigate and pull the leaderboard table, with Cloudflare-challenge
    detection/retry AND tab-crash detection/recovery baked in, kept as two
    clearly separate paths with independent retry budgets:

    - CHALLENGE (a real Turnstile, or the table simply never rendering): the
      tab is still alive. Don't write anything, pause with an UNBOUNDED wait
      for the owner to clear it by hand, then retry the SAME url on the SAME
      page. Up to MAX_CHALLENGE_RETRIES retries.
    - CRASH (PageCrashed -- the tab itself died: renderer OOM / "Aw, Snap!"):
      there is no Turnstile to clear and no point waiting -- recover
      immediately by closing the dead page and opening a fresh one on the
      same context (tabs.recycle()), then retry the SAME url. Up to
      MAX_CRASH_RECOVERIES recoveries. This never eats into the challenge
      retry budget above, and vice versa.

    Beyond either budget: raise loudly with nothing written so a re-run of
    the whole script retries this date.

    allow_legit_empty=True is the one case where a 0-row table is trusted
    at face value without any retry -- only used for dates strictly before
    the DB-discovered season opener, where "no games yet" is really true.
    Everywhere else (expect_rows=True below), wait_for_table already resolves
    FanGraphs' normal header-shell-then-populate race within THIS single
    navigation -- the re-navigation retry loop below only fires for a real
    stuck/challenged page, not the routine render race.
    """
    expect_rows = not allow_legit_empty
    attempt = 1
    crash_attempt = 0

    while True:
        try:
            page = tabs.page
            page.goto(url, wait_until="load", timeout=60000)
            if is_page_crashed(page):
                raise PageCrashed("chrome-error:// page detected right after navigation")
            time.sleep(1.5)

            raw = wait_for_table(page, timeout_ms=60000, expect_rows=expect_rows)

            if raw in _WAIT_SENTINELS:
                if attempt > MAX_CHALLENGE_RETRIES:
                    raise RuntimeError(
                        f"Gave up after {MAX_CHALLENGE_RETRIES} retries -- the results table "
                        f"never rendered for {url} (Cloudflare challenge or a genuine page "
                        f"failure). No file written; re-run to retry this date."
                    )
                print("\n" + "=" * 70)
                print(f"  Possible Cloudflare challenge (attempt {attempt}/{MAX_CHALLENGE_RETRIES + 1}) -- "
                      "if you see a security check / Turnstile")
                print("  in the Chrome window, clear it by hand now.")
                print("  Waiting (no timeout) for the results table to render...")
                print("=" * 70 + "\n")
                raw = wait_for_table(page, timeout_ms=24 * 60 * 60 * 1000, expect_rows=expect_rows)  # effectively unbounded
                if raw in _WAIT_SENTINELS:
                    attempt += 1
                    continue  # still stuck even after the unbounded wait -- retry with a fresh navigation
                rows = tsv_to_rows(raw)
            else:
                rows = tsv_to_rows(raw)
        except PageCrashed as e:
            crash_attempt += 1
            if crash_attempt > MAX_CRASH_RECOVERIES:
                raise RuntimeError(
                    f"Gave up after {MAX_CRASH_RECOVERIES} tab-crash recoveries -- the Chrome "
                    f"tab kept crashing ({e}) while fetching {url}. No file written; re-run to "
                    f"retry this date."
                )
            print(f"  [tab] renderer crash detected (recovery {crash_attempt}/{MAX_CRASH_RECOVERIES}): {e}")
            tabs.recycle(reason="crash recovery")
            continue  # retry the SAME url on the fresh tab -- doesn't touch the challenge-retry budget

        if len(rows) <= 1 and not allow_legit_empty:
            if attempt > MAX_CHALLENGE_RETRIES:
                raise RuntimeError(
                    f"Gave up after {MAX_CHALLENGE_RETRIES} retries -- {url} kept rendering "
                    f"0 data rows on a date on/after the season opener, where that's "
                    f"impossible for cumulative data (this is almost certainly a "
                    f"misclassified Cloudflare challenge, not a real empty result). "
                    f"No file written; re-run to retry this date."
                )
            print(f"  0 data rows on a post-opener date (attempt {attempt}/{MAX_CHALLENGE_RETRIES + 1}) "
                  f"-- likely a misclassified Cloudflare challenge, not a real empty result. Retrying...")
            polite_delay()
            attempt += 1
            continue

        return rows


def merge_rate_and_count(rate_rows, count_rows, key_cols=("Name", "Team")):
    """Join the two tables on (Name, Team). Returns (header, rows). Any
    player present in one table but not the other is logged, not fabricated
    -- its missing side's columns are left blank in the merged row."""
    rate_header, rate_body = rate_rows[0], rate_rows[1:]
    count_header, count_body = count_rows[0], count_rows[1:]

    def idx(header, name):
        return header.index(name) if name in header else None

    rk = [idx(rate_header, c) for c in key_cols]
    ck = [idx(count_header, c) for c in key_cols]
    if None in rk or None in ck:
        raise RuntimeError(f"Missing join column {key_cols} in rate={rate_header} count={count_header}")

    count_by_key = {tuple(row[i] for i in ck): row for row in count_body}

    # De-dup rate/count headers so the merged CSV has each column once.
    extra_count_cols = [c for c in count_header if c not in rate_header]
    merged_header = rate_header + extra_count_cols

    merged_rows = []
    unmatched = 0
    for row in rate_body:
        key = tuple(row[i] for i in rk)
        crow = count_by_key.get(key)
        if crow is None:
            unmatched += 1
            merged_rows.append(row + [""] * len(extra_count_cols))
            continue
        extra_vals = [crow[count_header.index(c)] for c in extra_count_cols]
        merged_rows.append(row + extra_vals)

    if unmatched:
        print(f"    WARNING: {unmatched}/{len(rate_body)} players in the rate table "
              f"had no match in the count table for this date (left blank, not fabricated).")

    return merged_header, merged_rows


def validate_headers(header, required_cols, label, any_of_groups=()):
    missing = required_cols - set(header)
    unmet_groups = [g for g in any_of_groups if not (set(g) & set(header))]
    if missing or unmet_groups:
        raise RuntimeError(
            f"[{label}] missing required column(s) {sorted(missing)}"
            + (f", none of {unmet_groups} present" if unmet_groups else "")
            + f". Actual header: {header}\n"
            f"Fix the type= id(s) at the top of this script and re-run --dry-run-headers."
        )


# ─────────────────────────────────────────────────────────────────────────────
# --repair -- no browser needed. Scans already-dumped CSVs for files
# corrupted by a misclassified Cloudflare challenge under the OLD logic
# (0-row marker written for a post-opener date, or a merged file whose count
# columns came back entirely blank) and deletes them so the next real run
# re-fetches those dates for real.
# ─────────────────────────────────────────────────────────────────────────────
def scan_bad_files(group: str, season: int, db_opener):
    known = KNOWN_RATE_COLS_BY_GROUP[group]
    out_dir = OUT_DIR / group
    bad = []
    if not out_dir.exists():
        return bad
    for path in sorted(out_dir.glob(f"{season}-*.csv")):
        try:
            d = date.fromisoformat(path.stem)
        except ValueError:
            continue
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        if not rows:
            bad.append((path, "file is empty"))
            continue
        header, body = rows[0], rows[1:]

        if db_opener and d >= db_opener and len(body) == 0:
            bad.append((path, "0-row marker on a post-opener date (impossible for cumulative data)"))
            continue

        extra_cols = [c for c in header if c not in known]
        if extra_cols and body:
            idxs = [header.index(c) for c in extra_cols]
            all_blank = all(all((row[i].strip() == "" if i < len(row) else True) for i in idxs) for row in body)
            if all_blank:
                bad.append((path, f"count columns entirely blank: {extra_cols}"))
    return bad


def run_repair(group: str, season: int):
    db_opener = get_season_first_game_date(season)
    if not db_opener:
        print(f"[repair] WARNING: couldn't confirm season {season}'s opener from the DB -- "
              f"the '0-row marker on a post-opener date' check will be skipped (still checks "
              f"for blank count columns).")

    bad = scan_bad_files(group, season, db_opener)
    if not bad:
        print(f"[repair] {group}/{season}: nothing to repair.")
        return 0

    print(f"[repair] {group}/{season}: {len(bad)} file(s) look corrupted by a misclassified "
          f"Cloudflare challenge:")
    for path, reason in bad:
        print(f"  {path.relative_to(REPO_ROOT)}  -- {reason}")

    if input(f"\nDelete these {len(bad)} file(s) so they get re-fetched? [y/N]: ").strip().lower() != "y":
        print("[repair] aborted, nothing deleted.")
        return 0

    for path, _ in bad:
        path.unlink()
    print(f"[repair] deleted {len(bad)} file(s). Re-run the normal fetch command to re-fetch them.")
    return 0


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def main():
    ap = argparse.ArgumentParser(description="Owner-run, headed FanGraphs daily-cumulative scraper (part 1 of 2).")
    ap.add_argument("--group", required=True, choices=["pitchers", "hitters"])
    ap.add_argument("--season", type=int, help="e.g. 2024 -- full season range (season opener .. yesterday/season end)")
    ap.add_argument("--start", help="YYYY-MM-DD (with --end)")
    ap.add_argument("--end", help="YYYY-MM-DD (with --start)")
    ap.add_argument("--dry-run-headers", action="store_true",
                     help="Fetch exactly one date, print the merged column headers, write nothing.")
    ap.add_argument("--repair", action="store_true",
                     help="No browser: scan already-dumped CSVs for challenge-corrupted files "
                          "(0-row marker on a post-opener date, or all-blank count columns) and "
                          "delete them so a re-run re-fetches those dates. Reports before deleting.")
    args = ap.parse_args()

    today = date.today()

    if args.season:
        season = args.season
    elif args.start and args.end:
        season = date.fromisoformat(args.start).year
    else:
        ap.error("give either --season YYYY or both --start and --end")

    if args.repair:
        return run_repair(args.group, season)

    db_opener = get_season_first_game_date(season)

    if args.start:
        range_start = date.fromisoformat(args.start)
    elif db_opener:
        range_start = db_opener
        print(f"[fetch_fangraphs_daily] season {season} first game date (from DB): {db_opener}")
    else:
        ap.error(
            f"Could not determine season {season}'s first game date from the DB "
            f"(DATABASE_URL unreachable, or `games` isn't loaded for this season yet). "
            f"Pass --start explicitly to proceed without the DB lookup."
        )

    # The FanGraphs cumulative-window anchor (startdate=) must be the TRUE
    # season opener even if --start restricts the fetch loop to a later
    # sub-range (e.g. re-fetching just one week) -- otherwise a sub-range
    # re-run would silently understate every player's cumulative line.
    opener = (db_opener or range_start).isoformat()

    if args.end:
        range_end = date.fromisoformat(args.end)
    else:
        range_end = min(date(season, 11, 15), today - timedelta(days=1))

    if range_end >= today:
        print(f"[fetch_fangraphs_daily] clamping end date {range_end} -> {today - timedelta(days=1)} "
              f"(never fetch today/future -- today's games aren't necessarily final).")
        range_end = today - timedelta(days=1)

    out_dir = OUT_DIR / args.group
    out_dir.mkdir(parents=True, exist_ok=True)

    rate_type = PITCHER_RATE_TYPE if args.group == "pitchers" else HITTER_RATE_TYPE
    required_rate = REQUIRED_PITCHER_RATE_COLS if args.group == "pitchers" else REQUIRED_HITTER_RATE_COLS
    required_count = REQUIRED_PITCHER_COUNT_COLS if args.group == "pitchers" else REQUIRED_HITTER_COUNT_COLS

    print("=" * 70)
    print(f"  FanGraphs daily-cumulative fetch -- group={args.group}  season={season}")
    print(f"  Range: {range_start} .. {range_end}  (opener anchor {opener})")
    print(f"  Output: {out_dir}")
    print("=" * 70)

    ensure_chrome()

    dates = [range_start] if args.dry_run_headers else list(daterange(range_start, range_end))

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{DEBUG_PORT}")
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        tabs = TabManager(context)

        header_confirmed = False
        written, skipped, empty = 0, 0, 0
        dates_processed = 0

        for d in dates:
            as_of = d.isoformat()
            out_path = out_dir / f"{as_of}.csv"

            if out_path.exists() and not args.dry_run_headers:
                skipped += 1
                continue

            # Proactively recycle the tab every RECYCLE_EVERY_N_DATES dates --
            # renderer memory leaks across hundreds of sequential navigations
            # in a long run and eventually crashes ("Aw, Snap!") on its own;
            # this releases that memory before it gets the chance. Counted
            # against dates actually fetched, not skipped ones, since a
            # skipped date makes no request at all.
            if dates_processed and dates_processed % RECYCLE_EVERY_N_DATES == 0:
                tabs.recycle(reason=f"periodic recycle after {dates_processed} dates")
            dates_processed += 1

            # Only a date strictly before the true, DB-discovered season
            # opener can legitimately have zero rows (cumulative data can't
            # go backwards to empty once the season has started) -- and that
            # sub-opener case is only reachable via an explicit --start
            # earlier than Opening Day. Everything else treats a 0-row read
            # as a suspected challenge and retries instead of trusting it.
            allow_legit_empty = bool(db_opener) and d < db_opener

            print(f"\n[{as_of}] fetching rate table...")
            rate_url = build_url(args.group, rate_type, season, opener, as_of)
            rate_rows = fetch_leaderboard(tabs, rate_url, allow_legit_empty)

            if len(rate_rows) <= 1:
                # Only reachable when allow_legit_empty was True -- a real
                # pre-opener empty date. fetch_leaderboard already retried
                # (and raised) any post-opener 0-row read as a challenge, so
                # reaching here is trusted.
                header = rate_rows[0] if rate_rows else ["Name"]
                print(f"  empty (no games as-of {as_of}, before season opener {db_opener}) "
                      f"-- writing 0-row marker, skipping.")
                if not args.dry_run_headers:
                    with io.open(out_path, "w", newline="", encoding="utf-8") as f:
                        w = csv.writer(f)
                        w.writerow(header)
                    empty += 1
                continue

            polite_delay()

            print(f"[{as_of}] fetching count table...")
            count_url = build_url(args.group, COUNT_TYPE, season, opener, as_of)
            count_rows = fetch_leaderboard(tabs, count_url, allow_legit_empty=False)
            polite_delay()

            header, rows = merge_rate_and_count(rate_rows, count_rows)
            validate_headers(header, required_rate, f"{as_of} rate")
            k_group = PITCHER_COUNT_K_CANDIDATES if args.group == "pitchers" else HITTER_COUNT_SO_CANDIDATES
            validate_headers(header, required_count, f"{as_of} count", any_of_groups=(k_group,))

            if not header_confirmed:
                print("\n" + "#" * 70)
                print(f"  FIRST POPULATED DATE ({as_of}) -- CONFIRM THESE COLUMNS LOOK RIGHT:")
                print(f"  {header}")
                print("  The count-stat columns (K/SO, BB, HR, TBF/BF, ...) have never been")
                print("  confirmed against a live FanGraphs render before -- only the rate")
                print("  columns were. If K/BB/HR aren't genuinely present above, stop now")
                print("  (Ctrl+C) and fix COUNT_TYPE at the top of this script.")
                print("#" * 70 + "\n")
                header_confirmed = True

            if args.dry_run_headers:
                print(f"\n  Merged header ({len(header)} cols): {header}")
                print("  --dry-run-headers: confirmed columns above, nothing written. "
                      "Re-run without the flag once this looks right.")
                return 0

            with io.open(out_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(rows)

            written += 1
            print(f"  -> {out_path.relative_to(REPO_ROOT)}  ({len(rows)} players)")

        browser.close()

    print("\n" + "=" * 70)
    print(f"  Done. Wrote {written} date file(s), {empty} legitimately-empty date(s), "
          f"skipped {skipped} already-present date(s).")
    print("  Next: python scripts/load_fangraphs_from_files.py --group "
          f"{args.group} --season {season}")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
