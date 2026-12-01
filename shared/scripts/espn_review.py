"""
Shared by the ReView scrapers (nfl/scripts/scrape_review.py, nba/scripts/scrape_review.py):
ESPN fetching (full browser header set, ~1 s between requests), JSON read / write-if-changed
helpers, highlight extraction and the stored-clips merge rule.

Highlights are ESPN links + thumbnail URLs only (never downloaded/rehosted).
"""
import json, os, time
from datetime import datetime, timezone

import requests

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'en-US,en;q=0.9',
    'Referer': 'https://www.espn.com/',
}
GAP = 1.0  # seconds between requests

_last = [0.0]


def get_json(url, timeout=30, retries=0):
    """GET a JSON document; raises on a network error, a non-2xx status or a non-JSON body.
    retries > 0 tries again (after a longer pause each time) before raising."""
    for attempt in range(retries + 1):
        wait = GAP - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            _last[0] = time.time()
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == retries:
                raise
            time.sleep(3 * (attempt + 1))


# ---------------------------------------------------------------- files

def load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def dumps_rows(value, depth=0):
    """Indented JSON that keeps each record on one line: a list of scalars, or an object holding only
    scalars and lists of scalars (a box score row, a standings row), is not broken up."""
    def scalar(v):
        return not isinstance(v, (dict, list))

    def scalars(v):
        return scalar(v) or (isinstance(v, list) and all(scalar(x) for x in v))

    flat = scalars(value) or (isinstance(value, dict) and all(scalars(v) for v in value.values()))
    if flat or not value:
        return json.dumps(value, ensure_ascii=False)
    pad, end = ' ' * (depth + 1), ' ' * depth
    if isinstance(value, dict):
        body = [f'{pad}{json.dumps(k, ensure_ascii=False)}: {dumps_rows(v, depth + 1)}' for k, v in value.items()]
        return '{\n' + ',\n'.join(body) + f'\n{end}}}'
    return '[\n' + ',\n'.join(pad + dumps_rows(v, depth + 1) for v in value) + f'\n{end}]'


def write_json(path, obj, one_line_rows=False):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        if one_line_rows:
            f.write(dumps_rows(obj))
        else:
            json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)


def utc_now(fmt='%Y-%m-%dT%H:%M:%SZ'):
    return datetime.now(timezone.utc).strftime(fmt)


def without_stamp(d):
    return {k: v for k, v in d.items() if k != 'fetched_at'}


def write_if_changed(path, obj, old, one_line_rows=False):
    """Write obj with a fresh fetched_at, unless it equals the stored file apart from that stamp.
    True when written (obj then carries the new stamp)."""
    if old and without_stamp(old) == obj:
        return False
    obj['fetched_at'] = utc_now()
    write_json(path, obj, one_line_rows)
    return True


# ---------------------------------------------------------------- highlights

def highlights(summary, comp):
    """The clips of a game: the summary's videos plus the scoreboard competition's highlights, one per web URL."""
    out, seen = [], set()
    for v in list(summary.get('videos') or []) + list(comp.get('highlights') or []):
        web = ((v.get('links') or {}).get('web') or {}).get('href')
        title = v.get('headline') or v.get('title')
        if not web or not title or web in seen:
            continue
        seen.add(web)
        out.append({'title': title, 'thumbnail': v.get('thumbnail'), 'url': web, 'duration': v.get('duration')})
    return out


def merge_highlights(stored, fresh):
    """ESPN expires and reorders clips: keep stored ones, in stored order (refreshed when still listed),
    and put new ones last."""
    new = {h['url']: h for h in fresh}
    kept = [new.pop(h['url'], h) for h in stored]
    return kept + list(new.values())
