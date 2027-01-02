"""Offline NFL ReView scraper checks using ESPN-shaped fixtures and isolated output."""
import copy
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import scrape_review as review


class ScraperTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(StringIO()))
        self.out = Path(temp)
        self.enterContext(patch.object(review, 'OUT_DIR', temp))
        self.mapper = self.enterContext(patch.object(review, 'Mapper')).return_value
        self.mapper.match.return_value = ('player', 'gsis')
        self.mapper.position.return_value = 'QB'
        self.boards, self.summaries = {}, {}
        self.calls = []
        self.active = 2025
        self.enterContext(patch.object(review, 'get_json', side_effect=self.fetch))
        for week in range(1, 19):
            self.board(2025, 2, week, 1, 1)
        self.refresh()

    def fetch(self, endpoint):
        self.calls.append(endpoint)
        path = urlsplit(endpoint)
        params = {key: value[0] for key, value in parse_qs(path.query).items()}
        if endpoint == 'scoreboard':
            return {'season': {'year': self.active, 'type': 1}}
        if path.path == 'summary':
            data = self.summaries[params['event']]
        elif path.path == 'scoreboard':
            data = self.boards.get(tuple(int(params[k]) for k in ('dates', 'seasontype', 'week')), {'events': []})
        else:
            raise OSError('simulated standings/leaders outage')
        if isinstance(data, Exception):
            raise data
        return copy.deepcopy(data)

    def board(self, year, phase, week, count, finals):
        season = {'year': year, 'type': phase}
        board = {'season': season, 'week': {'number': week}, 'events': []}
        teams = [{'abbreviation': 'SEA'}, {'abbreviation': 'NE'}]
        for i in range(count):
            game_id = f'{year}-{phase}-{week}-{i}'
            status = {'completed': i < finals, 'state': 'post' if i < finals else 'pre', 'detail': 'Final'}
            date = f'{year + (phase == 3)}-01-{i + 10}T18:00Z'
            competitors = [{'homeAway': side, 'team': team, 'score': score, 'linescores': [{'value': score}]}
                           for side, team, score in zip(('home', 'away'), teams, (7, 0))]
            comp = {'competitors': competitors, 'status': {'type': status}}
            board['events'].append({'id': game_id, 'season': season, 'week': board['week'],
                                    'date': date, 'competitions': [comp]})
            athlete = {'id': '1', 'displayName': 'Test Player'}
            category = {'name': 'passing', 'labels': ['YDS'], 'athletes': [{'athlete': athlete, 'stats': ['240']}]}
            self.summaries[game_id] = {
                'header': {'id': game_id, 'season': season, 'week': week},
                'boxscore': {'teams': [{'team': t, 'statistics': []} for t in teams],
                             'players': [{'team': teams[0], 'statistics': [category]}]},
                'scoringPlays': [{'team': teams[0], 'text': 'Test Player 7 Yd Run', 'awayScore': 0, 'homeScore': 6}],
                'videos': [{'headline': 'Replay', 'links': {'web': {'href': 'https://www.espn.com/video/1'}}}],
            }
        self.boards[year, phase, week] = board
        return board

    def refresh(self, year=2025, **options):
        review.update_weeks(year, self.mapper, **options)

    def read(self, name):
        return json.loads((self.out / f'{name}.json').read_text(encoding='utf-8'))

    def postseason(self):
        # ESPN's completed 2025 postseason, with the Pro Bowl in ESPN week 4.
        for week, count in ((1, 6), (2, 4), (3, 2), (4, 1), (5, 1)):
            self.board(2025, 3, week, count, count)

    def test_completed_postseason(self):
        before = {p: p.read_bytes() for p in self.out.glob('week_*.json')}
        self.postseason()
        self.calls.clear()
        self.refresh()
        idx = self.read('index')
        self.assertEqual(idx['weeks'], list(range(1, 23)))
        self.assertEqual((idx['latest_week'], idx['current_week'], idx['partial_weeks']), (22, 22, {}))
        self.assertNotIn('scoreboard?dates=2025&seasontype=3&week=4', self.calls)
        for week, espn_week, count in ((19, 1, 6), (20, 2, 4), (21, 3, 2), (22, 5, 1)):
            data = self.read(f'week_2025_{week}')
            self.assertEqual(len(data['games']), count)
            for game in data['games']:
                self.assertTrue(game['id'].startswith(f'2025-3-{espn_week}-'))
                self.assertNotIn('record', game['home'])
                self.assertEqual(game['box'][0]['athletes'][0]['player_id'], 'player')
                self.assertTrue(game['scoring_plays'] and game['highlights'])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual(self.read('week_2025_18')['games'][0]['home']['record'], '18-0')

    def test_partial_and_missing_rounds(self):
        self.board(2025, 3, 1, 6, 2)
        self.refresh()
        data = self.read('week_2025_19')
        self.assertEqual((len(data['games']), len(data['pending']), data['games_remaining']), (2, 4, 4))
        self.assertEqual(data['pending'][0]['home'], {'team': 'SEA'})
        self.assertEqual(self.read('index')['partial_weeks'], {'19': 4})
        self.assertEqual(self.read('index')['latest_week'], 18)
        self.assertEqual(self.read('index')['current_week'], 19)
        self.assertFalse((self.out / 'week_2025_20.json').exists())
        self.board(2025, 3, 1, 6, 6)
        self.board(2025, 3, 2, 4, 0)
        self.refresh()
        self.assertNotIn('partial', self.read('week_2025_19'))
        self.assertEqual(self.read('index')['latest_week'], 19)
        self.assertFalse((self.out / 'week_2025_20.json').exists())

    def test_failures_keep_finals_and_publish_successful_rounds(self):
        self.postseason()
        valid = copy.deepcopy(self.boards[2025, 3, 2])
        self.boards[2025, 3, 2] = OSError('scoreboard unavailable')
        self.refresh()
        self.assertEqual(self.read('index')['current_week'], 19)
        wild_card = (self.out / 'week_2025_19.json').read_bytes()
        self.boards[2025, 3, 2] = valid
        game = '2025-3-1-1'
        self.summaries[game] = OSError('summary unavailable')
        self.refresh()
        self.assertEqual(self.read('index')['current_week'], 22)
        self.assertEqual((self.out / 'week_2025_19.json').read_bytes(), wild_card)
        # The same count with a substituted ID, a truncated board, and a wrong-year board.
        board = self.boards[2025, 3, 1]
        board['events'][0]['id'] = 'replacement'
        self.refresh(refetch_all=True)
        self.assertEqual((self.out / 'week_2025_19.json').read_bytes(), wild_card)
        board['events'].pop(0)
        self.refresh(refetch_all=True)
        self.assertEqual((self.out / 'week_2025_19.json').read_bytes(), wild_card)
        board['season']['year'] = 2026
        self.refresh(refetch_all=True)
        self.assertEqual((self.out / 'week_2025_19.json').read_bytes(), wild_card)

    def test_incomplete_summary_keeps_stored_stats(self):
        self.postseason()
        self.refresh()
        final = (self.out / 'week_2025_22.json').read_bytes()
        summary = self.summaries['2025-3-5-0']
        summary['boxscore']['teams'].pop()
        self.refresh()
        self.assertEqual((self.out / 'week_2025_22.json').read_bytes(), final)

    def test_stat_correction_and_highlight_merge(self):
        self.postseason()
        self.refresh()
        summary = self.summaries['2025-3-5-0']
        summary['videos'].clear()
        stats = summary['boxscore']['players'][0]['statistics'][0]['athletes'][0]['stats']
        stats[0] = '242'
        self.refresh()
        game = self.read('week_2025_22')['games'][0]
        self.assertEqual(game['box'][0]['athletes'][0]['stats'], ['242'])
        self.assertEqual(len(game['highlights']), 1)
        summary['boxscore']['players'].clear()
        self.refresh()
        self.assertEqual(self.read('week_2025_22')['games'][0], game)

    def test_rollover_keeps_completed_season_until_new_regular_finals(self):
        self.postseason()
        with patch.object(sys, 'argv', ['scrape_review.py']):
            review.main()
            old_idx = self.read('index')
            self.assertEqual(old_idx['current_week'], 22)
            self.assertTrue(all('seasontype=2' in call for call in self.calls if call.startswith('https://')))
            self.active = 2026
            self.board(2026, 2, 1, 1, 0)
            review.main()
            self.assertEqual(self.read('index'), old_idx)
            self.board(2026, 2, 1, 1, 1)
            review.main()
            self.assertEqual(self.read('index')['weeks'], [1])
            self.assertEqual(self.read('index')['season'], 2026)
            self.assertEqual(self.read('week_2026_1')['games'][0]['home']['record'], '1-0')
            self.assertEqual(self.read('week_2025_22')['season'], 2025)
            self.active = 2025
            review.main()
            self.assertEqual(self.read('index')['season'], 2026)


if __name__ == '__main__':
    unittest.main()
