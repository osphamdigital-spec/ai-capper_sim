# FanGraphs daily-cumulative backfill

Two-script pipeline, split because FanGraphs' leaderboard sits behind a
Cloudflare Turnstile that needs one human click — headless/CC cannot pass it.

- **Part 1 — `scripts/fetch_fangraphs_daily.py`** — Mark runs this, headed,
  in PowerShell. Dumps raw CSVs to `data/fangraphs/{group}/{date}.csv`. Never
  touches the database.
- **Part 2 — `scripts/load_fangraphs_from_files.py`** — CC runs this. No
  browser. Reads the dumped CSVs, matches players, upserts into Postgres.

Migration `docs/db/schema_v1_2.sql` must be applied first (additive-only:
`pitcher_counts_daily`, `hitter_counts_daily`, two windowing views). Already
applied to the local docker Postgres as of this writing — re-running it is
harmless (`IF NOT EXISTS` / `CREATE OR REPLACE`).

---

## Part 1 — owner runs this (PowerShell, headed Chrome)

One-time per machine: Chrome + the persistent profile at
`data/chrome-profile` (same one `scripts/mlb_data_refresh.py` already uses)
must be available. The script launches/reuses it automatically.

**The as-of mechanism is confirmed working.** `startdate`/`enddate` +
`month=1000` correctly returns each player's cumulative line through
`enddate`, verified against a live render during the owner's first attempt —
no further sanity-check of that mechanism is needed.

**`qual=1`, not `qual=0`.** `qual=0` renders a phantom all-zero row for every
rostered player who simply hasn't played yet as-of that date — those aren't
real data, and cumulative differencing already treats an absent earlier date
as a zero baseline, so a missing row is the correct "hasn't played" signal.
`qual=1` drops those phantom rows at the source (smaller payload too, less
Cloudflare exposure). Old dumps fetched under `qual=0` still load cleanly:
`load_fangraphs_from_files.py` defensively skips any zero-volume row at load
time regardless of which `qual` value produced the file (see Part 2).

**Start date is now DB-driven, not hardcoded.** The default fetch range for
`--season YYYY` starts at the real Opening Day —
`SELECT min(slate_date) FROM games WHERE year=YYYY AND is_final` — read from
the local Postgres (`DATABASE_URL`, same default as every other loader), so
the empty pre-season window is never scraped. If the DB is unreachable (or
`games` isn't loaded for that season yet), the script does **not** silently
guess a date — it errors out asking for an explicit `--start`:

```powershell
# normal case -- DB reachable, range_start resolved automatically
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024 --dry-run-headers

# DB unreachable / games not loaded yet -- must give --start explicitly
python scripts/fetch_fangraphs_daily.py --group pitchers --start 2024-03-20 --end 2024-03-20 --dry-run-headers
```

`--start`/`--end` still override the loop range when given (e.g. re-fetching
one week) — the FanGraphs cumulative anchor itself always stays pinned to
the true DB-discovered season opener regardless, so a partial re-fetch never
understates a player's cumulative line.

**Step 0 — verify the count-stat columns before a real run.** FanGraphs' raw
counting-stat preset — currently `COUNT_TYPE = "0"` (FanGraphs' Standard
preset: TBF/IP/K/BB/HR/H/R/ER/HBP or PA/AB/H/2B/3B/HR/R/RBI/BB/SO/HBP/SB/
CS/SF) — is still not confirmed against a live render. `type="8"` was tried
first and is CONFIRMED WRONG: the owner's first `--dry-run-headers` showed
it silently falls back to FanGraphs' Dashboard view (rates + WAR, no raw
counts — W/L/SV/G/GS and ERA/FIP/WAR came through but no TBF/K/BB/HR/H/R/ER
anywhere), unlike the rate columns (IP, K/9, BB/9, xFIP, SIERA, K-BB%,
LD%/GB%/FB%, PA, BB%, K%, wOBA, wRC+) and the as-of mechanism itself, both
already confirmed working. Run the dry-run again with the corrected preset:

```powershell
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024 --dry-run-headers
python scripts/fetch_fangraphs_daily.py --group hitters --season 2024 --dry-run-headers
```

This fetches exactly one date, prints the merged column headers, and writes
nothing. Clear the Turnstile when the Chrome window shows it (the script
waits indefinitely — no need to rush). Confirm the printed header list
contains at minimum: `IP, BB, HR` and either `K` or `SO` (pitchers) /
`PA, AB, H, BB, HR` and either `SO` or `K` (hitters). If any are missing,
the actual rendered header is printed too — if `"0"` is *also* wrong, don't
guess a third preset number; switch `COUNT_TYPE` to the `"c,<id>,<id>,..."`
custom-column form the `*_RATE_TYPE` constants already use successfully,
with explicit ids for each counting stat verified one at a time. Every real
(non-dry-run) run also prints this same merged header prominently on its
first populated date (bracketed by a row of `#`), and every populated date
re-validates the columns automatically and raises immediately rather than
silently writing a bad file, so a mid-range drift can't slip through
unnoticed.

Repeat the dry run for `--group hitters` too — the two groups use separate
FanGraphs stat pages and the same preset id may not render identically.

**Cloudflare challenges are now detected explicitly and never silently
misread as empty.** An earlier version of this script only checked "did a
table with 0 rows render" to decide a date had no games — but FanGraphs data
is *cumulative from the season opener*, so once the loop starts at the real
Opening Day (see above), **no in-range date can ever legitimately be
empty**. A real run hit this: dates 2024-04-01 through 04-04 got written as
"empty" and skipped, even though 2024-03-31 already had 106 pitchers — those
were Cloudflare challenges misclassified as empty results, and the 0-row
marker meant those dates silently never got retried.

Fixed: the page is now checked for explicit challenge markers (page title,
Turnstile iframe, "Verifying you are human" text) *before* the table search,
and — since no post-opener date can legitimately be empty — a 0-row read on
or after the season opener is now always treated as a suspected challenge,
never as "no games." On detection: **no file is written**, the script pauses
(no timeout, same UX as the very first Turnstile clear) for you to clear it
by hand, then retries the same date, up to 5 times before giving up loudly
with nothing written (so a plain re-run retries that date). You'll see:

```
Possible Cloudflare challenge (attempt 2/6) -- if you see a security check / Turnstile
in the Chrome window, clear it by hand now.
Waiting (no timeout) for the results table to render...
```

A genuinely empty date is now only possible **before** the DB-discovered
season opener (only reachable if you pass an explicit `--start` earlier than
Opening Day) — that case alone still writes a trusted 0-row marker CSV
immediately, no retry needed.

**Refinement: the shell-then-populate race no longer costs a re-navigation.**
FanGraphs paints the table's headers immediately and fills in the data rows
a moment later — on almost every post-opener date, the very first read
landed in that header-only window, not a real challenge, and the earlier
version of this fix treated that as a suspected challenge and did a full
re-navigation retry (roughly doubling requests per date). Now, for any date
where rows are expected, a header-only read is polled *within the same
navigation* for up to ~20s while FanGraphs finishes populating rows, before
ever falling back to the re-navigation/manual-clear path. A normal date now
resolves in one fetch per table (two total: rate + count), same as before
this whole fix chain started — the "Possible Cloudflare challenge... Retrying"
banner should now be rare, appearing only for an actual challenge or a
genuinely stuck page, not on routine dates.

**Delay between requests is now randomized (3–10s)**, not a fixed ~2s, to
reduce how fingerprintable the request pattern is to Cloudflare.

**The tab crashes ("Aw, Snap!") on long runs — now detected and recovered
automatically, distinct from a Cloudflare challenge.** A single reused tab
leaks renderer memory across hundreds of sequential navigations and
eventually crashes. That crash used to get misdetected as a Cloudflare
challenge — the script would hang waiting for a manual Turnstile clear that
would never come, since there's no Turnstile on a dead tab. Now:

- **Crash detection is explicit and separate from challenge detection.** A
  crash is recognized by `page.is_closed()`, a `chrome-error://` URL, a
  Playwright error whose message indicates the target died ("Target
  crashed", "Target closed", etc.), or the page body showing "Aw, Snap!" —
  none of which a live (even Turnstile-blocked) page ever produces.
- **Recovery is automatic, not a manual-clear wait.** On a detected crash the
  script closes the dead page and opens a fresh one on the *same*
  browser/context — the persistent profile and any already-solved Turnstile
  session live at the context level, not the page, so nothing is lost — then
  retries the same date. Up to 3 recoveries (`MAX_CRASH_RECOVERIES`) before
  giving up loudly with no file written (so a re-run resumes). This budget is
  entirely separate from the Cloudflare-challenge retry budget above — a
  crash never consumes a challenge retry and vice versa. You'll see:
  ```
  [tab] renderer crash detected (recovery 1/3): Target crashed
  [tab] crash recovery -- closing and reopening the tab to free renderer memory...
  ```
- **Proactive recycling** closes and reopens the tab every 25 dates
  (`RECYCLE_EVERY_N_DATES`) regardless of whether a crash has happened yet,
  to release accumulated renderer memory before it gets the chance:
  ```
  [tab] periodic recycle after 25 dates -- closing and reopening the tab to free renderer memory...
  ```
- **`pageitems` dropped from `2000000000` to `5000`.** FanGraphs only has
  ~1500 rostered players; the old value forced the renderer to build one
  enormous DOM table per request, which is exactly the kind of per-request
  memory load that fed the crash. 5000 is a safe cap well above the real
  player count — verified with `--dry-run-headers` that the full player list
  still renders unchanged.

The Cloudflare-challenge path itself (a real Turnstile, page still alive) is
untouched — still an unbounded manual-clear wait, only entered when the page
demonstrably has NOT crashed.

**Rate and count stay two separate requests, not combined into one.**
Combining them into a single custom-column (`c,<id>,...`) request was
considered — it would halve Cloudflare exposure per date — but this repo
does not have verified custom-column ids for the raw counting stats (only
the `*_RATE_TYPE` ids are verified), and mixing unverified ids into the same
request that carries the already-trusted rate columns risks corrupting both
halves at once instead of just one. Revisit this once/if the counting-stat
ids get verified individually.

**Step 1 — the real run**, once headers check out:

```powershell
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024
python scripts/fetch_fangraphs_daily.py --group hitters --season 2024
```

You'll be prompted once to clear the Turnstile (first page load only — every
subsequent date reuses that solved session, same persistent-profile pattern
as `mlb_data_refresh.py`; if a challenge comes back mid-run you'll be
prompted again, same UX). Two requests per date (rate table + count table),
a randomized 3–10s delay between requests, so a full season (~215 dates)
takes a while — let it run, it's resumable:

```powershell
# if killed partway, just re-run the same command — already-dumped dates
# are skipped (idempotent, checked by file existence)
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024
```

Repeat for `--season 2025` and `--season 2026` (2026 will stop at
yesterday — never fetches today/future, since today's games aren't
necessarily final).

**What to expect on screen:** one block per date, normally resolving in a
single fetch per table (no re-navigation) even though FanGraphs briefly
renders an empty table shell before populating it —
`[2024-04-05] fetching rate table...` then (if non-empty)
`[2024-04-05] fetching count table...` then
`  -> data/fangraphs/pitchers/2024-04-05.csv  (### players)`. A pre-opener
empty date (only if you overrode `--start` earlier than Opening Day) shows
`empty (no games as-of DATE, before season opener ...) -- writing 0-row
marker, skipping.` The "Possible Cloudflare challenge... Retrying" banner
should now be rare — it only fires when a table still hasn't rendered
properly after ~20s of in-page polling, which means an actual challenge or a
stuck page, not the routine header-then-rows render. A final summary line:
`Wrote N date file(s), M legitimately-empty date(s), skipped K
already-present date(s).`

**Sanity check the dumps** before handing off to Part 2:

```powershell
Get-ChildItem data\fangraphs\pitchers | Measure-Object   # should be ~season length
Get-Content data\fangraphs\pitchers\2024-04-05.csv -TotalCount 3
```

**If a run was corrupted by a misclassified challenge before this fix**
(0-row marker files on dates that should have data, or files whose count
columns are entirely blank), clean them up before re-fetching — no browser
needed:

```powershell
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024 --repair
```

This scans `data/fangraphs/pitchers/*.csv`, reports every file it thinks is
corrupted and why, and asks for confirmation before deleting anything.
Deleted dates get picked back up automatically the next time you run the
normal (non-`--repair`) fetch command, since the idempotency check is just
"does the file exist."

---

## Part 2 — CC runs this (no browser)

```
python scripts/load_fangraphs_from_files.py --group pitchers --season 2024
python scripts/load_fangraphs_from_files.py --group hitters --season 2024
```

**What to expect:**

1. Builds a player-name index from `players` (already populated by
   `load_pitcher_stats_daily.py` / `load_hitter_stats_daily.py` for that
   season — run those first if `players` is empty for the season).
2. Skips any row whose primary volume stat is zero/blank — `IP`/`TBF` for
   pitchers, `PA` for hitters — before matching or writing, so a player who
   hasn't played as-of that date gets no row at all (not a zero row), for
   both new `qual=1` dumps and any older `qual=0` dumps still on disk. These
   skipped rows are not counted as matched or unmatched (matching never runs
   on them), so they don't affect the match-rate reporting below.
3. Prints the match rate: `match rate: 8214/8300 = 99.0%`. Below
   `--min-match-rate` (default 90%) it **aborts before writing anything** and
   points at `data/fangraphs/unmatched_{group}_{season}.csv` for review
   (name, team, reason — `not_found` or `ambiguous`, and the candidate
   player_ids for ambiguous cases). Never guesses a match.
4. Upserts `pitcher_counts_daily` / `hitter_counts_daily` (raw cumulative
   counts) and updates the existing `xfip`/`siera`/`k_bb_pct`/`fip`
   (pitchers) or `wrc_plus` (hitters) columns on `pitcher_stats_daily` /
   `hitter_stats_daily` — UPDATE only, never inserts a new stat_date row
   there; a large "no-op" count in the printed summary means the Stats-API
   loader hasn't created that (player, date) row yet for this season.
5. Prints final row counts per table.

Re-running is idempotent (`ON CONFLICT ... DO UPDATE`).

---

## Known gaps (documented, not silently missing)

- `pitcher_counts_daily.fb/gb/ld` (raw batted-ball counts) are always
  `NULL` — FanGraphs' leaderboard only exposes GB%/FB%/LD% as rates here,
  with no reliable in-play-ball-count denominator to back the raw counts out
  of. Season `gb_pct` (already filled by the Stats-API pitcher loader)
  remains accurate; a *windowed* GB/FB/LD% is not derivable from this source.
- Windowed SIERA is not derivable (season SIERA is fine — FanGraphs serves
  it directly per as-of date). Same for Stuff+ (`pitcher_stats_daily.stuff_plus`)
  — it's a modeled metric, not a counting stat, so it cannot be windowed by
  differencing at all, season value only.
- `fip` is computed locally (HR/BB/K/IP + a static `FIP_CONSTANT = 3.10`,
  same convention already used in `scripts/fetch_bullpen.py`), not scraped —
  FanGraphs' own FIP column id was never verified, so this avoids relying on
  an unconfirmed id for a value we can derive exactly from data we already
  trust.

## Building a trailing window (e.g. last-14 K/9 for a player through date D)

See the worked example at the bottom of `docs/db/schema_v1_2.sql` — subtract
two `pitcher_counts_daily` / `hitter_counts_daily` rows (`stat_date = D` minus
`stat_date` at or before `D - N`) and divide. The `pitcher_counts_windowable`
/ `hitter_counts_windowable` views expose the same cumulative columns
pre-joined with the season-cumulative ratios for convenience, but the actual
windowing subtraction happens at query time against the two raw dates you
pick — there's no single "last-14" column stored anywhere (by design: that
would fix a window size into the schema that belongs to each method doc, not
Layer B, same principle already applied to `bullpen_ip_last_3d/7d`).
