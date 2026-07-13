# INPUT CONTRACT — FIRE-TIME GAME DATA

**Status:** v1 — FROZEN candidate (post three-round review)
**Binds:** backtest harness AND live pipeline. They consume the identical shape.
**Principle:** team-level only. No individual confirmed-lineup features. Confirmed
lineups remain a *timing trigger* in live (wait for lock, confirm starter is real),
never a data input. This is what makes a validated method equal the live method.

---

## CHANGELOG — v1 review round (review by gemini / kimi / chatgpt)

Applied before freeze:

- **FIX** park-factor leakage note: prior-season or static multi-year tables ONLY.
  "Season-current is fine" was wrong — a current-season factor leaks later games.
- **FIX** added a mandatory loader hard-fail: `max(stat_date) <= stats_through_date`.
- **FIX** rookie / debut fallback: `gs:0` + `ip:0` → model uses league-average SP
  baseline (instructed in the system prompt, not faked in the data).
- **FIX** weather must be the value *recorded at game time*, never a post-game
  summary (post-game text leaks delay/duration clues).
- **FIX** formalized the `available:false` honesty rule and tied it to the system prompt.
- **ADD** `bullpen_ip_last_3d` / `bullpen_ip_last_7d` — REPLACES `rest_state`.
  Raw innings, not buckets. (Buckets were a hidden analytical threshold; thresholds
  belong to the desks, not the contract.)
- **ADD** `starter.days_rest` — date arithmetic on the game log already pulled.
- **ADD** `doubleheader` — game-level integrity flag so the loader counts bullpen
  IP / rest correctly across same-day second games.
- **PRUNE** `wind_dir_deg` — redundant with the pre-computed `wind_effect` label.
  Stays in Layer B internals; never model-bound.
- **PRUNE** `altitude_ft` — already inside the park factors.
- **KEEP over objection** `pen_era`, `runs_per_game`. Calling them "noise" is an
  analytical judgment; the contract serves cheap data, the desks decide what to ignore.

Deferred (validate signal on this lean contract first, then revisit): FanGraphs
fields (xfip, siera, k_bb_pct, swstr_pct, babip), starter last-3-start form, team
recent-form 14/30d, starter platoon splits, venue splits, defensive efficiency,
opponent-strength, travel.

---

## WHY THIS SHAPE

Every field below is free-sourceable historically (MLB Stats API, Baseball
Reference, Retrosheet) and available pre-game live. Nothing here requires the
paid SportsData.io tier, confirmed-lineup reconstruction, or Statcast.

The model receives this block and outputs the scenario table per SCHEMA_CONTRACT.
It does NOT receive odds — odds are applied by Layer B *after* the model returns,
as the edge filter. The model predicts the game; the market never touches its reasoning.

---

## LEAKAGE RULE (non-negotiable)

All stat fields are **as-of the morning of game_date**, never season-final.
A game on 2024-05-15 sees stats through 2024-05-14 only. Season-final stats
for an April game leak the future and produce fake edge. The backtest loader
must enforce this cutoff per game; if it can't, the field is dropped, not faked.

`stats_through_date` is stamped on every record so the cutoff is auditable.

**Loader hard-fail (mandatory):** for every game, the loader MUST assert
`max(stat_date_touched) <= stats_through_date` and abort the build on violation.
A silent leak is worse than a missing field. This is a build-breaking check, not
a warning.

**Park factors do NOT use the current season.** Use the prior season or a fixed
multi-year table (e.g. 2021–2023 for 2024 predictions), refreshed once each
offseason. A current-season-inclusive factor for a May game includes Jun–Sep
games that hadn't happened yet — that is leakage even inside a multi-year blend.

---

## THE CONTRACT

```json
{
  "game_id": "2024-08-01-NYY-BOS",
  "slate_date": "2024-08-01",
  "stats_through_date": "2024-07-31",
  "doubleheader": 0,
  "park": {
    "stadium": "Fenway Park",
    "park_factor_runs": 1.04,
    "park_factor_hr": 0.97,
    "roof": "open"
  },
  "weather": {
    "temp_f": 82,
    "wind_speed_mph": 12,
    "wind_effect": "out_to_lf",
    "available": true
  },
  "team_a": {
    "label": "away",
    "name": "New York Yankees",
    "starter": {
      "name": "Marcus Stroman",
      "hand": "R",
      "days_rest": 5,
      "gs": 21,
      "ip": 118.2,
      "era": 4.15,
      "fip": 4.02,
      "k_pct": 16.2,
      "bb_pct": 8.8,
      "gb_pct": 54.2,
      "hr9": 0.85
    },
    "offense": {
      "games": 108,
      "runs_per_game": 4.71,
      "wrc_plus": 112,
      "team_woba": 0.322,
      "team_iso": 0.171,
      "team_k_pct": 22.1,
      "team_bb_pct": 9.0,
      "vs_hand": {
        "split_vs": "R",
        "woba": 0.318,
        "iso": 0.168,
        "available": true
      }
    },
    "bullpen": {
      "pen_era": 3.62,
      "pen_fip": 3.80,
      "bullpen_ip_last_3d": 7.1,
      "bullpen_ip_last_7d": 19.2,
      "available": true
    }
  },
  "team_b": {
    "label": "home",
    "name": "Boston Red Sox",
    "starter": {
      "name": "Kutter Crawford",
      "hand": "R",
      "days_rest": 4,
      "gs": 22,
      "ip": 134.0,
      "era": 3.61,
      "fip": 3.95,
      "k_pct": 24.8,
      "bb_pct": 6.5,
      "gb_pct": 32.1,
      "hr9": 1.45
    },
    "offense": {
      "games": 109,
      "runs_per_game": 4.88,
      "wrc_plus": 108,
      "team_woba": 0.319,
      "team_iso": 0.165,
      "team_k_pct": 21.4,
      "team_bb_pct": 8.3,
      "vs_hand": {
        "split_vs": "R",
        "woba": 0.315,
        "iso": 0.162,
        "available": true
      }
    },
    "bullpen": {
      "pen_era": 4.10,
      "pen_fip": 4.05,
      "bullpen_ip_last_3d": 11.0,
      "bullpen_ip_last_7d": 24.1,
      "available": true
    }
  }
}
```

---

## FIELD NOTES

### Identifiers
- `game_id` — `{date}-{away}-{home}`, US Eastern date (per TIMEZONE_STANDARD)
- `slate_date` — canonical ET date, always parameterised
- `stats_through_date` — the leakage cutoff stamp; = slate_date minus 1
- `doubleheader` — integrity flag, not a signal. `0` = single game, `1` = game 1
  of a doubleheader, `2` = game 2. The loader needs this so bullpen-IP and
  days_rest derivation don't miscount the same-day second game (and so suspended /
  resumed games aren't double-counted). Models may use it or ignore it.

### park
- `park_factor_runs` / `park_factor_hr` — multiplicative, 1.00 = neutral. Sourced
  from PRIOR-SEASON or static multi-year tables only (see leakage rule). Never
  current-season.
- `roof` — open / closed / dome. Affects whether weather applies.
- (`altitude_ft` removed — fully captured by the park factors.)

### weather
- `temp_f`, `wind_speed_mph` — recorded **at game time**, never from a post-game
  summary. Post-game text can encode delays/duration and leaks outcome clues.
- `wind_effect` — pre-computed by Layer B into a label the model reads directly:
  `out_to_lf` / `out_to_rf` / `out_to_cf` / `in` / `cross` / `calm`. (The raw
  `wind_dir_deg` is computed and consumed inside Layer B to produce this label;
  it is NOT sent to the model — sending both invites the exact vector math the
  pre-computed label exists to avoid.)
- `available: false` — historical weather may be missing. When false, the model
  treats weather as neutral, not invented.

### starter (both teams)
- The pitcher who **actually started** — in every box score, free, no
  lineup-card reconstruction needed.
- `hand` — R / L. The single most important platoon input.
- `days_rest` — calendar days since the starter's previous start. Date arithmetic
  on the same game log used to confirm his identity; near-zero marginal cost.
- `k_pct`, `bb_pct`, `gb_pct`, `hr9` — derivable from counting stats + IP if not
  directly served.
- **Rookie / debut fallback:** a pitcher making his MLB debut (or first start of a
  reconstructable window) will show `gs: 0`, `ip: 0`, and rate stats of `0`/`null`.
  The loader serves these literal values — it does NOT fabricate a stat line. The
  *system prompt* instructs the model to treat such a starter as a league-average
  SP baseline rather than reading the zeros as real. There is deliberately no
  `available` flag on the starter block: starter identity is load-bearing and
  always present; the zeros plus the prompt rule handle the debut case.

### offense (team-level)
- `runs_per_game`, `wrc_plus`, `team_woba`, `team_iso` — team aggregate, not
  per-batter. Deliberate simplification. (`runs_per_game` retained over reviewer
  objection: whether it is redundant with wOBA is a desk-level analytical call,
  not a contract decision.)
- `vs_hand` — team performance vs the opposing starter's hand. `split_vs` states
  which hand. Highest-value contextual field. **Hardest field to source free** —
  as-of-date team splits require rolling aggregation over game logs / PBP
  (Retrosheet / MLB Stats API has no clean "team splits as of date X" endpoint).
  If it can't be reconstructed cleanly for a game, set `available: false` rather
  than approximating; the model falls back to the non-split team line.

### bullpen
- `pen_era`, `pen_fip` — team relief aggregate as-of-date. (`pen_era` retained
  over reviewer objection, same reasoning as `runs_per_game`.)
- `bullpen_ip_last_3d` / `bullpen_ip_last_7d` — raw relief innings thrown in the
  trailing 3 and 7 days, as-of-date. REPLACES the old `rest_state` buckets: same
  box-score parse, strictly more information, and it removes a hidden analytical
  threshold (rested/normal/depleted) from the contract. Each desk sets its own
  fatigue thresholds. **Doubleheaders / suspended games are the main correctness
  risk here** — the loader must use the `doubleheader` flag to avoid miscounting.
- `available: false` — if relief IP can't be derived, the model treats the bullpen
  as normal/neutral workload.

---

## `available` FLAGS — THE HONESTY MECHANISM

Blocks carrying `available` (`weather`, `offense.vs_hand`, `bullpen`) force honest
degradation: when a field can't be sourced for a historical game, it's flagged
false and the model is instructed — **in the system prompt** — to treat it as
neutral rather than hallucinate a value. This keeps backtest and live identical:
live will occasionally have the same gaps (missing weather, early-season thin
splits, underivable relief IP).

Base-load-bearing fields (`starter` identity, team `offense`, `park`) carry NO
`available` flag — they are always sourceable, or are a precondition for making a
pick at all. The one edge case on a load-bearing field — a debut starter with no
history — is handled by the rookie fallback above, not by an availability flag.

The exact neutral-handling and rookie-baseline instructions live in the system
prompt assembled by `build_prompt.py`, so the contract and the prompt stay in sync.

---

## WHAT IS DELIBERATELY ABSENT

- Individual batter lines, ISO, handedness per hitter
- Confirmed batting order
- Specific injured players (captured indirectly via team offense as-of-date)
- FanGraphs fields (xfip, siera, k_bb_pct, swstr_pct, babip) — DEFERRED. Free and
  non-leaking, but held back to validate win-prediction signal on the lean
  contract first. Re-add as a deliberate v1.1 bump, not by accident.
- Pitch-mix / arsenal (Statcast, paid)
- Barrel%, exit velo (Statcast, paid)
- Umpire (free umpire data is unreliable historically; revisit only if a
  validated model wants it)
- Recent-form windows, venue splits, starter platoon splits, defensive
  efficiency, opponent-strength, travel/rest-of-schedule (DEFERRED — add only
  after a model proves win-prediction signal on this lean contract)
- **Odds of any kind** (applied post-model by Layer B, never seen by the model)

---

## RE-AUTHORING IMPLICATION

Every method doc must be rewritten to consume THIS contract and only this
contract. A method that references "Judge OUT", per-batter ISO, umpire zone,
travel, FanGraphs fields, or `rest_state` buckets is referencing fields that do
not exist. The re-authoring round binds each model to these exact keys, plus the
mandatory EXECUTION CONTRACT section (RUNNABLE_CODE vs LLM_ESTIMATION) that
retires the fictional engine claims.

**STATUS (2026-07-13):** this v1 contract and the `docs/archive/REAUTHORING_PROMPT.md`
that embedded it are retired -- Method 1 flipped to v2, which consumes
`docs/FEATURE_CONTRACT_v2.md`'s feature_engine vector instead (see
`docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` and `docs/OPEN_ITEMS.md`). This file is
kept only because `scripts/run_method1_local.py`/`scripts/backtest_method1.py` still
reference the v1 shape for historical comparison.

---

## RESOLVED (were open questions in draft)

1. `vs_hand` as-of-date splits — documented as the hardest free field; defaults to
   `available: false` when it can't be reconstructed cleanly.
2. `park_factor` source — prior-season or static multi-year table, refreshed each
   offseason. Never current-season.
3. `rest_state` thresholds — REMOVED. Replaced by raw `bullpen_ip_last_3d/7d`;
   thresholds now belong to each method doc, not Layer B.
4. FanGraphs fields — DEFERRED, not included. Validate the lean contract first.
