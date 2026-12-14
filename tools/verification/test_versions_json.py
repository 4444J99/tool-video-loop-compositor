"""#603: the site build writes a schema-versioned versions.json read from the catalog."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, stage_studio
from tools.publishing import versions_json as vj


class VersionsJsonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.site = Path(self.temp.name) / 'site'
        stage_studio(self.site)
        vj.write_versions_file(self.site)
        self.raw = (self.site / 'versions.json').read_bytes()
        self.doc = json.loads(self.raw)

    def test_counts_equal_the_iterations_page(self):
        html = (self.site / 'iterations.html').read_text(encoding='utf-8')
        cards = re.findall(r'<li class="iteration" id="v-([^"]+)"', html)
        self.assertEqual(self.doc['schema_version'], 1)
        self.assertEqual(self.doc['count'], len(self.doc['versions']))
        self.assertEqual(sorted(v['slug'] for v in self.doc['versions']), sorted(cards))
        self.assertEqual(len(cards), len(ENGINEERED_ITERATIONS))
        kinds = lambda rows: sorted(r['kind'] for r in rows)
        self.assertEqual(kinds(self.doc['versions']), kinds(ENGINEERED_ITERATIONS))

    def test_every_url_is_absolute_on_the_public_origin(self):
        for entry in self.doc['versions']:
            self.assertTrue(entry['permalink'].startswith(PUBLIC_SITE_URL), entry['slug'])
            if entry['replay_url']:
                self.assertTrue(entry['replay_url'].startswith('https://'), entry['slug'])
            if entry['still']:
                self.assertTrue(entry['still']['url'].startswith(PUBLIC_SITE_URL), entry['slug'])
                self.assertTrue(entry['still']['alt'].strip())

    def test_every_locally_built_replay_has_a_still_and_a_change_note(self):
        playable = [v for v in self.doc['versions'] if v['replay_url']]
        self.assertTrue(playable)
        for entry in playable:
            if entry['replay_url'].startswith(PUBLIC_SITE_URL) and entry['kind'] != 'deployment':
                self.assertIsNotNone(entry['still'], entry['slug'])
        self.assertEqual(sum(1 for v in playable if v['changed_from_previous'] is None), 1)

    def test_no_private_path_enters_the_file(self):
        text = self.raw.decode('utf-8')
        for fragment in ('/home/', '/Users/', 'C:\\', 'file://', '/tmp/'):
            self.assertNotIn(fragment, text)

    def test_same_catalog_gives_same_bytes(self):
        self.assertEqual(vj.versions_document(), self.raw)

    def test_an_existing_file_is_not_replaced(self):
        with self.assertRaises(vj.VersionsJsonError):
            vj.write_versions_file(self.site)

    def test_a_repeated_slug_is_refused(self):
        with self.assertRaises(vj.VersionsJsonError):
            vj.versions_document(list(ENGINEERED_ITERATIONS[:1]) * 2)


if __name__ == '__main__':
    unittest.main()
