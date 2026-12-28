"""Issue #886: a visible incoming deck's cancelled read stays an error.

The JSON fixture is synthetic: only the public sequence walls and event kinds
come from issue #886; its sample rows, progress objects and URL are fabricated
for deterministic offline classifier tests. It launches no browser and makes
no WebKit claim.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_PATH = ROOT / 'fixtures' / 'webkit' / 'issue-886-visible-incoming-cancel.json'
VERIFIER = Path(__file__).with_name('verify_webkit_sustained.js')
URL = 'blob:http://127.0.0.1/issue-886-synthetic-incoming'


def load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding='utf-8'))


def classify_resource_errors(result: dict) -> dict:
    program = (
        "const {classifyResourceErrors} = require(process.argv[1]);"
        f"const result = {json.dumps(result, separators=(',', ':'))};"
        "process.stdout.write(JSON.stringify(classifyResourceErrors(result)));"
    )
    completed = retry.run(
        ['node', '-e', program, str(VERIFIER)],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return json.loads(completed.stdout)


class Issue886VisibleIncomingDeckTests(unittest.TestCase):
    def test_fixture_reproduces_the_public_sequence(self):
        fixture = load_fixture()
        self.assertTrue(fixture['synthetic'])
        self.assertEqual(fixture['issue'], 886)
        scenario = fixture['scenarios']['visibleIncomingCancellation']
        events = scenario['events']
        play = next(event for event in events if event['type'] == 'handoff-visible-play')
        retirement = next(event for event in events if event['type'] == 'resource-retired')
        deferred = next(event for event in events if event['type'] == 'handoff-deferred')
        failure = scenario['requestFailures'][0]

        self.assertEqual((play['id'], play['url'], play['wall']), ('loop-2', URL, 10439))
        self.assertEqual((failure['url'], failure['wall']), (URL, 10949))
        self.assertEqual(failure['failure'], {'errorText': 'cancelled'})
        self.assertEqual((retirement['id'], retirement['role'], retirement['url'], retirement['wall']),
                         ('loop-2', 'deck', URL, 11040))
        self.assertEqual((retirement['readyState'], retirement['paused']), (0, True))
        self.assertEqual((deferred['id'], deferred['reason'], deferred['phase'], deferred['visible'],
                          deferred['noProgressMs'], deferred['wall']),
                         ('loop-2', 'Incoming frames did not keep advancing', 'fade', True, 800, 11043))

        before_retirement = [row for row in scenario['samples'] if row['wall'] < retirement['wall']]
        self.assertTrue(before_retirement)
        for row in before_retirement:
            deck = next(deck for deck in row['decks'] if deck['id'] == 'loop-2' and deck['src'] == URL)
            self.assertFalse(deck['active'])
            self.assertGreater(deck['weight'], 0)
            self.assertTrue(deck['progress']['foreground'])
            self.assertIsNotNone(deck['progress']['foregroundSince'])

    def test_visible_incoming_deck_cancellation_remains_an_error(self):
        scenario = load_fixture()['scenarios']['visibleIncomingCancellation']
        errors = classify_resource_errors(scenario)

        self.assertEqual(errors['unexpected'], [
            {'kind': 'requestFailures', 'index': 0, 'url': URL, 'wall': 10949},
        ])
        for bucket, records in errors.items():
            if bucket != 'unexpected':
                self.assertEqual(records, [], bucket)

    def test_hidden_standby_control_with_the_same_timings_is_expected(self):
        scenario = load_fixture()['scenarios']['hiddenStandbyControl']
        retirement = next(event for event in scenario['events'] if event['type'] == 'resource-retired')
        before_retirement = [row for row in scenario['samples'] if row['wall'] < retirement['wall']]
        self.assertEqual(len(before_retirement), 2)
        for row in before_retirement:
            deck = next(deck for deck in row['decks'] if deck['id'] == 'loop-2' and deck['src'] == URL)
            self.assertFalse(deck['active'])
            self.assertEqual(deck['weight'], 0)
            self.assertFalse(deck['progress']['foreground'])
            self.assertIsNone(deck['progress']['foregroundSince'])

        errors = classify_resource_errors(scenario)

        self.assertEqual(errors['unexpected'], [])
        self.assertEqual(errors['expectedRetirements'], [{
            'kind': 'requestFailures', 'index': 0, 'url': URL, 'wall': 10949,
            'role': 'deck', 'id': 'loop-2', 'retiredAt': 11040, 'lagMs': -91,
        }])
        for bucket, records in errors.items():
            if bucket != 'expectedRetirements':
                self.assertEqual(records, [], bucket)


if __name__ == '__main__':
    unittest.main()
