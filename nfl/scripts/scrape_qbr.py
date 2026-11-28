"""Fetches ESPN's Total QBR leaderboard (qualified QBs, regular season) from
the JSON endpoint behind https://www.espn.com/nfl/qbr.

It used to read the window['__espnfitt__'] blob out of that page's HTML. ESPN's
bot check now sometimes answers with a challenge page instead (status 202, no
data), which is what failed every cloud run from 2026-11-17. The endpoint
returns the same numbers (all 30 matched the page's on 2026-11-28).

No season is passed, so ESPN picks it; the season it actually served is read
from the response and written on every record. A season with no data answers
404 (seen for 2027), which keeps the old file like any other failure.

Writes:
  nfl/data/qbr.json       [{espn_id, name, team, qbr, season}]
  nfl/data/qbr_meta.json  qbr_last_changed (carried forward while the records
                          are identical, today when anything changed)
A failed or short pull leaves both files untouched and exits 0.
"""
import json
import os
from datetime import date

import requests

from build_master import normalize_team

URL = "https://site.web.api.espn.com/apis/fitt/v3/sports/football/nfl/qbr"
PARAMS = {
    "region": "us", "lang": "en", "qbrType": "seasons", "seasontype": 2,
    "isqualified": "true", "sort": "schedAdjQBR:desc", "limit": 100,
}
OUT_PATH = os.path.join('nfl', 'data', 'qbr.json')
META_PATH = os.path.join('nfl', 'data', 'qbr_meta.json')
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}
# About 30 QBs qualify league-wide; far fewer means a partial or early-week pull.
MIN_QBS = 20


def fetch_qbr_json():
    response = requests.get(URL, params=PARAMS, headers=HEADERS, timeout=20)
    # not raise_for_status(): the bot check answers 202, which that accepts
    if response.status_code != 200:
        raise ValueError(f"ESPN returned HTTP {response.status_code}")
    return response.json()


def parse_qbr_records(data):
    season = int(data['requestedSeason']['year'])
    # Stat names live once in the top-level categories; each athlete row carries
    # only the values, in the same order. schedAdjQBR is the headline "Total
    # QBR"; the separate "qbr" stat is the raw one -- don't confuse the two.
    general = next(c for c in data['categories'] if c['name'] == 'general')
    qbr_index = general['names'].index('schedAdjQBR')

    records = []
    for row in data['athletes']:
        athlete = row.get('athlete', {})
        espn_id = athlete.get('id')
        name = athlete.get('displayName')
        team = normalize_team(athlete.get('teamShortName', ''))

        try:
            values = next(c for c in row['categories'] if c['name'] == 'general')['totals']
            qbr_value = float(values[qbr_index])
        except (StopIteration, KeyError, IndexError, TypeError, ValueError):
            continue

        if not espn_id or not name:
            continue

        records.append({
            'espn_id': str(espn_id),
            'name': name,
            'team': team,
            'qbr': qbr_value,
            'season': season,  # build_db.py records it in advanced_meta.json
        })

    return records


def load_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        json.dump(value, f, indent=2)


def main():
    try:
        records = parse_qbr_records(fetch_qbr_json())
        if len(records) < MIN_QBS:
            raise ValueError(f"only {len(records)} QBs (need {MIN_QBS})")
    except Exception as e:
        print(f"GUARD: QBR fetch failed ({e}); keeping existing {OUT_PATH}")
        return

    unchanged = load_json(OUT_PATH) == records
    old_meta = load_json(META_PATH) or {}
    last_changed = old_meta.get('qbr_last_changed') if unchanged else None
    last_changed = last_changed or date.today().isoformat()

    write_json(OUT_PATH, records)
    write_json(META_PATH, {
        'qbr_last_changed': last_changed,
        'season': records[0]['season'],
        'qb_count': len(records),
        'source': URL,
    })
    print(f"Wrote {OUT_PATH}: {len(records)} QBs, season {records[0]['season']} "
          f"({'content identical' if unchanged else 'content changed'}; qbr_last_changed {last_changed})")


if __name__ == '__main__':
    main()
