# FieldView — Project Context

Multi-sport intelligence platform. Live at `fieldviewsports.com` (GitHub Pages custom domain; the old `jwalluww.github.io/fieldview/` URLs redirect). Repo: https://github.com/jwalluww/fieldview (public).

Purpose: FieldView is the product: each sport gets a FieldView (players on the field/court/pitch in their real positions, with substitutions). A TableView (sortable/filterable stat table) exists for every sport but is hidden from navigation (see "TableView hidden"). ReView (recaps, box scores, highlights) has shipped for all six sports.

*Snapshot verified against the live repo and data on 2026-12-30 (after c948b2a). Dated verification runs, old numbers and superseded calibrations live in [docs/HISTORY.md](docs/HISTORY.md).*


**Before working on a sport, read <sport>/PROJECT.md.** Sport-only notes go there, not here.

| File | What is in it |
|---|---|
| [nfl/PROJECT.md](nfl/PROJECT.md) | FormationView, team needs, draft installer, auto-mock, contracts, ReView (NFL), season simulator, Playoff Picker |
| [nba/PROJECT.md](nba/PROJECT.md) | CourtView, contracts, ReView (NBA; the day-view rules NHL and MLB share) |
| [mlb/PROJECT.md](mlb/PROJECT.md) | DiamondView, ReView (MLB) |
| [nhl/PROJECT.md](nhl/PROJECT.md) | IceView, ReView (NHL) |
| [epl/PROJECT.md](epl/PROJECT.md) | PitchView, ReView (EPL), notes shared with MLS |
| [mls/PROJECT.md](mls/PROJECT.md) | PitchView, ReView (MLS; read epl/ too) |

---

## Product direction (owner, 2027-01)

- **The site is a hobby, not monetized (owner, 2026-12-24).** Everything money-related is parked in the "If monetized" block of the Roadmap; no feature is built for revenue.
- **Two halves of the product.** (a) **Roster moves:** FieldView plus in-season / off-season adjustments: the draft today, followed by Team Needs and player valuation, broader NFL roster-building tools, then expansion across sports. (b) **ReView:** what happened, plus projections (playoff odds, projected draft order).
- **Inspiration:** improve on PFN's tools (game picker, season simulator, mock draft simulator, free agency simulator) over time, across six sports. **The edge is modeling, integration with the real depth chart and multi-sport coverage, not content volume.**
- **The auto-mock stays; it becomes the engine of Front Office GM mode** (free agency, then the draft), rather than a standalone feature. See [Front Office](#front-office-v1-2026-12-30-nfl-playoff-picker) and the [Roadmap](#roadmap).

---

## Current status (2026-12-30)

All six sports ship a FieldView (TableView pages are hidden from navigation since 2026-11-20; they still load and are linked from the credits popup) with real data and a real cloud job (`scrape.yml`, six jobs). Every FieldView dot shows the video-game overall rating (0-99, shared `ratingColor()` gradient — copy it verbatim between sports). Counts below are recounted from the committed masters on 2026-12-30 (the Tuesday 2026-12-29 run).

| Sport | State | Players / rated | Ratings source |
|---|---|---|---|
| **NFL** | **Front Office** with the Playoff Picker (`nfl/front-office.html`, see "Front Office"). FormationView (offense + defense together, "Opponent View" phase 1) with a player sidebar (On/Off toggle) and empty-slot fill-ins; TableView (hidden). **Team needs** strip/panel + Fit sort (draft-investment, contract-commitment and weakest-starter rules, see "NFL team needs"). **Draft installer**: pick players (to the bench or a slot), import a Mock Draft Hero export, or **auto-mock** (the CPU drafts the other teams), with a projected rating and a **pick grade** (sequential, repeat-position penalty). `draft_pick` + `draft_round` in the master. **ReView shipped** (`nfl/review.html`, see "ReView (NFL)"). | 2,424 / Madden on 1,895 (78.2%) | **EA drop-api, Madden 27**, newest weekly iteration requested by id (Week 15 as of 2026-12-29) |
| **NBA** | CourtView (positionless subs, undo, **2K/MPG sub sort**, **player sidebar**); TableView (hidden). **ReView shipped** (`nba/review.html`, daily, see "ReView (NBA)"). **ESPN universe** (30 rosters), Basketball-Reference advanced stats and contracts. | 529 / 529 (100%) | **nba2kapi.com** (JSON mirror of 2kratings.com), cloud job, keyless fallback; ratings last changed 2026-12-29 |
| **MLB** | DiamondView with player sidebar + on/off toggle, 40-man roster incl. injured; TableView (hidden). **ReView shipped** (`mlb/review.html`, daily, see "ReView (MLB)"). | 1,192 / 1,013 (85.0%) | **MLB The Show official API** (`series == "Live"`); 403 to the runner again on 2026-12-16, 12-22 and 12-29 (it answered only on 12-08), so the snapshot stays at ratings as of 2026-11-06 (roster update 27) |
| **NHL** | IceView (**player sidebar**, prior-season fallback); TableView (hidden). **ReView shipped** (`nhl/review.html`, daily, see "ReView (NHL)"). No "ratings as of" caption. | 937 / 794 (84.7%; 807 roster + 130 stats-only players) | **nhlratings.net via ScraperAPI** (EA publishes only its top 300 NHL players) |
| **EPL** | PitchView (landscape; **ReView shipped**, `epl/review.html`, daily, see "ReView (EPL)") with 6-formation switcher + **player sidebar**; TableView (hidden). | 691 / 563 (81.5%) | **EA drop-api, FC 27** (EA id == sofifa id); cards unchanged since 2026-10-24 |
| **MLS** | PitchView (landscape) with formation switcher + **player sidebar**; TableView (hidden). **ReView shipped** (`mls/review.html`, daily, see "ReView (MLS)"). | 931 / 724 (77.8%; 2027 roster, 2026 ASA stats, `mls/data/season_meta.json`) | **EA drop-api, FC 27**; unchanged since 2026-10-24 |

- **EA FC has no iterations (checked 2026-12-27):** cards and the response carry no iteration field and EA's ratings page lists an empty `iterations`, so the EPL/MLS fetch is unchanged; their ratings have not moved since 2026-10-24 because EA has not changed them.
- **Ratings-as-of captions:** NFL ("<iteration>, as of <date>" beside the Madden legend), NBA, MLB, EPL, MLS show one; NHL has none (source has no date).
- **`potential` is gone** from MLB, EPL and MLS (no source publishes it). NHL's master still carries `potential` (`Low/Med/High`) but no page shows it.
- **Local-only pieces that remain:** none for the player pipeline. **Spotrac is retired** (2026-11-20): NFL contracts come from nflverse and NBA contracts from Basketball-Reference, both in the cloud jobs. `rookie_scale.json` is refreshed by the weekly prospect step. One-off hand-run script: `fit_rookie_curve.py`.
- **Owner-side steps done:** the NBA 2K and NHL Task Scheduler jobs are deleted, repo secret `NBA2KAPI_KEY` is set (the bulk path is used every run). **Still open (owner):** see "Open items" in the Roadmap.
- **Cloud health (2026-12-30, read from the 12-28 and 12-29 Actions logs):** every scheduled run since 2026-12-12 succeeded. Older run notes: [docs/HISTORY.md](docs/HISTORY.md#current-status-cloud-health).
  - `scrape.yml` (Tuesday 2026-12-29, started 17:44 UTC): all six jobs green; five committed, `scrape-mlb` had nothing new to commit. **No `GUARD:` line.**
    - Madden arrived as **Week 15** ("Wrote 2005 players across 32 teams (Week 15 Ratings)"; 1,895 matched).
    - QBR (29 QBs) and draft prospects (663, `board_last_changed` 2026-12-29) refreshed.
    - nba2kapi works again: "Fetched 659 cards via /api/players/bulk", 162 overall ratings changed.
    - **The Show API blocked again** (403 on all 3 tries, "Keeping the existing snapshot"): a block, not "nothing new".
    - NHL: 1,046 rating rows from 32 fresh teams; `stats-only players: 921 with games, 133 not on the roster endpoint, 130 added, 3 left out` (Reimer, Johansson, Lyubushkin).
    - **MLS (first cloud run of 991fc3b / f982c46):** `Roster season: 2027 (2026 has no matches left (MLS Cup played))`, 15 `club fallback:` lines (all via the previous roster file), `Stats season: 2026`, and the relink step ran (`relink: 0 player_id value(s) changed`).
    - EPL and MLS EA cards unchanged since 2026-10-24.
  - **Playoff odds updated by both NFL workflows:** `review.yml` on 12-28 (2026 week 16, 33 games left) and `scrape.yml` on 12-29 (week 17, 32 games left), 10,000 sims each. `schedule_2026.json` (the Playoff Picker's data) was added after both runs (c948b2a), so its first cloud write is pending.
  - **Push retries:** the loop added on 2026-12-27 is in place, and no job needed a second try (no `push attempt N failed` line in any 12-28 or 12-29 log), so the retry path itself has not been exercised.
  - ReView workflows (12-28 and 12-29, all green): NFL, NBA and NHL committed; EPL committed 12-28 (gameweek 17), nothing new 12-29; MLS nothing new (last data commit 12-19, MLS Cup stored); MLB nothing new (off-season; it logs `GUARD: no day with a final game; no day files written`, the only `GUARD:` in these runs, as designed). Not-red does not mean committed.
- **Not started:** mobile pass (desktop-only by choice).

---

## Stack & pipeline

- Frontend: plain HTML/CSS/JS, no React, no build tools. Hosting: GitHub Pages (100% static).
- Backend: Python 3.11 scrapers; `duckdb`/`pandas` purely as a **build-time join engine** (matching OurLads+Madden+OTC+nflverse contracts etc. is a multi-table join); the flat result is exported to JSON the frontend `fetch()`es. DuckDB-WASM was deliberately rejected ("JSON as the data format, not client-side SQL engines"). Every `.duckdb` file is ephemeral and gitignored (NFL/NBA/EPL/MLB/NHL; MLS has no DB layer) — check this if a sport is added. Raw per-scraper JSON snapshots let a broken match step be re-run without re-hitting a live site.
- **Local Python:** use `fieldview_env\Scripts\python.exe` (system Python lacks duckdb/rapidfuzz). Verify pages with `python -m http.server` + headless Playwright against real data.
- **Automation:** `.github/workflows/scrape.yml`, six jobs (`scrape`=NFL, `scrape-nba`, `scrape-mlb`, `scrape-nhl`, `scrape-epl`, `scrape-mls`), one shared schedule (`cron: '0 10 * * 2'`, Tuesdays 10:00 UTC) + `workflow_dispatch`; no stagger. Every committing step (all workflows) tries `git pull --rebase && git push` up to 5 times with a 5-24 s random wait and fails if all fail (2026-12-27). The `scrape-mls` job also runs `mls/scripts/scrape_review.py --relink` after the export. Every soccer step, plus the NFL contracts/draft/ReView steps and the NBA ESPN/BBR steps, uses `continue-on-error`; a failed fetch keeps the previous snapshot by design. GitHub has started the scheduled run hours late (18:57 UTC on 11-17, 20:30 UTC on 11-24, 21:46 UTC on 12-08, 17:44 UTC on 12-29; the Monday `review.yml` started 23:07 UTC on 12-28). Six more scheduled workflows refresh only ReView data: `review.yml` (NFL, Mondays 13:00 UTC, see "ReView (NFL)"), `review-nba.yml` (NBA, daily 09:00 UTC, see "ReView (NBA)") `review-nhl.yml` (NHL, daily 09:23 UTC, see "ReView (NHL)") `review-epl.yml` (EPL, daily 09:41 UTC, see "ReView (EPL)") `review-mls.yml` (MLS, daily 09:53 UTC, see "ReView (MLS)") and `review-mlb.yml` (MLB, daily 08:47 UTC, see "ReView (MLB)").
- **Data freshness:** the independent Actions health check covers all six sports, source fallback, missed runs and published count drops. See [Data freshness monitoring](docs/DATA_FRESHNESS.md) for coverage, thresholds and notification setup.
- **Cloud jobs' ratings steps:** NFL `scrape_madden_ea.py`; NBA `scrape_nba2kapi.py` (env `NBA2KAPI_KEY`); MLB `scrape_show_api.py`; NHL `scrape_ratings.py` (env `SCRAPERAPI_KEY`); EPL/MLS `scrape_ea_fc.py`. `scrape_qbr.py` runs only in the cloud NFL job (not in `run_nfl.bat`). NFL contracts: `scrape_contracts_nflverse.py`; the NFL job also runs `scrape_draft_prospects.py` and `scrape_review.py`. NBA also runs `fetch_espn_stats.py` (first step), `scrape_bbr_advanced.py` (second) and `scrape_bbr_contracts.py` (third).
- **Local orchestration:** `run_nfl/nba/mlb/nhl/epl/mls.bat` run one sport's pipeline end to end (fail-and-continue per step, never commit); `run_all.bat` chains all six — **it has never completed in one sitting** (two attempts killed by host restarts), low priority since every sport has a cloud job. The bats are for pre-cloud testing. (`.bat` audit 2026-10-31: every `run_<sport>.bat` mirrors its `scrape.yml` job order and calls no retired script. Spotrac is commented out in `run_nfl.bat`/`run_nba.bat` since 2026-11-20.)
- **Retiring a redundant job:** disable, don't delete (Task Scheduler jobs, scraper files, workflow steps — commented out; a retired `schedule_*.bat` gets an early `exit /b 0` + a comment). Retired and left in place: `scrape_madden.py`, `scrape_2kratings.py` (+ `schedule_2kratings_scrape.bat`, `ratings_2k_scrape_state.json`), `nba/scripts/fetch_stats.py` (stats.nba.com; replaced by `fetch_espn_stats.py`), `scrape_sofifa.py`, `scrape_contracts_spotrac.py` (NFL and NBA), `mlb/scripts/scrape_ratings.py` (theshowratings.com), `nhl/scripts/schedule_ratings_scrape.bat` (NHL ratings run in the cloud).
- Task Scheduler (Windows): none left (the owner deleted both retired jobs); the retired `.bat` files stay as no-ops.
- **Site infra:** GA4 `G-TP0M77Z31N` on every HTML page. Custom domain: `fieldviewsports.com` (`fieldview.com` is owned by someone else). The root `CNAME` file is GitHub's (written by Settings -> Pages): don't edit it. The site is served from the domain root, so root-absolute paths start `/`, not `/fieldview/`; `localStorage` is per origin, so preferences saved on the old github.io address did not carry over. Monetization (AdSense, premium networks) is parked: see "If monetized" in the Roadmap.

---

## Workflow notes

- Use ChatGPT for strategy, architecture, design review and diagnosis. Give Codex end-to-end implementation, real-data verification, external-system investigation and deployment.
- Specify verified facts and named edge cases before implementation. Test scripts against real data.
- Long local verification runs go in the foreground, watched (a host restart killed two background runs). Start a new chat when switching sport or feature area.
- For approved work, Codex reviews the diff, commits and pushes, then checks the live repository and deployment. Report verified results, what is live, what needs the next pipeline run, and outstanding owner-side steps (for example, secrets, Task Scheduler or manual commits). End with a plain-language TLDR.
- **Playwright checks** (real data; start `python -m http.server 8765` first; run the ones a change touches): `nfl/tests/` `check_card_overlap.py` (0 card intersections, hard), `check_fill_in.py`, `check_team_needs.py`, `check_draft_bench.py`, `check_draft_reset_grades.py`, `check_auto_mock.py` (200 seeded drafts + the interactive path), `check_season_sim.py` (no server), `check_season_engine.py` (no server), `check_front_office.py`, `check_review.py`, `check_credits_popup.py` (all field views: popup, no scroll), `check_pitch_overlap.py` (EPL/MLS); `nba/tests/check_review_nba.py`; `nhl/tests/check_review_nhl.py`; `epl/tests/check_review_epl.py` (275 checks on 2026-12-11, both viewports); `mls/tests/check_review_mls.py` (437 checks on 2026-12-11, both viewports); `mlb/tests/check_review_mlb.py` (162 checks on 2026-12-12, both viewports). **`check_review_nba.py` used to assume `latest_day` has 6+ games and that the standings include every stored final**: on a snapshot taken mid-evening (2026-12-11 02:29 UTC: 12-10 with 2 of 13 finals, latest_day 12-08 with 2 games) it failed both and crashed. **Fixed 2026-12-11:** the simulated partial day is built from the most recent COMPLETE day with 6+ finals (fails only if the season has none), it goes to the simulated date directly (a real stored partial day can sit before it), and the standings tally accepts, per team, anything between the complete-day tally and the all-finals tally when a partial day exists; it passes 271/271 on the committed mid-evening data (latest_day 12-08 with 2 finals, 12-10 partial).
- **NFL ReView postseason:** both NFL workflows publish named playoff rounds using the existing ReView files (internal weeks 19-22). The Season view retains regular-season standings and leaders. See [NFL ReView](nfl/PROJECT.md#review-nfl-v1-2026-11-21-v2-2026-11-25-partial-weeks-season-data-monday-run-v3-2026-11-28-weekseason-toggle-large-game-panel-player-box-scores) for the ESPN mapping and regression checks.
- **After every push, confirm GitHub Pages deployed** (the live page shows the change); a failed Pages run needs **Re-run failed jobs** (64b363a sat undeployed after the 2026-11-25 outage).

---

## Key cross-sport learnings

**Data sources**
- **Look at the ratings page's network calls before building a scraper.** Official/first-party JSON feeds (EA's drop-api, The Show's API) beat scraping mirror sites: no anti-bot fight, whole pool per call, versioned.
- **Write a replacement source's output in the EXACT old file shape** so downstream matching, position logic and the frontend stay untouched — how Madden, NBA 2K and the soccer ratings were swapped without regressions.
- **A silent fallback-to-last-known-data is only safe if staleness is visible.** Madden kept 24 of 32 teams on August data for weeks. Surface a date, and use a diff-based "ratings as of" caption (carry the date forward if content is identical, bump to today if anything changed) on every sport whose source lacks one.
- **Local-only jobs silently go stale once nothing commits their output.** NBA 2K ratings sat 4 weeks behind and `nba_stats.json` 2.5 months behind (both fixed 2026-10 by moving to the cloud). Every source should run in the cloud or show its staleness on the page.
- **Never hardcode a page-size increment** — advance by what the page returned (NFL/MLB `/v1/stats`, NHL's 100-row cap, sofifa, EA's `totalItems`-only-on-page-1 all bit).
- **Anti-bot is not one problem:** test a complete `User-Agent`/header set with plain `requests` before `curl_cffi` or a paid proxy. A numeric ID in a photo/asset URL may be a real join key or a lookalike — verify by hand in both directions.
- When two real sources disagree on rosters/teams/clubs, that's signal (different snapshots, fake exhibition clubs, transfer lag) — investigate, don't average.
- **A pipeline whose steps merge into shared intermediate files has a required order; a partial re-run can silently zero fields.** (NFL: `scrape_depth` wipes what `scrape_otc`/`scrape_stats` add.) After any partial re-run, compare field coverage (non-null counts) against the previous commit before committing.
- A live re-run produces different real numbers than the original build (rosters and ratings update); that's expected, not a regression.

**Matching**
- Any lookup keyed on a person's name collides with same-name/same-surname players: key by (name, team), require a first-initial match for last-name fallbacks, and look for identical values across different people to find the bugs.
- A name matcher's documented design can be right for its cases and still miss a class (EPL's first-token gate couldn't catch "Mitoma Kaoru" vs "Kaoru Mitoma"). Check the actual gating condition.
- **A tightened name-only tier should require an independent attribute to agree** (MLB: bats/throws + pitcher-vs-hitter; EPL: position group; both also require uniqueness).
- A retry gated behind an expensive fetch strands failures when the fetch is sampled (NBA's 2K trickle froze Lillard unmatched); cheap in-memory re-matches should run every time.
- A scraper's "generic slot" label (NB nickel, reserve labels ED/CB/S/LB/OG/CE/SUS) is not a position — resolve by label where unambiguous, else another source, drop only as a last resort.
- **Use the right roster concept:** MLB's `active` roster silently dropped Judge and ~230 others; the 40-man is the real universe (status codes carried through).

**Frontend**
- A per-zone "pick the best player for this slot" function breaks when two zones share one candidate pool (NHL D1/D2 shared `positionCode 'D'` — fixed; EPL/MLS `computeStarters()` is single-pass for this reason). Check any two zones for the same filter key.
- A shared CSS color is only as safe as its least-typical surface: `var(--text-muted)` on saturated backgrounds and `var(--text-dim)` (`#404660`) on near-black surfaces were both unreadable in places. Check computed contrast on the outlier surface.
- Any table view with a separate mobile card-list path must re-render it from every function that changes the filtered set, not just sort.

---

## Pattern: player sidebar (all six sports)

*Dated history for this section (verification runs, old numbers, superseded calibrations): [docs/HISTORY.md](docs/HISTORY.md#pattern-player-sidebar).*

Hover is light (name / position / rating / INJ); **click opens a sidebar** (360px, `Esc`, the x button, an empty-field click or a team switch close it; the selected card keeps a cyan outline that follows a swap). No hero stat — the old hero is just the first advanced row.
- **Layout:** header (name, jersey, team, position, bio, overall rating, INJ detail) → Advanced Stats → Season Stats grid → Substitutes. Players with no advanced values skip the advanced section.
- **Advanced rows:** raw value + percentile bar + one-line definition. Percentile = % of the qualified same-position population beaten (ties count half, lower-is-better inverted, **capped at 99**, population < 10 → no bar), colored red → amber → green via `pctColor()`. **Style stats** (not good/bad — NFL TTT/aDOT/Air Yd Shr/aDOT Allowed, MLB BABIP) get a **neutral grey bar** and descriptive text ("quicker than N% of QBs"). Percentile math/`pctColor()` is copied between sports — copy it, don't rewrite it.
- **Sample-size gates:** an unqualified player is excluded from every population and shows raw value + definition + a muted **"low sample"** tag, no bar.
- **Season stats grid:** per-position keys with derived rates (Comp%, YPA, YPC… / OPS-family); source blocks spell some keys several ways (NFL `SACK`/`SACKS`, `INT`/`INTs`, `PBU`/`PD`), all handled.
- **Sub comparison:** clicking a substitute opens starter-vs-candidate (season-stat table, better value **bold green**, both players' advanced bars and percentiles, **no deltas**); **Swap in** substitutes, **Back** cancels. Only blocks both players have are compared.
- **`?player=<player_id>`** is written while the sidebar is open (with the other params) and reopens it on load if that player is currently on the field for the loaded team; ignored otherwise, dropped on team switch. **NFL exception (2026-11-25):** a `?player=` on the loaded team who is not on the field also opens, in a "not in the lineup" state (`benchId`, `playerCardHtml()` shared with the normal sidebar): header, advanced and season stats, a muted "Not in the current lineup (depth N)" note, no substitutes/Swap, no card highlight. `?player=` stays while it is open; x, Esc, empty-field click and team switch close it and clear the param; clicking a card, or a personnel change that puts him on the field, switches to the normal sidebar. Another team's player, an unknown id or the toggle Off: ignored. **NBA does the same (2026-12-01):** `benchId` / `playerCardHtml()` in `court-view.html`, note "Not on the court in the current lineup", closed and cleared by x, Esc, empty-court click and team switch.
- **Reset to starters** button in the header: clears manual subs, keeps the personnel/formation choice, refreshes or closes the sidebar; hidden when there are no manual subs.
- **Per-sport differences:**
  - In the sport files: the NFL, MLB and NBA layout notes, and the NHL, EPL and MLS advanced rows ([nfl](nfl/PROJECT.md), [mlb](mlb/PROJECT.md), [nba](nba/PROJECT.md), [nhl](nhl/PROJECT.md), [epl](epl/PROJECT.md), [mls](mls/PROJECT.md)).
- **Per-sport reference (all six sports ship the full pattern; every page has the header toggle `Sidebar: On/Off` with `localStorage` `fieldview_<sport>_sidebar`, default ON, OFF = that page's non-sidebar behavior, and `?team=` + `?player=` written only while ON):**

| | Layout | Qualifier | Populations | Season fallback | Sub sort (`fieldview_<sport>_subsort`) |
|---|---|---|---|---|---|
| **NFL** | Push: field gets right padding, cards slim to 66px < 1500px. OFF = the original full hover card (restored from git) + the per-slot sub dropdown, no padding | QB `att ≥ 14×G`, RB `car ≥ 6.25×G`, WR/TE `tgt ≥ 1.875×G`, G = season max team games (`advanced_meta.json`, `adv_volume`); defenders by snap/target gates | `standard_pos` across all players | none (a per-field season; header names it via `advSeasonOf`) | `madden` / `depth` (default madden) |
| **MLB** | Replaces batting-order/pitching column (`body.sb-open`, `--fh` fixed field) | batters PA ≥ 3.1×G, SP IP ≥ 1.0×G, RP IP ≥ 0.25×G, G = 162 or max GP | batter / SP / RP (`inningsPitched` in thirds, `ipToNum()`) | none (current season) | `rating` / `play` (PA batters, IP pitchers; default play) — also on the batting-order and pitching lists |
| **NBA** | Replaces `.right-col` (flex-stretched column, inner `.sb-scroll`) | `adv_mp ≥ 12×G` (G = season max `adv_games`: 31 on 12-24, prior 82) | master position PG/SG/SF/PF/C (depth chart, else 2K), same season | current → `adv_prev` ("this season: low sample") → raw + low sample | `2k` / `mpg` (default mpg) |
| **NHL** | Replaces `.right-col`; sidebar on its own dark surface (ice stays pale) | skaters GP ≥ 0.3×G and TOI/GP ≥ 8:00, goalies GP ≥ 0.2×G; G = season max skater GP (39 on 2026-12-24, prior 83) | forwards (C/L/R), defensemen, goalies; same season | `prev_season` block (same keys as `skater_stats`/`goalie_stats`): current → prior → raw + low sample | `rating` / `toi` (GS for the goalie zone; default toi) |
| **EPL** | Replaces `.right-col`; pitch sized to `--fh` (viewport height, capped 806px) | minutes ≥ 30×G, G = max over players of max(`starts`, round(minutes/90)) (16 on 2026-12-24 → 480 min) | `position_group` GKP/DEF/MID/FWD | none (current season only; FPL has no prior-season data) | `rating` / `min` (default min) |
| **MLS** | same as EPL | minutes_played ≥ 30×G, G = round(max `minutes_played`/90) (44 on 2026-12-24 → 1,320 min) | `position_group` G/D/M/F (keepers skip the advanced section) | none | `rating` / `min` |

---

## Pattern: external ratings APIs — gotchas

**EA drop-api** (`https://drop-api.ea.com/rating/{slug}`, slugs `ea-sports-fc` / `madden-nfl` / `nhl`; verified from a GitHub Actions runner too). Shared fetcher: `shared/scripts/ea_ratings.py` → `fetch_all(slug, extra_params, min_total, validate)`.
- **`drop-referrer: https://www.ea.com/games/{slug}/ratings` is REQUIRED** — without it EA answers 200 with LAST season's data (and `nhl` returns zero items). `x-feature` is not needed.
- **EA's CDN caches by URL (~10 min) and ignores that header** → every request carries a random `cb=` cache-buster.
- **`totalItems` is only valid on page 1**; page size is capped (100 FC/Madden, 50 NHL; larger `limit` → 400); advance by the count returned.
- Headless Chromium/Chrome is blocked at ea.com's *page*; the API needs no browser (plain `requests` works).
- **Guards:** `fetch_all` returns `None` (caller keeps its old snapshot, exit 0) on a failed/truncated pull, duplicate card ids, total below `min_total`, or a failed `validate` edition check. Edition checks: **FC** has no version marker (avatars say "FC25") → men's total (`gender=0`) ≥ 17,000 (last season 16,228, now 17,849) and ≥ 0.97× the previous snapshot, ≥ 500 EPL / 650 MLS cards, ≥ 18 / 28 clubs; **Madden** → ≥ 50% of `avatarUrl` contain `madden-nfl-27` (bump `EDITION_MARKER` for Madden 28), one iteration, 32 teams, total ≥ 1,800 and ≥ 0.97× previous; **NHL** (unused) would be `NHL27` in `avatarUrl`, but EA publishes only the top 300 players and has no external ids.
- Card fields: FC `id` (= sofifa id), `firstName/lastName/commonName`, `overallRating`, `team.label`, `leagueName` (`Premier League`, `MLS`), `position.shortLabel`, `gender`; Madden adds `iteration {id,label}`, `age`, `yearsPro`, `college`, `archetype`, no usable external id. **No `potential`, no per-card date** in FC. A forced bad fetch (header dropped) is rejected by these guards.

**The Show (MLB):** `mlb26.theshow.com/apis/items.json?type=mlb_card` (25/page, loops `total_pages`), keep `series == "Live"` (~2,084 cards); plain `requests` + Chrome UA, no Cloudflare/ScraperAPI. **No MLB player id, no potential.** A truncated pull (< 1,500 Live cards) keeps the old snapshot. **Returned 403 to the GitHub runner from 2026-11-17 to 12-02; answered again on 2026-12-08** (see Known Bugs).

**nba2kapi (`https://api.nba2kapi.com`):** free JSON mirror of 2kratings.com, MIT repo `wkoverfield/nba2kapi`, fan-made, **no stated terms or attribution rule**, refreshed ~weekly, 2K27 current. `GET /api/players/bulk?teamType=curr` (`X-API-Key`; counts as one request) returns the whole current-era pool; the keyless `GET /api/public/players?teamType=curr&limit=100&cursor=…` (60 requests/min/IP, ~7 pages) is the fallback. **No NBA player id, no jersey number.** Card fields: `name, slug, team (full name; offseason free agents = "Free Agency"), teamType, overall, positions[], height, attributes{threePointShot,drivingDunk,…}, gameVersion, lastUpdated, ratingHistory, playerUrl`. Documented rate limits disagree (100 vs 500/hour).

**ScraperAPI:** used only by NHL's `scrape_ratings.py` (~139 requests/month of a 1,000 free-credit plan, unverified). Keep the `SCRAPERAPI_KEY` secret.

---

## TableView hidden (2026-11-20) and landscape soccer pitch

- **TableView is hidden from every nav, not deleted.** Every field view's header slot and the home page's second card are live ReView links since 2026-12-12. The six table pages (`nfl/depth-chart.html`, `nba|mlb|nhl|epl|mls/player-table.html`) still load at their URLs and are listed under **"League tables"** in the shared Credits & disclaimer popup (`shared/site.js` `fillCredits(box, true)`, popup only, not the footer). No page links to a missing page.
- **EPL/MLS landscape pitch:** [epl/PROJECT.md](epl/PROJECT.md).

---

## Front Office (v1 2026-12-30: NFL Playoff Picker)

A "Front Office" section per league, **NFL first, NBA next** (it already has contracts). Reached from the header of the NFL FormationView and NFL ReView and from a third, NFL-only card on the home page. No links to tools that do not exist yet.

**Playoff Picker** (shipped) details: [nfl/PROJECT.md](nfl/PROJECT.md).

The [Roadmap](#roadmap) sets the development order. NFL modeling and product details are in [NFL Team Needs strategy](nfl/PROJECT.md#team-needs-product-strategy) and [NFL League Reset](nfl/PROJECT.md#league-reset-vision).

- **Proprietary player valuation research.** Use this and last season's performance, with Madden to steady small samples, and account for position, age and injuries. Project how players may develop over multiple seasons. Keep player value and contract-adjusted value separate. Test whether higher-valued rosters win more.
- **Player sidebar attributes.** Showing game attributes is a separate idea. Source recon on 2026-12-30 found 55 Madden and 40 EA FC attributes under `stats`, 35 nba2kapi attributes under `attributes`, and hitting, fielding, running and pitching fields from The Show. The NBA currently saves `attr_3pt` and `attr_dnk`. The MLB scraper's `KEEP_FIELDS` drops its attributes.
- **League Reset.** All 32 teams redraft in a CPU snake draft from one pool of NFL veterans and eligible college prospects, with optional contracts and player development. Rosters carry into FieldView and a simulated season. Win-now, dynasty and balanced approaches are all intended to be viable.
- **GM mode (formerly Offseason mode).** Pick a team, cut or restructure contracts, re-sign and tag players, run free agency and the draft, then simulate the season and review results. Label the `years_remaining <= 1` free-agent pool "projected". CPU teams sign players in rounds using the auto-mock engine's need x rating x value logic. Team Needs and pick grades react. For 96% of players under contract for 2027, nflverse per-year salary, bonus and guarantee parts add up to the cap number (planning-chat estimate). Team cap space, tag values and asking prices still need research. The owner play-test of the auto-mock (3-4 drafts as LV and other teams, tuning `AUTO_WINDOW` / `AUTO_TEMP`) folds into this work.
- **Advanced mock drafts and trades.** Revisit prospect sources before changing the board. MDH supplied 916 prospects and a 500-row board on 2026-12-22, plus college stats. PFN's grades list has 170 rows (about rounds 1-3). EA CFB 27 has 10,936 cards, 862 of which match prospects, with no ranking. The owner may drop the Mock Draft Hero data pull.

---

## Statistics research (which stats best represent player value)

- **Cross-sport:** "genuinely evaluative metric" (NFL pressure rate, NBA BPM/VORP, MLB WAR/xwOBA, NHL GAR/xG) is its own future project needing new sources; NFL's QB/RB/WR/TE advanced work is the first partial step.

---

## Conventions & gotchas

- **TableView shapes:** (1) uniform box score tabbed by category (NBA); (2) position-gated disjoint stats, row-filtered by tab (NFL/MLB/NHL); (3) metric-lens switching (EPL/MLS); (4) cosmetic rating vs genuine evaluative metric — not yet separated anywhere.
- OurLads codes: `ARZ` (not ARI), `JAX` (not JAC). Team JSON may be a list or dict — normalize with `if type(team_data) is list: team_data = team_data[0]`.
- Minimal targeted edits only; match existing style; no speculative features; plain HTML/CSS/JS; copy `ratingColor()`/`pctColor()` verbatim rather than rewriting.
- **Substitution popover** (`.subs-pop`/`.subs-dot`/`.subs-name`/`.subs-mpg`) is 200px / 22px dot / 13px name / 11px text with `max-height:280px; overflow-y:auto` on NHL/MLB/EPL/MLS; NBA now matches (2026-10-31).
- **Scraper hardening:** test a real header set with plain `requests` before `curl_cffi`; paid proxy only if a full-scale run still won't clear. **Graceful degradation:** keep the last-known snapshot on a failed pull (and show its date); EPL/MLS's dashed "No Player" placeholder is the frontend model.
- Python scripts may print non-ASCII (player names): on Windows set `PYTHONIOENCODING=utf-8` and open files with `encoding='utf-8'`.

---

## Known Outstanding Bugs (all entries re-checked 2026-12-30)

*Dated history for this section (verification runs, old numbers, superseded calibrations): [docs/HISTORY.md](docs/HISTORY.md#known-outstanding-bugs).*

**Open — data**
- MLB: The Show API blocks the GitHub runner (403); ratings held at 2026-11-06. See [mlb/PROJECT.md](mlb/PROJECT.md).
- NFL: re-running an old `review.yml` run fails by design; dispatch a new one. See [nfl/PROJECT.md](nfl/PROJECT.md).
- NFL: 26 players lost their Madden rating in the switch to EA. See [nfl/PROJECT.md](nfl/PROJECT.md).
- NFL: `CE` rows are not flagged injured. See [nfl/PROJECT.md](nfl/PROJECT.md).
- NFL: `attainment` is missing for some players. See [nfl/PROJECT.md](nfl/PROJECT.md).
- NFL: the first-initial stats fallback drops some nickname matches. See [nfl/PROJECT.md](nfl/PROJECT.md).
- NBA: ESPN and Basketball-Reference caveats (null `injury_detail`, placeholder ESPN rates, noisy early values). See [nba/PROJECT.md](nba/PROJECT.md).
- NBA: Westbrook's unexplained 42 rating. See [nba/PROJECT.md](nba/PROJECT.md).
- NHL: no "ratings as of" caption and no raw ratings snapshot. See [nhl/PROJECT.md](nhl/PROJECT.md).
- **Concurrent pushes in `scrape.yml` (retry loop added 2026-12-27):** on 2026-12-02 the NBA job's push was rejected ("cannot lock ref": another job pushed at the same instant), so that week's NBA player data was not committed. Every job since 12-08 committed or had nothing to commit. The retry has not fired yet (no job needed a second try on 12-28 or 12-29), so it is unproven. `git pull --rebase` alone does not cover a same-second race (no stagger, see Stack).
- **MLB/EPL/MLS unmatched lists (2026-12-30):** MLB 179 (`unmatched_mlb.txt`), EPL 128 (`unmatched_epl.txt`), MLS 207 (`unmatched_ea.txt`) — mostly no EA/Live card.
- **`run_all.bat`** has never completed in one sitting (low priority).

**Recorded decisions (not bugs):** released players with no NHL club (Reimer, Johansson, Lyubushkin) stay out of the NHL master; the auto-mock CPU pick keeps the steal bonus (owner, 2026-12-08); injured-list and reserve players are valid substitution candidates in NFL FormationView (INJ badge, `INJURED_SLOTS` unused); EA is the Madden/FC source of truth even where it disagrees with older snapshots; the Free Agency bucket's API ratings are kept as-is.

---

## Roadmap

**Completed**

- **NFL postseason ReView.** Named playoff rounds use the existing ReView data and UI, with standings and leaders kept on a regular-season basis. See the [NFL ReView notes](nfl/PROJECT.md#review-nfl-v1-2026-11-21-v2-2026-11-25-partial-weeks-season-data-monday-run-v3-2026-11-28-weekseason-toggle-large-game-panel-player-box-scores).
- **Codex migration.** Shared and sport-specific guidance now lives in `PROJECT.md`, with repo workflow instructions in [AGENTS.md](AGENTS.md).
- **Data freshness monitoring.** The [GitHub Actions health check](docs/DATA_FRESHNESS.md) covers all six sports.

**Development priorities (in order)**

This order reflects current priorities and dependencies. Priorities can change, and there are no mandatory development deadlines.

1. **Team Needs V2.** Separate immediate starter needs, future needs and depth needs.
2. **Team Needs V3.** Rank prospect fit for the specific draft round using marginal roster value and positional versatility.
3. **Proprietary player valuation and development projections.** Estimate current player value and how it may change over multiple seasons.
4. **Team Needs V4.** Project future roster needs using those valuations and development projections.
5. **League Reset.** Redraft all 32 NFL teams from a shared pool of veterans and eligible college prospects, with optional contracts.
6. **Team Needs V5.** Optimize roster decisions across multiple seasons.
7. **Front Office GM mode.** Manage contracts, free agency, the draft and season results for a franchise.
8. **Advanced mock drafts and trades.** Expand the draft simulator and add trade decisions.
9. **Expansion across sports.** Bring the modeling and roster-building tools to other sports as their data and rules support them.

**Cross-sport valuation opportunities**

- **MLB**. Value minor league players and prospects, including their development and paths to major league roles.
- **NBA**. Combine player and contract valuation with lineup synergy when evaluating roster moves.
- **NHL**. Project player development and evaluate how players fit together when constructing lines.
- **Soccer (EPL and MLS)**. Evaluate transfers and use player fit and cost to build squads.

**Related backlog**

- **Playoff odds / season simulator.** NFL shipped (2026-12-27, see [NFL season simulator](nfl/PROJECT.md#nfl-season-simulator-v1-2026-12-27)). NBA and NHL are the next candidates for this work. The longer-term idea is a shared approach across six sports using team-strength ratings and Monte Carlo simulations of the remaining schedule, with playoff and seed odds and projected draft order in ReView's Season view, including NBA and NHL lotteries.
- **Draft installer Phase 3.** Place real rookies after the draft and revisit the rookie curve when Madden 28 launches.
- **Other draft backlog.** Round hit rates and MDH `team-needs.csv` / `trades.csv` / `team-rosters.json`. The MDH files depend on the permission decision.

**ReView:** all six sports shipped. A new one would follow the same pattern (`shared/scripts/espn_review.py`; day-based sports subclass `DaySport`).
- **NBA ReView later:** a computed Cup tab (group records and tiebreakers would be ours; the six groups can be derived from the schedule).
- **ReView ideas (earmarked):** top stories (ESPN summary `article`/`news` + the NFL news feed, links only); podcasts via RSS; upsets from the summary's odds; game of the week / comebacks from win probability; Madden overperformers; injury list; a curated reporter feed from Bluesky (free) or X (paid per read). The Reddit API is closed to new requests (ended Oct 31 2026), so Reddit stays links only.

**Owner decisions**
- **NFL Opponent View phase 2 (2026-11-18): deprioritized.** Build it only as a separate mode (your offense vs an opponent's defense, no needs/draft) with per-matchup rating-gap coloring, ideally auto-loading this week's opponent in-season.
- **TableView: hidden.** Check GA4 traffic before deleting anything.
- **ReView is a GM analytics view: no fantasy points or fantasy content.** (The hidden EPL table page's FPL-based Fantasy tab predates this and is untouched.)

**Backlog**
- Decide on SUS/LEFT/CE as injured.
- Add an NHL "ratings as of" caption. Sidebar polish if wanted: NHL TableView `evGoals`/`faceoffWinPct`, EPL/MLS prior-season data (no source today).
- NHL TableView: expose `evGoals`, `evPoints`, `faceoffWinPct` (already in the data). More `nflreadpy` sources: `load_ftn_charting()`, `load_nextgen_stats()`, `load_participation()`, `load_combine()`.
- NBA player-name accents (ESPN names have none; display only).
- A real raw-vs-matched ratings audit for MLB (raw snapshot exists) and NHL (needs a persisted snapshot).
- "Genuinely evaluative metric" project (see Statistics). Confirm a full `run_all.bat` run in one foreground sitting.

**Open items (owner / product)**
- **Mock Draft Hero: on hold (2026-12-24; see the Advanced mock drafts and trades note in Front Office).** The permission email (weekly pull of `players.csv`, board, rounds; a CSV/JSON export or shareable mock link) is not being sent for now: the owner may build an own simulator and drop the MDH data pull. Until decided, MDH stays the board source + order fallback and is never mirrored.
- **Custom domain: live since 2026-12-01** — `fieldviewsports.com` (bought 2026-11-28); the `github.io/fieldview` links redirect to it, HTTPS is enforced.
- **GitHub domain verification (still open):** the DNS TXT record (`_github-pages-challenge-jwalluww.fieldviewsports.com`) is live (checked 2026-12-30). What is left: press **Verify** in the owner's **profile** Settings -> Pages (account-level, not the repo's Pages screen). The Pages API still reports `protected_domain_state: unverified` (2026-12-30; site built, HTTPS enforced).

**If monetized (parked; owner says the site is a hobby, 2026-12-24)** — nothing here is scheduled; turning money on is a separate decision.
- AdSense / premium ad networks (AdSense needs a real top-level domain, `fieldviewsports.com` qualifies; premium networks gate on traffic).
- **GA4:** point the web stream URL at `https://fieldviewsports.com` (unconfirmed).
- **Google Search Console:** add a Domain property for `fieldviewsports.com` (DNS TXT) (unconfirmed).
- **Data-source review before any money:** PFN prospect grades (PFN's own editorial work); Basketball-Reference (Sports Reference's data-use page bars sites/tools built on scraped data without a paid license); nhlratings.net via ScraperAPI (proxying past a block); ESPN's unofficial API (every ReView page depends on it); team logos on the MLB ReView page.
- **One hour with a sports/IP lawyer before turning anything on.**

**Future State:** mobile responsiveness pass (desktop-only for now); real per-game soccer formations (needs a match-day lineup provider and a tighter freshness model — parked, not the same as the shipped formation switcher).

**Dropped:** NBA Big/Wing/Guard bucket UI (superseded by positionless subs); OOTP as an MLB ratings source (legal exposure); historical rating trends and player comparison (outside scope); the `www.fieldview.com` CNAME (domain owned by someone else).

---

## Pre-launch hardening (2026-11-15)

- **Site chrome / credits:** `shared/site.js` (last `<script>` of every page, `data-credits="..."`) injects the <768px dismissible notice (`localStorage` `fieldview_smallscreen_dismissed`) and the trademark/credits text. **Home page and the TableViews** get the full footer. **The six field views** (NFL FormationView, NBA CourtView, MLB DiamondView, NHL IceView, EPL/MLS PitchView) carry `data-mode="popup"`: no footer; a **"Credits & disclaimer"** link is appended to `header.header` and opens a modal with the same disclaimer + credits + Home/Privacy/GitHub links from the same `fillCredits()` (one source of truth); it closes on Esc, the x button and a backdrop click. Field views scroll no pixels at 1280x900 / 1920x1080 (NHL/EPL/MLS's bench list now scrolls inside `.right-col`: `contain: size` + `align-self: stretch`, so the pitch/ice column sets the height; before this they scrolled 170-650px). `nfl/tests/check_credits_popup.py` (Playwright) asserts open/close x3, no scroll, no footer. **The no-scroll rule applies to the six field views only:** the home page scrolls (137px at 1280x900) because of its footer, by design (owner decision 2026-11-27); do not flag it in verification. Also `favicon.svg`, `og-image.png` (1200x630 of the home page), `404.html` (root-absolute paths: it is served at any depth), `privacy.html`, per-page description/Open Graph tags.
- **XSS rule:** every page has one `escapeHtml()` (verbatim copy; NFL's `esc` is an alias). **Never put URL params, `localStorage` values, pasted text or scraped/data text into `innerHTML` raw** — always through it (or use `textContent`); the NFL mock import validates `localStorage` on load; `?team=` uses `hasOwnProperty`. Verified by poisoning the master JSON with an `<img onerror>` payload (Playwright). `shared/site.js` uses DOM methods + `textContent` only.
- **Workflow permissions model:** top-level `permissions: contents: read` on every workflow (`scrape.yml`, `review.yml`, `review-nba.yml`, `review-nhl.yml`, `review-epl.yml`, `review-mls.yml`, `review-mlb.yml`, `draft-recon.yml`, `nba-recon.yml`, `review-recon.yml`); each job that commits data (the `scrape.yml` jobs and the `review.yml`, `review-nba.yml`, `review-nhl.yml`, `review-epl.yml`, `review-mls.yml` and `review-mlb.yml` jobs) sets its own `permissions: contents: write`. No `pull_request_target`, no fork-PR triggers. `.github/dependabot.yml` (2026-11-17): `github-actions`, `/`, weekly, nothing else.
- gitleaks full-history scan: only hits are a third-party public Google Maps key + page token inside a scraped page (commit 596c42b, file no longer in the tree; GitHub's secret-scanning alert for it was closed as a false positive on 2026-12-24). **`.gitignore` (2026-12-24):** nothing under the tree is raw scraped HTML (the only tracked `.html` are the site pages); a `website_html_*/` rule was added so a scrape-and-keep folder like the old one cannot be committed again.
