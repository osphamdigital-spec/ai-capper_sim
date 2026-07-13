# MLB Static Data Dictionary

Reference for every static stat file in `data/mlb/`. Grouped by entity (batter, pitcher, team, park, lineup, bullpen). Row counts are as of 2026-07-05 and drift daily; treat them only as a rough population check.

All files are tab-separated with a header row. Batter and pitcher leaderboard files are keyed by player `Name` + `Team`; team files by `Team`.

---

## Batter splits (per player)

Four files, identical column layout, differing only by the split filter. Keyed by handedness of the **opposing pitcher** (`vs_LHP` / `vs_RHP`) or by venue (`home` / `away`).

| File | Split | Rows |
|---|---|---|
| `splits_home.txt` | Batter, home games only | ~573 |
| `splits_away.txt` | Batter, away games only | ~572 |
| `splits_vs_LHP.txt` | Batter vs left-handed pitching | ~576 |
| `splits_vs_RHP.txt` | Batter vs right-handed pitching | ~581 |

**Columns:** `# · Name · Team · BB% · AVG · OBP · wRC+ · PA · K% · SLG · wOBA · OPS`

| Stat | Meaning |
|---|---|
| BB% | Walk rate (BB / PA) |
| AVG | Batting average |
| OBP | On-base percentage |
| wRC+ | Weighted runs created, park- and league-adjusted; 100 = league average |
| PA | Plate appearances **in this split** — the sample-size guard |
| K% | Strikeout rate (K / PA) |
| SLG | Slugging percentage |
| wOBA | Weighted on-base average (overall offensive value) |
| OPS | On-base plus slugging |

> **Sample-size note:** early-season split PA is tiny (top rows show 2–5 PA with wRC+ 800+). Anything consuming these should apply a PA floor or regress to league mean.

---

## Pitcher platoon splits (per pitcher)

Two files, keyed by handedness of the **hitter** faced. Same columns.

| File | Split | Rows |
|---|---|---|
| `pitcher_splits_vs_LHH.txt` | Pitcher vs left-handed hitters | ~656 |
| `pitcher_splits_vs_RHH.txt` | Pitcher vs right-handed hitters | ~665 |

**Columns:** `# · Name · Team · K/9 · BB/9 · K/BB · HR/9 · K% · BB% · K-BB% · AVG · WHIP · BABIP · LOB% · ERA · FIP · E-F · xFIP`

(The file's raw header inserts `-- Line Break --` placeholder tokens between stat groups — the parser must strip/skip these columns.)

| Stat | Meaning |
|---|---|
| K/9 | Strikeouts per 9 IP |
| BB/9 | Walks per 9 IP |
| K/BB | Strikeout-to-walk ratio |
| HR/9 | Home runs per 9 IP |
| K% | Strikeout rate (SO / TBF) |
| BB% | Walk rate (BB / TBF) |
| K-BB% | K% minus BB% — best single skill proxy |
| AVG | Batting average against |
| WHIP | (Walks + Hits) / IP |
| BABIP | Batting avg on balls in play (luck/defense indicator) |
| LOB% | Left-on-base (strand) rate |
| ERA | Earned run average |
| FIP | Fielding-independent pitching, ERA scale |
| E-F | ERA minus FIP (over/under-performance vs peripherals) |
| xFIP | Expected FIP, normalizing HR/FB to ~10.5% |

> Handedness convention differs by entity: **batter** files are keyed by pitcher hand (LHP/RHP); **pitcher** files by hitter hand (LHH/RHH). A matchup join must use the correct side or it inverts.

---

## Pitcher form / skill leaderboards (per pitcher)

Recent-form and season skill pulls. First three share an identical column set over different date windows.

| File | Window | Rows |
|---|---|---|
| `pitchers_last14.txt` | Trailing 14 days | ~181 |
| `pitchers_last30.txt` | Trailing 30 days | ~214 |
| `pitchers_season_ld_gb_fb.txt` | Season to date | ~230 |

**Columns:** `# · Name · Team · K/9 · BB/9 · K-BB% · xFIP · SIERA · IP · gmLI · LD% · GB% · FB%`

| Stat | Meaning |
|---|---|
| SIERA | Skill-Interactive ERA — ERA estimator accounting for batted-ball type |
| IP | Innings pitched in the window (sample guard) |
| gmLI | Average leverage index when entering games (role/context) |
| LD% / GB% / FB% | Line-drive / ground-ball / fly-ball rate of contact allowed |

(K/9, BB/9, K-BB%, xFIP as defined above.)

`pitchers_xfip_siera.txt` (~231 rows) is the same base set but swaps the batted-ball columns for **Stuff+**:

**Columns:** `# · Name · Team · K/9 · BB/9 · K-BB% · xFIP · SIERA · IP · gmLI · Stuff+`

| Stat | Meaning |
|---|---|
| Stuff+ | Pitch-quality model score (velocity, movement, location); 100 = average |

> 14-day and 30-day windows overlap heavily — treat 14d as "hot/cold now," 30d as "current true talent," season as baseline.

---

## Bullpen (per reliever)

`Bullpen.txt` (~452 rows) — relief-corps status plus recent usage.

**Key columns:** `TEAM · PLAYER · THR · PROJECTED ROLE` then a run of **dated usage columns** (e.g. `Sat7/4 … Mon6/29`) showing appearances/rest, followed by season relief stats:

| Stat | Meaning |
|---|---|
| THR | Throwing hand (L/R) |
| PROJECTED ROLE | Expected bullpen role (closer, setup, etc.) |
| G · IP | Games / innings pitched |
| ERA | Earned run average |
| SV · HLD | Saves / holds |
| SD · MD | Shutdowns (≥0.06 WPA) / Meltdowns (≤−0.06 WPA) |
| SwStr% | Swinging-strike rate |
| K% · K/9 · BB% · BB/9 | Strikeout / walk rates |

> Dated columns encode rest/availability — important for late-game totals and reliever fatigue, but the header layout is wide; parse by position, not name.

---

## Lineup tracker (per player)

`lineup_tracker.txt` (~717 rows) — batting-order history. `Name · Role · Ovr · Last 7 Days` followed by one column **per game date**, each tagged with opposing-pitcher hand (`vs. R` / `vs. L`), holding that day's lineup slot. Use it to infer regular vs. platoon starters and confirm a batter is actually in today's order.

---

## Team batted-ball quality

`team_barrels.txt` (~29 teams).

**Columns:** `# · Team · Barrel% · HardHit% · GB% · FB% · Pull% · LA`

| Stat | Meaning |
|---|---|
| Barrel% | Rate of ideal-EV/LA contact ("barrels") |
| HardHit% | Rate of 95+ mph batted balls |
| GB% / FB% | Ground-ball / fly-ball rate |
| Pull% | Pulled-contact rate |
| LA | Average launch angle |

---

## Park factors (per venue)

| File | Scope | Rows |
|---|---|---|
| `park_factors_all.txt` | All 30 parks | 30 |
| `park_factors_roof_closed.txt` | Retractable-roof parks, roof-closed state | 8 |

**Columns:** `Rk. · Team · Venue · Year · Park Factor · wOBAcon · xwOBAcon · BACON · xBACON · HardHit · R · OBP · H · 1B · 2B · 3B · HR · BB · SO · PA`

| Stat | Meaning |
|---|---|
| Park Factor | Overall run-scoring index; 100 = neutral |
| wOBAcon / xwOBAcon | (Expected) wOBA on contact at the park |
| BACON / xBACON | (Expected) batting avg on contact |
| HardHit | Hard-hit index |
| R, H, 1B–HR, BB, SO, PA, OBP | Component park indices |

> Two roof files let the model swap in roof-closed factors when the roof state is known at fire time.

---

## Housekeeping flags


