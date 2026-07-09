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

**Step 0 — verify the columns before a real run.** FanGraphs' raw
counting-stat preset (`type=8`, used for TBF/IP/K/BB/HR/H/R/ER/HBP or
PA/AB/H/2B/3B/HR/R/RBI/BB/SO/HBP/SB/CS/SF) has never been rendered by this
repo before, unlike the rate columns (IP, K/9, BB/9, xFIP, SIERA, K-BB%,
LD%/GB%/FB%, PA, BB%, K%, wOBA, wRC+), which reuse ids already verified live
in `scripts/mlb_data_refresh.py`. Run the dry-run first:

```powershell
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024 --dry-run-headers
```

This fetches exactly one date, prints the merged column headers, and writes
nothing. Clear the Turnstile when the Chrome window shows it (the script
waits indefinitely — no need to rush). Confirm the printed header list
contains at minimum: `IP, BB, HR` and either `K` or `SO` (pitchers) /
`PA, AB, H, BB, HR` and either `SO` or `K` (hitters). If any are missing,
the actual rendered header is printed too — edit the `COUNT_TYPE` constant
near the top of `fetch_fangraphs_daily.py` (currently `"8"`) to whatever
FanGraphs preset id actually renders those columns, then re-run the dry run.
Every real (non-dry-run) date also re-validates this automatically and
raises immediately rather than silently writing a bad file, so a mid-range
drift can't slip through unnoticed.

Repeat the dry run for `--group hitters` too — the two groups use separate
FanGraphs stat pages and the same preset id may not render identically.

**Also sanity-check the as-of mechanism itself** (`month=1000` +
`startdate`/`enddate`, also unverified against a live render): run the dry
run against an early date and a late date for the same season (edit
`--season`/temporarily hardcode a different `range_start` for a second dry
run, or just eyeball two early real-run files once you have them) and
confirm a player's `IP`/`PA` is clearly smaller on the early date than the
late one — if every date shows the same season-final number, `month=1000`
isn't actually restricting to the `enddate` cutoff and must be fixed before
trusting any of the data (that would silently leak the whole season into
every date, which is exactly the leakage bug this whole project exists to
prevent).

**Step 1 — the real run**, once headers check out:

```powershell
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024
python scripts/fetch_fangraphs_daily.py --group hitters --season 2024
```

You'll be prompted once to clear the Turnstile (first page load only — every
subsequent date reuses that solved session, same persistent-profile pattern
as `mlb_data_refresh.py`). Two requests per date (rate table + count table),
~2s polite delay between requests, so a full season (~215 dates) takes a
while — let it run, it's resumable:

```powershell
# if killed partway, just re-run the same command — already-dumped dates
# are skipped (idempotent, checked by file existence)
python scripts/fetch_fangraphs_daily.py --group pitchers --season 2024
```

Repeat for `--season 2025` and `--season 2026` (2026 will stop at
yesterday — never fetches today/future, since today's games aren't
necessarily final).

**What to expect on screen:** one block per date —
`[2024-04-05] fetching rate + count tables...` then
`  -> data/fangraphs/pitchers/2024-04-05.csv  (### players)`. A final
summary line: `Wrote N date file(s), skipped M already-present date(s).`

**Sanity check the dumps** before handing off to Part 2:

```powershell
Get-ChildItem data\fangraphs\pitchers | Measure-Object   # should be ~season length
Get-Content data\fangraphs\pitchers\2024-04-05.csv -TotalCount 3
```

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
2. Prints the match rate: `match rate: 8214/8300 = 99.0%`. Below
   `--min-match-rate` (default 90%) it **aborts before writing anything** and
   points at `data/fangraphs/unmatched_{group}_{season}.csv` for review
   (name, team, reason — `not_found` or `ambiguous`, and the candidate
   player_ids for ambiguous cases). Never guesses a match.
3. Upserts `pitcher_counts_daily` / `hitter_counts_daily` (raw cumulative
   counts) and updates the existing `xfip`/`siera`/`k_bb_pct`/`fip`
   (pitchers) or `wrc_plus` (hitters) columns on `pitcher_stats_daily` /
   `hitter_stats_daily` — UPDATE only, never inserts a new stat_date row
   there; a large "no-op" count in the printed summary means the Stats-API
   loader hasn't created that (player, date) row yet for this season.
4. Prints final row counts per table.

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
