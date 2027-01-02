# Data freshness monitoring

[Project context](../PROJECT.md)

The existing refresh schedules and publish steps still own sports data. Observed source commands run as usual, including their retry, fallback and exit behavior. In Actions, the wrapper records before/after fingerprints and counts from the JSON or from the named DuckDB tables. It recognizes the existing guarded exits, known fallback messages and nonzero command exits. When a monitored JSON output becomes unreadable, empty or structurally invalid, the wrapper restores its previous valid file or discards the invalid new file. Other usable outputs can still publish. Observations contain fixed failure descriptions and HTTP status codes. They exclude raw exceptions, request URLs and credentials.

## Coverage

| Sport | Tuesday sources and generated datasets | ReView |
|---|---|---|
| NFL | OurLads depth charts, OverTheCap contracts and draft order/rookie scale, nflverse stats/contracts/schedule, EA Madden and College Football, ESPN QBR, Mock Draft Hero and Pro Football Network, player master and playoff odds inputs | ESPN recaps and nflverse schedule/odds on Monday and Tuesday |
| NBA | ESPN rosters and stats, Basketball-Reference advanced stats and contracts, published depth chart spreadsheet, nba2kapi bulk or public fallback, player master | ESPN games and season data |
| MLB | MLB Stats API rosters and stats, The Show Live cards, player master | ESPN games and season data |
| NHL | NHL API rosters and stats, nhlratings.net via the existing ScraperAPI route, player master | ESPN games and season data |
| EPL | FPL players, EA FC, player master | ESPN matches and FPL fixtures |
| MLS | ESPN rosters, American Soccer Analysis stats, EA FC, player master, ReView player relink | ESPN matches and season data |

Known ways a run can appear green include the NBA/MLB/EA guarded ratings pulls, NFL draft and season guards, cached OTC or NHL ratings teams, held ReView games/standings/leaders, prior-season stats, and soft failures in the soccer pipelines. A successful NBA 2K public fallback counts as a retrieval. Normal MLS club enrichment from prior records and a valid scoreboard with no finals do not indicate a failed pull. Individual failures caught without an identifiable signal can still appear successful. The independent scheduler check also catches job failures before instrumentation or during the publication push. It treats a deliberate workflow dispatch as separate from the schedule.

## Report and thresholds

The [Data freshness health check](https://github.com/jwalluww/fieldview/actions/workflows/data-freshness.yml) runs daily at 16:37 UTC. Each run writes an Actions job summary and a `fieldview-freshness-report` artifact containing `freshness-report.json`. Pipeline jobs upload one small observation artifact per job attempt. Unique job/run-attempt names and a serialized health workflow keep simultaneous writes separate, including the two NFL ReView writers. Reports last 90 days and observations last 21 days.

The report distinguishes the last attempted command, successful retrieval, observed content change, latest available source date, expected cadence, current count, failure detail and offseason. A missing source date is unknown. ReView's date is the latest published game date and The Show's is the source's roster update date. A source or dataset with no comparison history has an unknown change date, except when ReView already records its index date. For published masters and ReView, the report compares the data on the default branch. A change timestamp discovered during a check is the observation time. ReView counts unique games in its indexed season. DuckDB stats counts can include both skater/goalie or hitter/pitcher rows.

- **HEALTHY** means the latest attempt succeeded and either changed content or established its first usable baseline. **UNCHANGED** means the retrieval succeeded and the observed content matched.
- **FAILED** means there is a retrieval, validation, publication or known partial-source failure. **STALE** means an attempt or active game date fell outside its threshold. Either can appear during an offseason when a scheduled job fails or stops running.
- **OFFSEASON** applies to seasonal feeds during conservative calendar gaps. **UNKNOWN** means no instrumented result is available yet. The calendar gaps are NFL March through July, NBA June 25 through September, MLB November 7 through March 24, NHL July through August, EPL June through July and MLS December 20 through February 13. Boundaries are operational defaults. Actual season dates can shift.
- Weekly sources get a 7-day polling window plus 30 hours for GitHub queue delays. Daily ReView and FPL fixtures get 24 hours plus 18 hours. The schedule check uses the existing cron slots, including NFL Monday ReView, and checks the latest slot past its grace period. In season the published game date may trail by up to 7 days for NBA/MLB/NHL, 14 for NFL, and 24 for EPL/MLS to allow international and league breaks. Irregular releases such as EA FC, 2K and offseason The Show cards can remain unchanged after a valid retrieval.
- A published player master falling more than 20% below its observed baseline triggers an alert. ReView flags any drop in unique games in the same indexed season and resets its baseline at rollover. The check can flag legitimate roster cuts for review. The report checks the latest due slot, so a very late slot arriving after the next one starts can be attributed to that next slot.

## Alerts

Green source jobs that keep old data cannot produce failure-only workflow notifications. Scheduled notifications also go to the workflow's GitHub scheduler actor, which can change if someone edits the cron or re-enables the workflow. The new check intentionally fails once when it finds a new active incident, after uploading the report. Incidents stay deduplicated while open and re-arm on recovery. Manual dispatches generate a report without consuming a scheduled alert. If the health job itself cannot access GitHub, the job fails visibly. A GitHub-wide schedule outage can delay the independent check as well.

The owner should enable failed-workflow notifications under [GitHub notification settings](https://github.com/settings/notifications) and confirm the actor on the first scheduled health run. If someone else is listed, the owner can disable and re-enable the health workflow from Actions to take over scheduled notifications. No new secrets or paid service are needed. [GitHub scheduled notification rules](https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs).

Run the monitoring regression tests locally with `fieldview_env/Scripts/python.exe shared/tests/check_freshness.py`. To check the actual GitHub schedule and production counts without running scrapers, dispatch the health workflow from Actions.
