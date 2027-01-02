# FieldView: MLB

Sport-only notes for MLB. Product direction, status, stack, shared patterns, conventions and the roadmap are in [../PROJECT.md](../PROJECT.md).
The day-view ReView rules it shares with the NBA are in [../nba/PROJECT.md](../nba/PROJECT.md).

---

## MLB (DiamondView)

**Files:** `mlb/diamond-view.html`, `mlb/player-table.html`. Pipeline: `scrape_roster.py` → `scrape_stats.py` → `scrape_show_api.py` → `build_mlb_match.py` → `export_mlb_master.py`.

- **Roster (`rosterType=40Man`; 1,150 on 2026-11-24, offseason: 1,146 `A`, 4 `D60`; ~1,360 in season):** each row carries its raw status code as `roster_status` (`A`, `40M` non-active 40-man, `D60/D15/D7/D10` injured list, `RM` reassigned, `PL` paternity); `injured` is true for `D<number>` only. Traded/released players on no 40-man are absent. DiamondView: injured players are never natural starters, never in sub pools or the batting-order/pitching-staff lists; anyone with 0 PA and 0 IP (`hasPlayed()`) is also excluded from pools/lists. TableView shows all 40-man players with the red INJ tag.
- **Empty-slot fallback (`computeLineup()`):** manual subs → natural starters → any still-empty field zone (except P) filled by the healthy, not-yet-placed batter with the most PA (never a pitcher or the two-way player). Fill-ins get a muted italic position label, a `title` note and a gold note in the sidebar header; "No Player" only if no eligible batter exists.
- **Ratings (`scrape_show_api.py`):** raw snapshot `mlb/data/show_api_live.json` + `mlb/data/ratings_meta.json` (`ratings_as_of` = newest `roster_updates.json` date) → DiamondView "Ratings as of <date>". **Matching (`build_mlb_match.py`):** normalized name + team (`ARI→AZ, WAS→WSH, OAK→ATH`); tiers are team-scoped and need exactly one card: exact, `NAME_ALIASES` (Leo Rivas, Cam Cauley, Robby Ahlstrom, Leo Balcazar), hyphenated-surname truncation; last, if the API team is "FA" and the name is unique among Live cards, a name-only match that must also agree on bats/throws and pitcher-vs-hitter (`fa_agrees()`, 131 players on 2026-11-24). Same-name players only match on name + team. Unmatched → `overall_rating: null` + `mlb/data/unmatched_mlb.txt` (120 on 2026-11-24: 72 `unmatched_no_name`, 48 `unmatched_other_team`; it was 6 in season). A first spot-check of the FA tier found no wrong-person matches.
- **Rating dot** shows `overall_rating`; position label `.player-rank` uses `var(--text)`; popover/bench tags sized up.
- **TableView:** Overview has a Rating column and sorts by it; Batting has BABIP, Pitching has K/BB (both wired into `FLOAT_SORT_COLS` because statsapi sends strings). Sidebar behavior: see the sidebar pattern. `.court-canvas` height is fixed via `--fh`; the page never scrolls at 1280×900/1920×1080.
- **Schema:** `mlb_players_master.json`: `player_id, name, team, team_abbr, position, position_group, position_group_source, player_type, jersey_number, height, weight, bats, throws, batting_stats, pitching_stats, roster_status, injured, match_source, overall_rating`.

---

## ReView (MLB) (v1 2026-12-12)

*Dated history for this section (verification runs, old numbers, superseded calibrations): [docs/HISTORY.md](../docs/HISTORY.md#review-mlb).*

"What happened" page: `mlb/review.html`, the NHL/MLS **day** layout. Reached from the DiamondView header ("ReView") and the home page's MLB ReView card (`SPORTS.mlb.reviewHref`). Day logic is `shared/scripts/espn_review.py` (`DaySport`).
- **Source:** ESPN `baseball/mlb`, month scoreboards `?dates=YYYYMM&limit=1000`, `summary?event=` (~935 KB each), standings `apis/v2/.../standings?level=3&season=<year>`, leaders `apis/site/v3/.../leaders`. US-Eastern days, calendar-year season (`season_2026.json`). The scoreboard's default season is already 2027 spring training, so the script always passes dates.
- **Files:** `mlb/scripts/scrape_review.py` -> `mlb/data/review/`: `day_<date>.json`, `index.json`, `season_<year>.json`. **`.github/workflows/review-mlb.yml`: daily 08:47 UTC + workflow_dispatch**, same permissions/commit pattern as the MLS one, commits only `mlb/data/review/` as "auto-scrape mlb review"; not in `scrape.yml` or `run_mlb.bat`. Flags: `--refetch-all`, `--season`, `--backfill` (resumable: writes each day as it completes, skips stored days), `--max-minutes`, `--remap` (re-runs player matching over every stored day). Three failed requests in a row stop the run cleanly.
- **Games kept:** season types 2 and 3; spring training and the All-Star game are dropped. `stage` `regular | wild_card | ds | cs | ws` from ESPN's notes; `league`, `series` (ESPN's summary line) on postseason games. Team codes: `ARI -> AZ`, `CHW -> CWS`. Status `Final` / `Final/<N>` (extra innings or shortened, `innings`). A suspended game is treated like a postponed one and logged (none seen).
- **Day schema:** `{season, date, fetched_at, box_labels {batting, pitching}, games[], partial?, games_remaining?, pending?, postponed?}`; game = `id, start, status, innings, stage, league, note, series?, neutral, venue, home/away {team, name, score, winner, record}, linescore {away, home: {innings[] (null = unplayed), R, H, E}}, decisions {W, L, S, H[], BS[] as {id, player_id, name, record}}, team_stats {batting, pitching, fielding subset}, box {home, away: batting[] (order, sub, pos, id, player_id, name, stats[]), pitching[] (+ decision)}, scoring[] {inning, half, team, text, away, home}` (text only: ESPN has no scorer field), `highlights[]` (9 games still had clips; the page hides the section).
- **2B / 3B** are not in ESPN's box score: derived from the plays, left blank for a team when they disagree with its team total (3 team-games: SF 05-30, CIN 06-21, DET 07-26, where ESPN's play text lags the official scoring). Total bases is skipped for those rows.
- **Records:** ESPN's are as of each game (all 4,938 team records equal our tally; postseason games carry the regular-season record). Used as is.
- **Player ids:** ESPN publishes **no MLBAM id** (checked boxscore athlete and both athlete APIs), so matching is by name against `mlb_players_master.json`: name + team at the game, then a unique name league-wide, always with a hitter/pitcher role check (`two_way` fits both); still ambiguous -> null. **Linked: 1,033 of 1,473 ESPN athletes; batting rows 44,461 of 52,586 (84.5%), pitching 16,717 of 21,208 (78.8%).** The unmatched are not on the current 40-man master (free agents: Happ, Bell, Arozarena, Springer...). A name that is linked later is filled by `--remap`.
- **Season file:** `standings[30]` (W L PCT, GB computed per division, home/road, RS RA DIFF, streak, L10, ESPN clincher `* x y e`), `postseason {rounds[] {stage, label, matches[], series[]}}` (series built from stored games; 40 game numbers and 40 series lines checked against ESPN's, 0 disagree), `leaders` (12 categories, top 10) with `leaders_source` `espn` (v3 **without** a season param, accepted only if the season returned matches) or `computed` (H HR RBI W SV K counted from our box scores).
- **Page:** Day | Season, arrows over stored days, date picker (default the latest day), tiles (F/N, PPD / Canceled, doubleheader and series notes), day top 5s Hits, HR, RBI, pitcher strikeouts, total bases. Game panel: linescore with R/H/E, W/L/S line, team stat bars, scoring summary, batting and pitching boxes (away first) with The Show chips. Season: Standings (AL/NL), Postseason, Leaders. Logos are ESPN's `500-dark` set (NYY and SD vanish otherwise). Names link to `diamond-view.html?team=<team_abbr>&player=<MLBAM id>`.
- **DiamondView "not in the lineup":** `benchId` / `playerCardHtml()`: a `?player=` on the loaded team who is not on the field opens his card ("Not in the current lineup"); x, Esc, empty-field click and team switch close it; sidebar toggle Off: ignored.
- **Off-season / rollover (simulated on a temp copy):** off-season and spring training change nothing; the first 2027 regular-season final writes `season_2027.json` and switches the index. Until ESPN publishes 2027 standings and leaders, the standings guard keeps none and leaders are computed.
- **Check:** `mlb/tests/check_review_mlb.py`.
- **Not built:** play-by-play, win probability, probable pitchers, per-game WAR.

---

## Player sidebar: this sport (shared pattern in the root PROJECT.md)

- **Per-sport differences:**
  - **MLB** — replaces the batting-order/pitching-staff column (`body.sb-open`; the field doesn't resize); header **Sidebar On/Off toggle**, `localStorage` key `fieldview_mlb_sidebar` (default ON; OFF = original popover + full hover card; `?player=` written only when ON). Everything computed client-side from `batting_stats`/`pitching_stats` (statsapi rates are strings — use counts). Qualifiers: batters PA ≥ 3.1×G, SP IP ≥ 1.0×G, RP IP ≥ 0.25×G, G = 162 once the season is complete else the max games played (`leagueG`). **`inningsPitched` is in thirds** ("85.2" = 85⅔, `ipToNum()`). Pitchers ranked within role (SP if GS ≥ half of games). Two-way players get both sections. Field height is fixed (`--fh`), never `min-height`.

---

## Known Outstanding Bugs: this sport

- **MLB The Show API 403 to the GitHub runner** (every scrape run since 2026-11-17 except 12-08; again on 12-29: 3 tries, then "Keeping the existing snapshot"). The snapshot holds ratings as of 2026-11-06 (roster update 27) and DiamondView's caption says so. The same API answered 200 from the owner's machine on 2026-12-30, so the block is on the runner's side; a fix would need a different egress or a local pull (nothing done).
