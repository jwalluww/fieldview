# FieldView: history

Dated verification runs, before/after numbers, superseded calibration rounds and old cloud-run lists, moved verbatim out of the former root project context document on 2026-12-11 (and again on 2026-12-24 for the NHL, EPL, MLS and MLB ReView sections). Current rules live in PROJECT.md and, since the 2026-12-30 split, each sport's `<sport>/PROJECT.md`; this file is the record.

## Current status (cloud health)

Replaced on 2026-12-30 (the 12-24 block, verbatim):

- **Cloud health (2026-12-24, read from Actions and git log):** every scheduled run since 2026-12-12 succeeded.
  - `scrape.yml` (Tuesdays; GitHub starts it late): 2026-12-16 04:39 UTC and 2026-12-22 17:24 UTC, all six jobs green, both committed; **no `GUARD:` line in either log**. The 12-22 log shows: Madden "Wrote 1955 players across 32 teams (Week 9 Ratings)", QBR 29 QBs (`qbr_last_changed` 2026-12-22), draft prospects refreshed (`board_last_changed` 2026-12-22), **The Show API 403 (3 retries, "Keeping the existing snapshot")** and **nba2kapi HTTP 403 on both the bulk and the public endpoint (previous file kept; it had answered on 12-16)**. `scrape-mlb` committed on 12-16 only (nothing new on 12-22 because the ratings fetch failed).
  - **NHL stats-only roster fix (first cloud proof done):** the log line `stats-only players: ... added` appeared on 12-16 (908 with games, 123 not on the roster endpoint, 120 added, 3 left out) and 12-22 (916 / 136 / 133 added / 3 left out: Reimer, Johansson, Lyubushkin); the master now has 800 `roster` + 133 `stats` players.
  - **MLS season resolution + club fallback (991fc3b, f982c46, pushed 2026-12-24): first cloud proof pending.** The 12-22 run used the old code (roster 1,126 players, master 1,075). Expect on the next Tuesday run (2026-12-29): `Roster season: 2027 (2026 has no matches left (MLS Cup played))`, up to 15 `club fallback:` lines, `Stats season: 2026`, no `GUARD:`.
  - ReView workflows: `review.yml` (NFL, Mondays) 12-15 and 12-21 green, committed both; `review-nba.yml`, `review-nhl.yml`, `review-epl.yml` committed within the last 1-2 days (nba/nhl 12-24, epl 12-23); `review-mls.yml` green daily, last data commit 12-19 (MLS Cup stored); `review-mlb.yml` green daily, last data commit 12-12 (the backfill; off-season, nothing new to commit, as designed). Not-red does not mean committed: an off-season run writes nothing.

## Pattern: player sidebar

 (qualified on 2026-11-27: current PG 53, SG 71, SF 48, PF 42, C 49; prior PG 45, SG 79, SF 55, PF 42, C 54)

## NFL (FormationView)

- At the switch to EA, 26 players that had a rating on the old stale source had none (count unverified since; 2 were depth-1: Art Green ARZ CB, still unrated on 2026-11-27, and Chris Braswell HOU ED, no longer in the master); EA's search and a league-wide last-name+initial scan found no same-person card. J.J. McCarthy matches (NYG QB, 72).

 424 OL joined that way on the 2026-12-07 run, 6 of them missed by the name match (Michael Jerrell, Vega Ioane, Nate Thomas, D.J. Glaze = OTC "Delmar Glaze", James Ester, Mike Onwenu), 0 that the name match had joined to a different row.

 On 2026-12-07 the only fill-in on a team's own packages is **MIN nickel NB <- James Pierre (CB, 77)** (OurLads has no NB row for MIN). `nfl/tests/check_fill_in.py` sweeps every team x 11/12 x its two packages (no empty slot unless nobody is eligible, nobody twice) and the MIN marker/sidebar/sub/Reset path. `check_card_overlap.py` still has 0 card overlaps; its info-only near-miss count rose 24/12 -> 30/18 configs only because it also renders the other scheme's packages (base 4-3 for BUF/NE/PIT, all 3-4 now), whose empty slots now hold fill-ins; the real packages are unchanged.

 Current: 0 card overlaps / 24 near-miss pairs (12 configs); original coords were 8 / 318.

 It replaced the HTML page's `__espnfitt__` blob: ESPN's AWS WAF sometimes answers that page with a 202 challenge (reproduced locally with a full browser header set), which `raise_for_status()` accepts, and every cloud run from 2026-11-17 to 11-28 failed with "blob not found" except the 11-17 scheduled one.

 On that day 28 of the 30 reached the master: Aaron Rodgers (PIT) and Daniel Jones (IND) are on no row of the committed depth-chart files.

 Coverage 2026-12-07: 1,637 of 2,389 (gsis 1,628, pick 1, attainment 8); attainment null on 277 players, 220 now have a round (OL 42 of 50, others 178 of 227); attainment round and `draft_round` never disagree. 

 Coverage of depth-1, non-injured defenders with at least one advanced value (2026-11-27): EDGE 59/94, DI 67/100, LB 61/94, S 32/101, CB 59/116 (the cause of the misses, S especially, has not been investigated on 2026 data).

 — this shipped in d9dd6af on 2026-10-24 and was repaired in 8153527

; before that the layer sat ~17px short at 1920x1080 and shifted every y

## NFL team needs

 Biggest effect on 2026-12-07 data: NYG QB 31 -> 9, but through **Jaxson Dart, not McCarthy**: needs take the top QB by Madden with injury ignored, so NYG's QB1 is Dart (78, IR, 2025 R1, `attainment` null -> `draft_round` 1); J.J. McCarthy (73, `T/Min`) is the backup. The reason line reads "starters rank 20th of 32; young first-round QB (Dart): team's plan" (36 before the discount); 23 of 352 team-group scores moved.

 Effect: LV QB (Mendoza 26/1) 56 -> 14; the other QB1s with investment >= 0.5: ATL Penix 52->21, CAR Young 38->21, CHI Williams 20->8, DEN Nix 47->19, HOU Stroud 31->17, NE Maye 29->12, NO Shough 38->21, WAS Daniels 35->14.

- **Verification (2026-11-17, Playwright, `nfl/tests/check_team_needs.py`, real data, 1280x900 + 1920x1080):** strip is one line (28px), no page scroll with the panel closed or open, panel opens/closes from the strip, the Draft panel, Esc and x, the player sidebar replaces it, works with the toggle Off, chip hover highlights cards, drafting the #4 pick EDGE onto NYJ drops EDGE need live (37 -> 21), Fit sort reorders the board and is descending, `check_card_overlap.py` still 0 card intersections (24 near-miss pairs, unchanged).

 Effect: QB-first teams 10 -> 6 (ARZ, CLE, IND, MIN, NYJ, PIT); #1 needs by group now EDGE 10, QB 6, CB 5, DI 5, OT 4, TE 1, IOL 1; LAC (Herbert 60M/4 yrs) and TB (Mayfield 51.3M/4 yrs) are discounted fully, PHI (Hurts 23.2M/3 yrs) by 0.58.

- **Calibration (2026-11-18):** after the injury rule, QB capital, the QB depth scale and the quality-scaled horizon, QB is the #1 need on **10 of 32 teams** (was 17 before; target 6-10), so `NEED_VALUE.QB` stays **1.00**. #1 needs by group: QB 10, EDGE 9, CB 4, DI 4, OT 3, TE 1, IOL 1. QB-first teams: ARZ, CLE, IND, LAC, MIA, MIN, NYJ, PHI, PIT, TB (all with 0 investment). (Before the contract-commitment rule above.)

 Calibration (2026-12-07 data): LV OT 22 -> 33 ("weak link: Trey Zuhn III (72)"), IND OT 39 -> 49 (Jalen Travis 70), LV IOL 26 -> 33 (Spencer Burford 70; Powers-Johnson's investment is 0.48 now that he has a round); 210 of 352 scores rose, +3.4 on average; #1 needs changed on 5 teams (BUF LB->EDGE, CAR EDGE->CB, JAX EDGE->DI, LAR TE->OT, PHI S->OT).

 (unchanged by both rules; the old rules on the same data: EDGE 10, CB 6, QB 5, OT 2, TE 2, DI 2, WR 2, LB 1, S 1, IOL 1)

## NFL draft installer (Phase 1

 Last run (2026-11-24): 859 prospects, PFN 208/211 joined, consensus 496/500, CFB 27 825/859 (96.0%).

 Per-position slopes differ (F-test p<0.001) and win leave-one-out (QB 3.3 -> 2.0; picks<=32 2.34 -> 2.0), so the published slopes are the shared slope + a ridge-shrunk deviation (lambda 20); `resid_sd` is the leave-one-out SD; predictions are capped at 88 (EA's best launch rookie is 84). Top-10 values are extrapolation (3-4 players per position).

## NFL draft installer Phase 1.5

- Verified 2026-11-15 (Playwright against the fixture): 257 picks parsed, 0 skipped, 257/257 matched; pick 23 KJ Bolden -> NE, pick 112 Chris Peal -> CIN (two stacked TRADE lines).

 Diagnosis: MDH `draft-order.csv` disagreed with OverTheCap's Draft page on 216 of 257 picks and listed 185 as traded. Examples (pick: MDH vs OTC): #4 IND vs NYJ, #7 TB vs ARI, #8 ARZ vs ATL, #9 ATL vs HOU, #13 DAL vs NYJ, #14 BAL vs LV, #18 LAR vs CLE, #21 NYG vs DAL, #22 GB vs NYG, #25 JAX vs PHI. Ground truth (independent reporting): the **Jets hold three 2027 R1 picks** (own, IND's from the Sauce Gardner trade, DAL's from the Quinnen Williams trade), the **Cowboys hold Green Bay's R1** (Parsons trade), **IND and GB have no R1** — OTC matches all of it, MDH none.

 Result (2026-11-17): R1 NYJ #4 own, #6 from IND, #13 from DAL (matches reporting). Not resolved by the structure (several candidate originals, left unlabeled): CLE #18/#20, PHI #25 and TEN #30 (missing CHI/JAX among the 7-2 teams).

- **Verified 2026-11-17 (Playwright, picker):** NYJ shows R1 #4, #6 "from Indianapolis Colts", #13 "from Dallas Cowboys"; DAL shows R1 #21 (unlabeled) and R4 #122 from Pittsburgh; IND and GB show no R1; PHI R1 #5/#25, TEN R1 #1/#30, CLE R1 #18/#20 unlabeled; MIN R3 #69 "from Philadelphia" (PHI's own R3 slot sits at the PHI win% position, so that label is consistent).

 Result: draft_pick 1,620 -> 1,630, all 778 players with a round in `attainment` have one.

 Checks: NYJ #4 CJ Carr QB 1.00 A+; ATL #8 Chris Cole LB (full need) 0.775 B; MIA EDGE Colin Simmons at #3 (full need) 0.95 A+; CIN QB Mestemaker at #6 (QB need ~0) 0.71 B-; NYJ #10 Ahmad Hardy RB (rank 63) 0.32 F;

 10 WRs at fair value (NYJ + padded picks): B .78, C+ .69, D .59, D .55, D .53, then C .65 (the repeat factor bottoms out at 0.2 and later picks' value returns to 1.0). Carr A+ / Cole B .775 / Hardy F .313 unchanged.

 Every other path (manual pick/remove/clear, import, team switch, strip, Team Needs panel open/closed, Draft panel top-3, board badges) was verified in sync with a fresh `computeNeeds()` in `check_draft_reset_grades.py` (1280x900 + 1920x1080).

 **`original_team` (OTC publishes no original owner) is inferred from the ESPN standings** (`site.api.espn.com/apis/v2/sports/football/nfl/standings`, plain requests, W-L-T for 32 teams): teams grouped by win% (ties half), worst first; each group maps to consecutive base slots in every round. Per round and group: a member owning a slot in the range owns its own pick; every other pick in the range is an "outside" pick, and the members owning no slot there are "missing". Exactly one outside pick and one missing member -> `from <member>`; several -> unlabeled (`original_team == team`); compensatory picks (slot > 32) never labelled; a round with < 32 picks is skipped and logged. **OTC's order does not follow the standings exactly** (it puts NE/SEA ahead of CAR, etc.), so a team that owns nothing in its own group's range but holds a pick within `WOBBLE_SLOTS = 4` slots of it is treated as holding its own displaced pick (logged as an "order wobble"), not as a trade. **Fallback:** standings fail or cover < 32 teams -> the older modal-owner method (`_infer_modal`: slot owned by the same team in >= 4 of 7 rounds, >= 3 ahead of the runner-up) and a log line; every pick where the two methods disagree is logged.

## NFL draft auto-mock

- **Sanity (2026-12-07 data, 200 seeded 7-round drafts, no user team, `nfl/tests/check_auto_mock.py`):** ~50-70 ms per draft. R1 per draft: QB 4.95, WR 4.63, OT 4.34, EDGE 4.47, CB 4.03, DI 3.29, IOL 1.98, LB 1.57, TE 1.43, RB 0.67, S 0.64. Consensus top-10 going after pick 20: 0.74 per draft, nearly all Chris Cole (LB, #7, positional value 0.55; an off-ball LB sliding is realistic); the #1 prospect never. Pick - rank: mean R1 -1.1, R2 -0.1, R3 +0.3 (biggest reach ~25-31 picks, the AUTO_WINDOW edge). QBs in R1-3 by teams with QB need < 20: 0.055 per draft (mostly PHI/LAC in R2-3). The interactive half (LV, both sizes): sim to LV's pick, draft to the bench, sim to end, NYJ/TEN/DAL from the list (auto-placed rookies, haul grades), undo, same seed reproduces, New draft, Clear draft, no scroll, no console errors.

## Contracts: Spotrac RETIRED

 Result: 2,399 rows (2,383 gsis); master `years_remaining` 1,777 -> 2,296 (Spotrac's 100-row-per-team page and practice-squad gaps are gone; Madden-rated players without a contract 85 -> 25).

- **Follow-ups (2026-11-20):** the NFL rookie fallback now uses the contract's `guaranteed` column (guaranteed at signing; prorated by years left) instead of `contract_history.guarantees`; **the numbers did not change** (the two are identical in OTC's data: round 1-2 deals are fully guaranteed, round 3+ carry only the signing bonus: Love 53.0M, Miller 21.9M, Young 11.2M, Haulcy 1.6M of 7.1M, Klubnik 1.2M). Spotrac's old 18.0M for Love excluded the already-paid bonus; OTC has no per-year rows for 2026 rookies to do that, so their guarantee stays the at-signing figure (their `NEED` commitment is capped by the draft-investment rule anyway). **NBA `contract_salary` is the per-year AVERAGE of the remaining contract (`cash_total_remaining / contract_years_remaining`), not the total remaining** (that was already what `format_salary` computed; BBR just fixed the year count). Labels now say "Salary (avg/yr)" in CourtView (hover popup + sidebar) and the NBA table header.

- Current data (2026-11-27): `spotrac_contracts.json` 2,403 rows (2,388 with `gsis_id`); master `years_remaining` 2,314 of 2,384, 26 Madden-rated players without a contract; NBA 464 BBR rows (446 matched, 18 unmatched), `contract_salary` 440 of 529, 15 players with >= 12 MPG lack one. The dated results above are from 2026-11-20.

- Needs commitment still works: Herbert $60M/4 yrs and Mayfield $51.3M/4 yrs = commitment 1.0 (full QB $40M), Hurts $23.2M = 0.58; #1 needs by group after the refresh: EDGE 10, QB 6, OT 5, DI 5, CB 4, TE 1, IOL 1.

 **Meaning changed:** the old Spotrac NBA `length_remaining` was wrong for many stars (Curry 1 yr, SGA 1, Wembanyama 1); BBR gives Curry 3 / $59.5M avg, SGA 5. **Gap:** BBR lists standard contracts only: `contract_salary` 513 -> 439 of 525; 75 players lost it, nearly all two-way/minimum deals (15 with >= 12 MPG); 19 BBR rows are not in the ESPN universe (Dillingham, D'Angelo Russell, Batum...). `contract_years_remaining` 524 (old had nulls-as-zero noise) -> 439.

## NFL contracts and `years_remaining`

- **Spotrac moved into the cloud NFL job** (`scrape.yml`: after `scrape_madden_ea.py`, before QBR and `build_db.py`; `continue-on-error: true`). **Spotrac changed its page:** the league-wide `/nfl/contracts/remaining` table is now cut at **100 rows** (it used to serve all ~4,500), which the keep-old guard caught on the first local run (100 rows < 2,000). `scrape_contracts_spotrac.py` now reads the team list from the page's own `<select name=team>` and POSTs `ajax=table` to `/nfl/contracts/remaining/_/team/<slug>` once per team (~60 rows each, under the cap; a 5s crawl delay between the 32 requests, ~3 minutes). The team cell holds the abbreviation twice (`KC|KC`): the first is used. **Keep-old guard:** non-200, a parse failure, fewer than 30 teams or fewer than 1,500 rows keeps `spotrac_contracts.json` and exits 0; a team at 100 rows logs a cap warning. Result: 1,996 rows (was 4,587 under the old all-players view, which also held practice-squad/other rows).

- **Coverage change vs the old file (full local run, 2026-11-17):** `years_remaining` 2,202 -> 1,780, `cash_total_remaining` 2,203 -> 1,781, `cash_guaranteed_remaining` 2,203 -> 974. The lost rows are 53-man-roster-outside players (practice squad etc.: 426 players, 4 with a Madden rating); the guaranteed drop is real: Spotrac leaves the guaranteed cell blank when nothing is guaranteed (**now stored 0, not null (2026-11-18): null means no Spotrac row**; fixed in the scraper and in `build_match.py`/`build_master.py`, so the existing JSON is covered too; `cash_guaranteed_remaining` 974 -> 1,781, equal to `cash_total_remaining`). Everything else (madden 1,841, cap_number 1,803, stats 1,362, age 2,285, gsis 1,859, snap_pct 1,821) is unchanged.

## ReView (NFL)

 Moving the NFL scraper onto it changed nothing: the old and new script, given identical recorded ESPN responses, wrote byte-identical files (apart from `fetched_at`) with the same requests, on the stored data, with `--refetch-all` and into an empty folder.

- **Verified (2026-11-28, `nfl/tests/check_review.py`, Playwright, real data, 1280x900 + 1920x1080, plus the game panel at 1000px and 700px):** default view and `?view=` round trip, weekly top 5s recomputed independently, all four tabs against the data files, panel open/close (tile, Back, x, Esc, click-outside, reload), every box score row of one game against its week file, every stored game has a box score, leader + draft links, outside links, no page scroll/sideways overflow, poisoned data (box strings included), empty/missing box, missing season file. A one-off comparison of three games (CAR-ATL week 2, BUF-LAR OT week 5, PHI-DAL week 12) found all 33 box tables identical to espn.com's web box score pages. Week 12 was a real partial week; the check also still simulates one. Screenshots in `nfl/tests/screens/review_*` (gitignored).

 **All of these answered 200 from a GitHub runner on 2026-11-25** (`.github/workflows/review-recon.yml`, workflow_dispatch only, commits nothing; its earlier failures were a missing `pyarrow`, not ESPN).

 (first scheduled run 2026-11-30, not yet observed; the 2026-11-25 manual run succeeded with nothing to commit)

## ReView (NBA)

- **Verified (2026-12-01):** `nba/tests/check_review_nba.py` (Playwright, real data, 1280x900 + 1920x1080, panel also 1000px / 700px; blocks Google Analytics; a SIMULATED partial / postponed / Cup-final day; CourtView bench card on LAL, BOS, DEN). All stored box scores add up to the team score; standings equal the tally of stored finals. Three games (2OT DET-WAS 11-12, Cup GSW-POR 11-27, NOP-SAC 11-30) matched ESPN's web box score pages value for value. Real 2025-26 postponements, makeups, Cup knockout / final, play-in, playoffs, All-Star and TBD games were run through the scraper's rules.

## NBA (CourtView)

 Matched upstream to the ESPN universe (name+team via `normalize_for_matching`/`NBA_NAME_ALIASES`, then unique name): on 2026-10-31, 2026-27 432/432 and 2025-26 441/582 (the rest are no longer on a roster); the 2026-11-24 file has 481 current and 582 prior rows, 142 unmatched.

 Result (ESPN universe, 2026-10-31): 520/521 rostered players rated (Enrique Freeman has no card); 136 of 656 cards unmatched — 131 are free agents / off-roster, 5 are on a real team (CHA/CLE/NOP/SAC). Gate checks before the switch: coverage 95.9% vs 77.9% for the old file; identical to the old scraper on every row it had loaded after 2K27 launched (the differences were August/undated rows).

 Observed in the cloud: 2026-11-21 "182 overall ratings changed, 250 attribute changes, 2 cards added/removed"; 2026-11-24 "658 ratings unchanged since 2026-11-21 (0 overall ratings moved)".

- **The bulk (keyed) path works in the cloud:** "Fetched 656 cards via /api/players/bulk" on 2026-11-17 (658 on 11-21 and 11-24). On 2026-11-24: 658 cards, 529/529 rostered players rated, 129 cards unmatched (all "Free Agency"). The 2026-10-31 figures above are historical.

 Master on 2026-11-27: PG 96, SG 125, SF 99, PF 94, C 115 (513 from the depth chart, 16 from 2K, 0 coarse). The master also carries **`positions`** (every listed position, primary first, from the same source as `position`: the depth chart's string, else 2K's minus the height, else `[position]`; 247 players list one, 275 two, 7 three on 2026-11-27).

 On the 2026-11-27 data all 150 starters are on court: costs 0 x124, 1 x21, 2 x1, unlisted x4 (DAL Caleb Martin SG, NOP Fears SG, POR Morant SG, SAS Fox PF).

## Known Outstanding Bugs

**Closed on 2026-12-30** (entries verbatim as they stood, then what closed them):

- **nba2kapi 403 (2026-12-22):** both `/api/players/bulk` (with the key) and the keyless public endpoint answered HTTP 403 in the Tuesday run; the previous `nba_ratings_2k.json` was kept (it last changed 2026-12-16, when the key worked). One run so far; watch 12-29.
  - Closed: the 12-29 run fetched 659 cards via the bulk endpoint.
- **NHL ratings:** the 2026-12-08 run logged "WARNING: no ratings table found for DET" yet loaded 32 fresh teams (1,046 rows); it did not recur on 2026-12-11, 12-16 or 12-22 (a transient page, unrelated to the missing master players).
  - Closed: no recurrence on 12-11, 12-16, 12-22 or 12-29 (32 fresh teams, no warning).
- **Madden stuck on Week 9: fixed 2026-12-27, first cloud proof pending (2026-12-29).** A request with no `iteration` kept returning Week 9 while EA had Weeks 10-15 (see "Which iteration" under Madden source). The `madden-nfl-27` avatar share falls through the season (96.4% at Week 15), so the guard is 50% (last season's cards carry 0%; a referrer-less pull was still rejected on 2026-12-27). Postseason ids rank after week 18 by keyword (wild-card, divisional, conference/championship, super-bowl; last season's ids were `20-wild-card-round` ... `23-super-bowl`); offline test `nfl/tests/check_madden_iterations.py`.
  - Closed: the 12-29 run wrote Week 15 Ratings.
- **NHL `season_utils`:** confirmed live on 2026-12-11 (`resolve_seasons()` = 20262027 / 20262027 in season). NHL has no "ratings as of" caption and no raw ratings snapshot.
  - Closed: a verification note, not a bug (the caption / snapshot half stays open).
- **MLS ReView (2026-12-24):** MLS Cup 2026 (VAN 1-0 NE, 2026-12-18) is stored with stage `mls_cup` (`day_2026-12-18.json`). MLB ReView's unmatched names are real free agents (spot-checked 2026-12-24), not a master hole.
  - Closed: verification notes, not bugs.
- **NHL master missing regulars: fixed 2026-12-11, proven in the cloud 2026-12-16 (120 added) and 2026-12-22 (133 added)** (see the NHL section). Still open on purpose: 3 released players with no NHL club (Reimer, Johansson, Lyubushkin) stay out.
  - Closed: proven in the cloud; the released-player exclusion is now a recorded decision.

**Run 44517008627 (2026-11-19):** the NBA (Spotrac 403) and MLS (ASA returned polars frames) failures are fixed; both committed on the 2026-11-21 run.

Spotrac blocked both sports and is retired (see the contracts section).

**Cloud runs since 2026-11-17** (from `git log` and the Actions logs):
- 11-17 manual: all six committed (63ae70b NFL, 7350c5d NBA, a6000d4 MLB, 7a68680 NHL, 948f712 EPL, 37c7ade MLS); NBA ratings came "via /api/players/bulk".
- 11-17 scheduled: NFL 89e839b, EPL 90e6d14, MLS a281101; the NBA job failed because its push was rejected (remote had moved); MLB and NHL succeeded with no new commit.
- 11-19 manual: NFL 1cc69fb, MLB 2868a61, NHL ac236c9, EPL e14dfa8, MLS 6dd7f53; NBA failed.
- 11-21 manual: all six (9f5214e, 8ebe041, 1fd39e8, 442062f, 9166c96, 58904b1), the first with nflverse and BBR contracts.
- 11-24 scheduled: all six (532069a, e27e825, 9f0b24e, a31c93f, 79e82e4, e9c2be6).
- `review.yml`: the first scheduled (Monday) run succeeded; due 2026-11-30 13:00 UTC, it started 2026-12-01 03:23 UTC (commit 08d8aac), before Monday night's game had ended.
- `review-nba.yml`: no run yet.


## NHL (IceView)

Measured on the 2026-12-08 cloud master (810): of the 115 ESPN ids with no `player_id` in the stored box scores, **77 had been in an earlier committed master** (Zibanejad was there through 12-02 and gone on 12-08; the master churned 793-810 from run to run, 907 distinct players ever), **107 were still absent from the live roster endpoint on 12-11 and 8 were back on it**; **104 had games in this season's stats endpoint, 0 were missing from stats**; the DET "no ratings table" warning was unrelated (it did not recur: DET 32 rows, 1,046 rows loaded). Season resolution was not at fault (`resolve_seasons()` returns 20262027 for both, confirmed live; the old "unverified path" worry is closed). The 0-GP exclusion and dedupes are frontend/IceView filters downstream and drop nobody from the master.

- **Result (local run 2026-12-11, committed):** master **810 -> 923** (807 roster + 116 stats-only), rated **712 -> 784** (87.9% -> 84.9%: the 43 unrated stats-only players are mostly sent-down prospects with no nhlratings.net row), skater/goalie stats matched 901/923. Of the 115 ReView ids, 111 are now in; the other 4 are Reimer, Johansson, Lyubushkin (no NHL club) and Zhilkin, which the alias fixed. **ReView re-mapped with `--refetch-all` (11 min): 19,393 of 19,399 box rows mapped (100.0%, was 97.0%), 6 rows unmapped (the 3 released goalies/skaters).** A stats-only player can be an AHL call-up who is back down, so IceView sub lists may now show a few sent-down players with real games; `roster_source` is there if that should be filtered. **Proven in the cloud on 2026-12-16 and 12-22 (see Cloud health).**

## ReView (NHL)

Proof that the NBA is unchanged: the old and new NBA scrapers were run on the same recorded ESPN responses (361 URLs, `utc_now` frozen), `--refetch-all` and a normal run: day, index and season files **and logs byte-identical**. Every diff against the committed files was ESPN's (stat corrections such as Kris Dunn REB 5 -> 4 on 10-23, the 12-10 day completing, fresh standings).

Backfill run locally on 2026-12-11: **509 finals on 71 days (2026-09-29 .. 12-10; 405 regulation, 65 OT, 39 SO), 0 guards, 7.6 MB** (days 17-253 KB, mean 109 KB; index 4.5 KB; season 25 KB).

## ReView (EPL)

- **Backfill (2026-12-11):** 140 matches, 14 gameweeks x 10, 0 unjoined, 0 postponed; 154-173 KB per gameweek file (~16 KB a match, a full season ~6 MB), fixtures 43 KB, index 1.8 KB, season 7.2 KB, 2.3 MB in all. ESPN `records` are W-D-L as of the match (280 of 280 equal our tally). ESPN has no xG in team stats (12 kept: possession, shots, on target, blocked, corners, fouls, offsides, yellows, reds, saves, passes, accurate passes).

## ReView (MLS)

- **Backfill (2026-12-11):** 535 finals on 78 days (2026-02-21 .. 12-06): 510 regular, 2 wild card, 19 round one, 4 conference semis; 0 guards; 177 matches have highlights. 80 files, 8.9 MB (day files 15-258 KB, mean 116 KB; index 5 KB; season 19 KB). Pending at backfill: the two conference finals (12-12 East NE-CLT, 12-13 West VAN-STL); MLS Cup (teams TBD) is dropped until the sides are known.

- **Rollover (simulated on a temp copy, `check` in the 2026-12-11 report):** A off-season (clock 2027-01-15, live ESPN): exit 0, no files changed; B 2027 season listed, no finals: no files changed (`GUARD: no day with a final game`); C first 2027 final: `day_2027-02-21.json`, `season_2027.json` added, `index.json` switches to season 2027, the 2026 files untouched; D rerun: no changes. A new season's empty standings/leaders keep their guards. ESPN's 2027 "sprint season" slug maps to `regular`.

**Simulated on temp copies (2026-12-24):** clock 2027-02-15 with ASA 2027 empty = stats stay 2026; ASA 2027 with 200 rows = stays 2026; with 400 rows = flips to 2027 (meta `stats_season` 2027); no ASA season >= 300 = guard, no file written; ESPN unreachable, athlete list cut to 300, or 10% of athlete calls failing = guard, roster file byte-identical; `main()` against a dead host exits 0. **Rebuilt master (2026-12-24):** 1,075 -> 931 players (the 2027 roster lists 962 athletes, 31 of them excluded as All-Stars / Arsenal stray; departed players drop out), EA-rated 777 -> 724 (77.8%), ASA-linked 823 -> 739 (79.4%), 30 clubs.

(3,473 values changed, only `player_id` lines). Of the 25 ESPN ids ReView could not link, 3 are linked now (Berhalter, Arfsten, Gozo, via the fallback chain); 136 of 1,012 ESPN ids are unlinked in all (departed players).

## ReView (MLB)

- **Backfill (2026-12-12):** 2,469 finals on 208 day files (2026-03-25 .. 10-28): 2,429 regular, 9 wild card, 16 division series, 10 championship series, 5 World Series. 29 postponed (all with a makeup date in ESPN's note) + 1 canceled; 25 doubleheaders; 211 extra-inning games; 1 shortened (2026-08-02 PHI@BAL, F/6). ~22 MB (day files mean 104 KB, max 151 KB; index 13 KB; season 38 KB). About 65 minutes and 2,900 requests, 0 failed.
