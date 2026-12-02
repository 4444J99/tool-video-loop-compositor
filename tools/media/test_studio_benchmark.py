"""The browser Studio benchmark (issue 243): a deterministic synthetic library, a sound report, and the budget.

``StudioBudgetTests`` is the gate: it stages the real Studio over a 5,000-clip public library and a 500-clip
folder, drives it in a silent headless Chromium, and fails when the time to the first frame, the median clip
change or the median shuffle (in calibration units) or the heap after ten minutes of evolving is over
``fixtures/studio-benchmark/budget.json``. A library over budget is measured once more before the test fails.

Requires FFmpeg, Python Playwright and a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH). Missing tools
fail; nothing skips.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import struct
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.media import studio_benchmark as sb
from tools.paths import WORK_DIR

TEST_ROOT = WORK_DIR / 'studio-benchmark-test'


class FixtureTests(unittest.TestCase):
    """The synthetic libraries, without a browser."""

    @classmethod
    def setUpClass(cls):
        cls.bases = sb.build_base_clips()

    def test_the_base_clips_mix_portrait_and_landscape(self):
        self.assertEqual(len(self.bases), sb.FIXTURE_CLIPS)
        shapes = {(base['width'], base['height']) for base in self.bases}
        self.assertEqual(shapes, {(144, 192), (192, 144)})
        self.assertTrue(all(2 <= base['duration_seconds'] <= 3.1 for base in self.bases))

    def test_every_entry_has_its_own_bytes_and_a_valid_trailing_box(self):
        base = self.bases[0]['data']
        a, b = sb.entry_bytes(base, 'library', 0), sb.entry_bytes(base, 'library', 1)
        self.assertNotEqual(hashlib.sha256(a).digest(), hashlib.sha256(b).digest())
        self.assertTrue(a.startswith(base))
        size, kind = struct.unpack('>I4s', a[len(base):len(base) + 8])
        self.assertEqual((size, kind), (len(a) - len(base), b'free'))
        self.assertNotEqual(sb.entry_bytes(base, 'folder', 0), a)

    def test_the_library_manifest_is_valid_and_the_same_bytes_every_time(self):
        from tools.publishing.stage_library_site import validate_manifest
        manifest, served = sb.build_library(self.bases, 5000)
        again, _ = sb.build_library(self.bases, 5000)
        self.assertEqual(sb.manifest_text(manifest), sb.manifest_text(again))
        self.assertEqual(len(manifest['clips']), 5000)
        self.assertEqual(len(served), 5000)
        self.assertEqual(len(validate_manifest(json.loads(sb.manifest_text(manifest)))), 5000)
        for clip in manifest['clips'][:50]:
            number, index = served[clip['id']]
            data = sb.entry_bytes(self.bases[number]['data'], 'library', index)
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()[:12]), (clip['bytes'], clip['id']))
        # A smaller library is the first entries of a larger one.
        small, _ = sb.build_library(self.bases, 40)
        self.assertEqual(small['clips'], manifest['clips'][:40])

    def test_the_folder_is_the_same_bytes_every_time(self):
        folder = TEST_ROOT / 'folder-check'
        first = sb.build_folder(self.bases, 30, folder)
        stats = sorted((path.relative_to(folder).as_posix(), path.stat().st_size, int(path.stat().st_mtime))
                       for path in folder.rglob('*.mp4'))
        self.assertEqual(sb.build_folder(self.bases, 30, folder), first)
        self.assertEqual(len(stats), 30)
        self.assertEqual(stats[0], ('set-00/clip-0000.mp4', len(sb.entry_bytes(self.bases[0]['data'], 'folder', 0)),
                                    sb.FOLDER_MTIME))
        self.assertNotEqual(sb.build_folder(self.bases, 31, folder), first)

    def test_the_server_assembles_each_clip_and_refuses_unknown_ones(self):
        manifest, served = sb.build_library(self.bases, 20)
        site = TEST_ROOT / 'site-check'
        sb.stage_site(site / 'public', manifest)
        with sb.served(site, self.bases, served) as origin:
            clip = manifest['clips'][7]
            data = urllib.request.urlopen(f"{origin}/public/library/{clip['file']}").read()
            self.assertEqual(hashlib.sha256(data).hexdigest()[:12], clip['id'])
            listed = json.loads(urllib.request.urlopen(f'{origin}/public/library/manifest.json').read())
            self.assertEqual(listed, json.loads(sb.manifest_text(manifest)))
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f'{origin}/public/library/clips/000000000000.mp4')

    def test_the_library_mix_spreads_the_panels(self):
        self.assertEqual(sb.library_mix({'library_size': 5000, 'panels': 5, 'seed': 11}), 's11.1011.2011.3011.4011')


def report_with(first=800.0, change=240.0, shuffle=5000.0, heap=6.0, calibration=20.0, error=None):
    kind = {'clips': 5000, 'panels': 5, 'first_frame_ms': first, 'change_median_ms': change, 'change_max_ms': change,
            'shuffle_median_ms': shuffle, 'shuffle_max_ms': shuffle, 'heap_start_mib': 5.0,
            'heap_after_evolve_mib': heap, 'evolve': {'composition_seconds': 600.0, 'clips_changed': 9,
                                                      'wall_ms': 30000, 'error': error,
                                                      'failures': 0 if error is None else 1}, 'page_errors': []}
    kind['units'] = {key: round(kind[key] / calibration, 3) for key in sb.REPORTED_TIMES}
    kind['calibration_ms'] = calibration
    return {'schema': sb.SCHEMA, 'environment': {'browser': 'test', 'cpus': 4},
            'parameters': {'library_size': 5000, 'folder_size': 500, 'panels': 5, 'seed': 11, 'changes': 3,
                           'shuffles': 1, 'evolve_seconds': 600, 'parallel': True},
            'kinds': {'library': kind, 'folder': copy.deepcopy(kind)}}


class BudgetArithmeticTests(unittest.TestCase):
    def test_a_budget_from_a_report_passes_it_and_a_slower_run_fails(self):
        report = report_with()
        budget = sb.budget_from_report(report)
        self.assertEqual(budget['schema'], sb.BUDGET_SCHEMA)
        self.assertEqual(sb.over_budget(report, budget), [])
        self.assertEqual(budget['kinds']['library']['time_units']['first_frame_ms'], 80.0)
        slow = report_with(change=600.0)
        problems = sb.over_budget(slow, budget)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all('change_median_ms' in line for line in problems))
        self.assertIn('heap after evolving', ' '.join(sb.over_budget(report_with(heap=30.0), budget)))

    def test_floors_keep_tiny_numbers_from_becoming_tight_budgets(self):
        budget = sb.budget_from_report(report_with(change=1.0, heap=1.0))
        self.assertEqual(budget['kinds']['library']['time_units']['change_median_ms'], sb.TIME_FLOOR_UNITS)
        self.assertEqual(budget['kinds']['library']['heap_after_evolve_mib'], sb.HEAP_FLOOR_MIB)

    def test_a_failure_while_evolving_or_a_page_error_fails_the_budget(self):
        budget = sb.budget_from_report(report_with())
        self.assertIn('failed while evolving', ' '.join(sb.over_budget(report_with(error='boom'), budget)))
        report = report_with()
        report['kinds']['folder']['page_errors'] = ['TypeError: x']
        self.assertIn('page errors', ' '.join(sb.over_budget(report, budget)))
        del budget['kinds']['folder']
        self.assertIn('folder: no budget recorded', sb.over_budget(report_with(), budget))

    def test_the_budget_file_loads_and_covers_both_libraries(self):
        budget = sb.load_budget()
        self.assertEqual(sorted(budget['kinds']), sorted(sb.KINDS))
        self.assertGreaterEqual(budget['parameters']['library_size'], 5000)
        self.assertGreaterEqual(budget['parameters']['folder_size'], 500)
        self.assertGreaterEqual(budget['parameters']['evolve_seconds'], 600)
        with tempfile.TemporaryDirectory() as folder:
            wrong = Path(folder) / 'budget.json'
            wrong.write_text(json.dumps({'schema': 'other'}), encoding='utf-8')
            with self.assertRaises(ValueError):
                sb.load_budget(wrong)

    def test_the_command_refuses_a_library_over_the_studio_limit(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(sb.main(['--library-size', '5001']), 2)
        self.assertIn('--library-size', err.getvalue())


class StudioBudgetTests(unittest.TestCase):
    """The real Studio on 5,000 public clips and a 500-clip folder, held to the recorded budget."""

    @classmethod
    def setUpClass(cls):
        cls.budget = sb.load_budget()
        cls.report, cls.problems = sb.check_budget(cls.budget)

    def test_both_libraries_are_within_budget(self):
        self.assertEqual(self.problems, [], json.dumps(self.report['kinds'], indent=1, sort_keys=True))

    def test_the_run_did_what_it_measures(self):
        params = self.budget['parameters']
        library, folder = self.report['kinds']['library'], self.report['kinds']['folder']
        self.assertEqual(library['clips'], params['library_size'])
        self.assertEqual((folder['clips'], folder['refused']), (params['folder_size'], 0))
        for kind in (library, folder):
            self.assertEqual(kind['panels'], sb.DEFAULTS['panels'])
            self.assertEqual(kind['page_errors'], [])
            self.assertIsNone(kind['evolve']['error'])
            # A replacement that failed is handled by the runtime without a page error; it is counted here.
            self.assertEqual(kind['evolve']['failures'], 0)
            self.assertGreaterEqual(kind['evolve']['composition_seconds'], params['evolve_seconds'])
            # Ten minutes of composition time is evolved without waiting ten minutes, and the field changes.
            self.assertLess(kind['evolve']['wall_ms'], params['evolve_seconds'] * 1000 / 4)
            self.assertGreater(kind['evolve']['clips_changed'], 0)
            self.assertTrue(all(kind['units'][key] > 0 for key in sb.REPORTED_TIMES))

    def test_the_fixture_is_deterministic(self):
        bases = sb.build_base_clips()
        manifest, _ = sb.build_library(bases, self.budget['parameters']['library_size'])
        self.assertEqual(hashlib.sha256(sb.manifest_text(manifest).encode()).hexdigest(),
                         self.report['fixture']['library_manifest_sha256'])
        self.assertEqual(sb.build_folder(bases, self.budget['parameters']['folder_size'],
                                         TEST_ROOT / 'folder-repeat'), self.report['fixture']['folder_sha256'])


if __name__ == '__main__':
    unittest.main()
