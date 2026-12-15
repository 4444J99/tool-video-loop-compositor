"""Tests for the per-pane enlargement check on composition states.

Source sizes come from an injected probe, so no FFprobe or media files are
needed; the state JSON shape mirrors the v1.1 cells schema the season
builders write.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from tools.publishing import enlargement_check as ec


def state(cells=None, sources=None, loops=None):
    """A minimal v1.1 composition: two portrait strips over two clips."""
    return {
        'schema_version': '1.1',
        'engine_version': '1.1.0',
        'sources': sources if sources is not None else [
            {'id': 'clip-big', 'path': 'media/big.mp4', 'kind': 'video'},
            {'id': 'clip-small', 'path': 'media/small.mp4', 'kind': 'video'},
        ],
        'loops': loops if loops is not None else [
            {'id': 'loop-1', 'bank': ['clip-big']},
            {'id': 'loop-2', 'bank': ['clip-small', 'clip-big']},
        ],
        'layouts': {
            'portrait': {'name': 'strips-2-portrait', 'cells': cells if cells is not None else [
                {'loop': 'loop-1', 'rect': ['0', '0', '1', '1/2'], 'fit': 'cover', 'focal': ['1/2', '1/2']},
                {'loop': 'loop-2', 'rect': ['0', '1/2', '1', '1/2'], 'fit': 'cover', 'focal': ['1/2', '1/2']},
            ]},
            'landscape': {'name': 'strips-2-landscape', 'cells': [
                {'loop': 'loop-1', 'rect': ['0', '0', '1/2', '1'], 'fit': 'cover', 'focal': ['1/2', '1/2']},
                {'loop': 'loop-2', 'rect': ['1/2', '0', '1/2', '1'], 'fit': 'cover', 'focal': ['1/2', '1/2']},
            ]},
        },
    }


SIZES = {'big.mp4': (1920, 1080), 'small.mp4': (270, 480)}


def probe(path):
    return SIZES[path.name]


class NumberTests(unittest.TestCase):
    def test_fraction_strings_and_numbers(self):
        self.assertEqual(ec.number('1/3'), 1 / 3)
        self.assertEqual(ec.number('0.5'), 0.5)
        self.assertEqual(ec.number(2), 2.0)
        with self.assertRaises(ValueError):
            ec.number(True)
        with self.assertRaises(ValueError):
            ec.number('x')

    def test_size_arg(self):
        self.assertEqual(ec.size_arg('portrait=1080x1350'), ('portrait', (1080, 1350)))
        for bad in ('1080x1350', 'side=10x10', 'portrait=10', 'portrait=x10'):
            with self.assertRaises(Exception):
                ec.size_arg(bad)


class EnlargementTests(unittest.TestCase):
    def test_cover_takes_the_larger_scale(self):
        # Pane 400x300 over a 200x100 source: width wants 2x, height wants 3x -> cover is 3x.
        self.assertAlmostEqual(ec.enlargement((400, 300), (200, 100), 'cover'), 3.0)

    def test_contain_takes_the_smaller_scale(self):
        self.assertAlmostEqual(ec.enlargement((400, 300), (200, 100), 'contain'), 2.0)

    def test_unknown_fit_and_bad_sizes_raise(self):
        with self.assertRaises(ValueError):
            ec.enlargement((1, 1), (1, 1), 'stretch')
        with self.assertRaises(ValueError):
            ec.enlargement((0, 1), (1, 1), 'cover')


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.file = self.root / 'state.json'
        self.file.write_text(json.dumps(state()))

    def tearDown(self):
        self.temp.cleanup()

    def sizes(self):
        return {'portrait': (1080, 1350), 'landscape': (1080, 864)}

    def test_portrait_panes_and_bank_clips(self):
        lines, failed = ec.check(self.file, ['portrait'], self.sizes(), 4.0, probe=probe)
        self.assertFalse(failed)
        self.assertEqual(len(lines), 3)  # cell1 x1 clip + cell2 x2 bank clips
        # Cell 2 pane is 1080x674 (even-snapped edges); small source 270x480 -> cover max(4.0, 1.406) = 4.0x.
        small = [l for l in lines if 'clip-small' in l][0]
        self.assertIn('4.00x', small)
        self.assertIn('1080x674', small)

    def test_limit_failure(self):
        lines, failed = ec.check(self.file, ['portrait'], self.sizes(), 3.9, probe=probe)
        self.assertTrue(failed)
        self.assertTrue(any('FAIL' in line for line in lines))

    def test_both_orientations(self):
        lines, failed = ec.check(self.file, ['portrait', 'landscape'], self.sizes(), 4.0, probe=probe)
        self.assertEqual(len(lines), 6)
        landscape = [l for l in lines if l.startswith('landscape')]
        self.assertEqual(len(landscape), 3)

    def test_missing_size_is_unusable(self):
        with self.assertRaises(ValueError):
            ec.check(self.file, ['portrait', 'landscape'], {'portrait': (1080, 1350)}, 4.0, probe=probe)

    def test_bad_state_is_unusable(self):
        self.file.write_text('{"loops": []}')
        with self.assertRaises(ValueError):
            ec.check(self.file, ['portrait'], self.sizes(), 4.0, probe=probe)
        self.file.write_text('not json')
        with self.assertRaises(ValueError):
            ec.check(self.file, ['portrait'], self.sizes(), 4.0, probe=probe)

    def test_unknown_loop_or_source_is_unusable(self):
        doc = state(loops=[{'id': 'loop-1', 'bank': ['clip-missing']}])
        self.file.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            ec.check(self.file, ['portrait'], self.sizes(), 4.0, probe=probe)

    def test_media_root_resolves_relative_paths(self):
        seen = []
        def recording_probe(path):
            seen.append(path)
            return SIZES[path.name]
        ec.check(self.file, ['portrait'], self.sizes(), 4.0,
                 media_root=Path('/media'), probe=recording_probe)
        self.assertTrue(all(str(p).startswith('/media/') for p in seen))


class ReviewFixTests(unittest.TestCase):
    def run_check(self, st, limit=4.0):
        with tempfile.TemporaryDirectory() as temp:
            f = Path(temp) / 'state.json'
            f.write_text(json.dumps(st))
            return ec.check(f, ['portrait'], {'portrait': (1080, 1350)}, limit, probe=probe)

    def test_enabled_slice_uses_cropped_source(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-small']}])
        st['slice'] = {'enabled': True, 'width': '1/4', 'height': '1/4'}
        lines, failed = self.run_check(st)
        # 270x480 source, quarter slice = 67.5x120; the render truncates and then keeps
        # an even width, 66x120, so pane 1080x1350 -> max(1080/66, 1350/120) = 16.36
        self.assertTrue(failed)
        self.assertIn('16.36x', lines[0])

    def test_slice_defaults_to_half(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-small']}])
        st['slice'] = {'enabled': True}
        lines, _ = self.run_check(st)
        # 270 px halves to 135, which the render keeps as 134: 1080/134 = 8.06
        self.assertIn('8.06x', lines[0])

    def test_disabled_slice_is_ignored(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-small']}])
        st['slice'] = {'enabled': False, 'width': '1/4', 'height': '1/4'}
        lines, _ = self.run_check(st)
        self.assertIn('4.00x', lines[0])

    def test_move_event_enlargement_is_checked(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1/4', '1/4'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-small']}])
        st['events'] = [{'frame': 90, 'op': 'move', 'orientation': 'portrait',
                         'loop': 'loop-1', 'rect': ['0', '0', '1', '1']}]
        lines, failed = self.run_check(st, limit=3.0)
        self.assertEqual(len(lines), 2)
        self.assertNotIn('@frame', lines[0])
        self.assertIn('@frame 90', lines[1])
        self.assertTrue(failed)
        self.assertTrue(lines[1].endswith('FAIL'))

    def test_move_at_frame_zero_replaces_the_initial_rect(self):
        # 200x1000 in a 4/5-wide column would be 4.32x, but is moved to 1/5 at frame 0.
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '4/5', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-tall']}],
                   sources=[{'id': 'clip-tall', 'path': 'media/tall.mp4', 'kind': 'video'}])
        st['events'] = [{'frame': 0, 'op': 'move', 'orientation': 'portrait',
                         'loop': 'loop-1', 'rect': ['0', '0', '1/5', '1']}]
        SIZES['tall.mp4'] = (200, 1000)
        lines, failed = self.run_check(st, limit=4.0)
        self.assertEqual(len(lines), 1)
        self.assertFalse(failed)
        self.assertIn('1.35x', lines[0])

    def test_moves_in_one_frame_report_only_the_final_rect(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1/4', '1/4'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-small']}])
        st['events'] = [
            {'frame': 9, 'op': 'move', 'orientation': 'portrait', 'loop': 'loop-1', 'rect': ['0', '0', '1', '1']},
            {'frame': 9, 'op': 'move', 'orientation': 'portrait', 'loop': 'loop-1', 'rect': ['0', '0', '1/2', '1/2']},
        ]
        lines, _ = self.run_check(st)
        self.assertEqual(len(lines), 2)
        self.assertIn('@frame 9', lines[1])
        self.assertIn('pane 540x676', lines[1])

    def test_rect_fractions_snap_exactly_like_the_compositor(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '741666667/1000000000', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['tall']}],
                   sources=[{'id': 'tall', 'path': 'media/tall.mp4', 'kind': 'video'}])
        SIZES['tall.mp4'] = (200, 1000)
        lines, _ = self.run_check(st)
        self.assertIn('pane 802x1350', lines[0])
        self.assertIn('4.01x', lines[0])

    def test_swap_pins_only_the_source_the_other_loop_shows(self):
        from simvltanea.authoring import composition
        SIZES['wide.mp4'] = (1920, 1080)
        SIZES['narrow.mp4'] = (200, 1000)
        sources = [{'id': 'wide', 'path': 'media/wide.mp4', 'kind': 'video'},
                   {'id': 'narrow', 'path': 'media/narrow.mp4', 'kind': 'video'}]
        for seed in range(64):
            st = state(
                cells=[{'loop': 'loop-1', 'rect': ['0', '0', '4/5', '1'], 'fit': 'cover'},
                       {'loop': 'loop-2', 'rect': ['4/5', '0', '1/5', '1'], 'fit': 'cover'}],
                sources=sources,
                loops=[{'id': 'loop-1', 'bank': ['narrow'], 'period': '1', 'rate': '1', 'offset': '0', 'epoch': 0,
                        'held': False},
                       {'id': 'loop-2', 'bank': ['wide', 'narrow'], 'period': '1', 'rate': '1', 'offset': '0',
                        'epoch': 0, 'held': False}])
            st.update({'seed': seed, 'fps': 10})
            st['events'] = [{'frame': 12, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'}]
            loops, _ = composition._replay_start(st)
            if composition.choose_source(st, loops['loop-2'], 12) == 'wide':
                break
        else:
            self.fail('no seed made the narrow loop show the wide clip')
        lines, _ = self.run_check(st)
        after = [line for line in lines if line.startswith('portrait cell 1') and 'loop-1' in line]
        self.assertEqual([line.split()[4] for line in after], ['narrow', 'wide'])

    def test_swap_checks_sources_pinned_into_the_other_pane(self):
        SIZES['wide.mp4'] = (1920, 1080)
        SIZES['narrow.mp4'] = (200, 400)
        st = state(
            cells=[{'loop': 'loop-1', 'rect': ['0', '0', '9/10', '1'], 'fit': 'cover'},
                   {'loop': 'loop-2', 'rect': ['9/10', '0', '1/10', '1'], 'fit': 'cover'}],
            sources=[{'id': 'wide', 'path': 'media/wide.mp4', 'kind': 'video'},
                     {'id': 'narrow', 'path': 'media/narrow.mp4', 'kind': 'video'}],
            loops=[{'id': 'loop-1', 'bank': ['wide']}, {'id': 'loop-2', 'bank': ['narrow']}])
        lines, failed = self.run_check(st)
        self.assertEqual(len(lines), 2)
        self.assertFalse(failed)
        st['events'] = [{'frame': 12, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'}]
        lines, failed = self.run_check(st)
        self.assertEqual(len(lines), 4)
        self.assertTrue(failed)
        self.assertTrue(any('loop-1 narrow' in line and line.endswith('FAIL') for line in lines))

    def test_cue_checks_the_cued_source(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-big']}])
        st['events'] = [{'frame': 3, 'op': 'cue', 'loop': 'loop-1', 'source': 'clip-small'}]
        lines, failed = self.run_check(st, limit=3.0)
        self.assertEqual(len(lines), 2)
        self.assertTrue(failed)

    def test_lateral_jitter_overscan_enlarges_the_picture(self):
        SIZES['jit.mp4'] = (270, 480)
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover',
                           'focal': ['1/2', '1/2']}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-jit']}],
                   sources=[{'id': 'clip-jit', 'path': 'media/jit.mp4', 'kind': 'video'}])
        st['layouts']['portrait']['presentation'] = {
            'overlap_px': 0, 'corner_radius': '0', 'lateral_jitter': '1/20'}
        lines, failed = self.run_check(st, limit=4.0)
        self.assertIn('pane 1188x1350', lines[0])
        self.assertIn('4.40x', lines[0])
        self.assertTrue(failed)
        st['layouts']['portrait']['presentation']['lateral_jitter'] = '0'
        lines, failed = self.run_check(st, limit=4.0)
        self.assertIn('4.00x', lines[0])
        self.assertFalse(failed)

    def test_cue_travels_with_a_swap_to_the_receiving_pane(self):
        SIZES['wide.mp4'] = (1920, 1080)
        SIZES['tiny.mp4'] = (200, 1000)
        st = state(
            cells=[{'loop': 'loop-1', 'rect': ['0', '0', '4/5', '1'], 'fit': 'cover'},
                   {'loop': 'loop-2', 'rect': ['4/5', '0', '1/5', '1'], 'fit': 'cover'}],
            sources=[{'id': 'wide', 'path': 'media/wide.mp4', 'kind': 'video'},
                     {'id': 'tiny', 'path': 'media/tiny.mp4', 'kind': 'video'}],
            loops=[{'id': 'loop-1', 'bank': ['wide']}, {'id': 'loop-2', 'bank': ['wide']}])
        st['events'] = [{'frame': 5, 'op': 'cue', 'loop': 'loop-2', 'source': 'tiny'},
                        {'frame': 9, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'}]
        lines, failed = self.run_check(st)
        self.assertTrue(failed)
        self.assertTrue(any('loop-1 tiny' in line and line.endswith('FAIL') for line in lines))

    def test_swaps_only_reach_panes_in_event_order(self):
        SIZES['wide.mp4'] = (1920, 1080)
        SIZES['tiny.mp4'] = (200, 1000)
        st = state(
            cells=[{'loop': 'loop-1', 'rect': ['0', '0', '4/5', '1'], 'fit': 'cover'},
                   {'loop': 'loop-2', 'rect': ['4/5', '0', '1/10', '1'], 'fit': 'cover'},
                   {'loop': 'loop-3', 'rect': ['9/10', '0', '1/10', '1'], 'fit': 'cover'}],
            sources=[{'id': 'wide', 'path': 'media/wide.mp4', 'kind': 'video'},
                     {'id': 'tiny', 'path': 'media/tiny.mp4', 'kind': 'video'}],
            loops=[{'id': 'loop-1', 'bank': ['wide']}, {'id': 'loop-2', 'bank': ['wide']},
                   {'id': 'loop-3', 'bank': ['tiny']}])
        st['events'] = [{'frame': 10, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'},
                        {'frame': 20, 'op': 'swap', 'a': 'loop-2', 'b': 'loop-3'}]
        lines, failed = self.run_check(st)
        self.assertFalse(any('loop-1 tiny' in line for line in lines))
        self.assertFalse(failed)

    def test_pane_size_uses_even_snapped_edges(self):
        SIZES['tiny.mp4'] = (200, 1000)
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '799/1080', '1'], 'fit': 'cover'}],
                   sources=[{'id': 'tiny', 'path': 'media/tiny.mp4', 'kind': 'video'}],
                   loops=[{'id': 'loop-1', 'bank': ['tiny']}])
        lines, failed = self.run_check(st, limit=3.997)
        self.assertTrue(failed)
        self.assertIn('4.00x', lines[0])

    def test_non_finite_and_malformed_input_is_unusable(self):
        with self.assertRaises(ValueError):
            ec.number('1/0')
        with self.assertRaises(ValueError):
            ec.number(float('nan'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.json'
            for text in ('null', '{"sources": [], "loops": [], "layouts": []}',
                         '{"sources": [{"id": "a"}], "loops": [], "layouts": {}}'):
                path.write_text(text)
                self.assertEqual(ec.main([str(path), '--size', 'portrait=10x10']), 2)
            path.write_text('{}')
            for bad in ('nan', 'inf'):
                self.assertEqual(ec.main([str(path), '--size', 'portrait=10x10', '--limit', bad]), 2)

    def test_probe_size_swaps_axes_for_rotated_clips(self):
        import subprocess
        from unittest import mock
        out = json.dumps({'streams': [{'width': 480, 'height': 270,
                                       'side_data_list': [{'rotation': -90}]}]})
        done = subprocess.CompletedProcess([], 0, stdout=out, stderr='')
        with mock.patch.object(subprocess, 'run', return_value=done):
            self.assertEqual(ec.probe_size(Path('x.mp4'), ffprobe='ffprobe'), (270, 480))
        with mock.patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('ffprobe', 60)):
            with self.assertRaises(RuntimeError):
                ec.probe_size(Path('x.mp4'), ffprobe='ffprobe')

    def test_sources_pair_only_with_the_geometry_active_while_they_play(self):
        SIZES['wide.mp4'] = (1920, 1080)
        SIZES['tall.mp4'] = (200, 1000)
        st = state(
            cells=[{'loop': 'loop-1', 'rect': ['0', '0', '4/5', '1'], 'fit': 'cover'},
                   {'loop': 'loop-2', 'rect': ['4/5', '0', '1/5', '1'], 'fit': 'cover'}],
            sources=[{'id': 'wide', 'path': 'media/wide.mp4', 'kind': 'video'},
                     {'id': 'tall', 'path': 'media/tall.mp4', 'kind': 'video'}],
            loops=[{'id': 'loop-1', 'bank': ['wide']}, {'id': 'loop-2', 'bank': ['tall']}])
        st['events'] = [
            {'frame': 10, 'op': 'move', 'loop': 'loop-1', 'orientation': 'portrait',
             'rect': ['0', '0', '1/5', '1']},
            {'frame': 10, 'op': 'move', 'loop': 'loop-2', 'orientation': 'portrait',
             'rect': ['1/5', '0', '4/5', '1']},
            {'frame': 10, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'}]
        lines, failed = self.run_check(st)
        self.assertFalse(failed, lines)
        self.assertEqual(len(lines), 4)

    def test_repeated_swaps_keep_candidates_unique(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'},
                          {'loop': 'loop-2', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-big']},
                          {'id': 'loop-2', 'bank': ['clip-small']}])
        st['events'] = [{'frame': n + 1, 'op': 'swap', 'a': 'loop-1', 'b': 'loop-2'}
                        for n in range(200)]
        loops = {item['id']: item for item in st['loops']}
        self.assertEqual(sorted(ec.candidate_sources(st, 'loop-1', loops)),
                         ['clip-big', 'clip-small'])
        lines, _ = self.run_check(st)
        self.assertEqual(len(lines), 4)

    def test_reroll_returns_a_loop_to_its_bank(self):
        st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1'], 'fit': 'cover'}],
                   loops=[{'id': 'loop-1', 'bank': ['clip-big']}])
        st['events'] = [{'frame': 3, 'op': 'cue', 'loop': 'loop-1', 'source': 'clip-small'},
                        {'frame': 6, 'op': 'reroll', 'loop': 'loop-1'}]
        loops = {'loop-1': st['loops'][0]}
        self.assertEqual(ec.candidate_sources(st, 'loop-1', loops, 0, 3), ['clip-big'])
        self.assertEqual(ec.candidate_sources(st, 'loop-1', loops, 3, 6), ['clip-small'])
        self.assertEqual(ec.candidate_sources(st, 'loop-1', loops, 6), ['clip-big'])

    def test_missing_or_empty_bank_is_unusable(self):
        for loops in ([{'id': 'loop-1'}], [{'id': 'loop-1', 'bank': []}]):
            st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1']}], loops=loops)
            with self.assertRaises(ValueError):
                self.run_check(st)

    def test_cue_or_reroll_of_unknown_loop_is_unusable(self):
        for event in ({'frame': 3, 'op': 'cue', 'loop': 'nope', 'source': 'clip-small'},
                      {'frame': 3, 'op': 'reroll', 'loop': 'nope'}):
            st = state(cells=[{'loop': 'loop-1', 'rect': ['0', '0', '1', '1']}],
                       loops=[{'id': 'loop-1', 'bank': ['clip-big']}])
            st['events'] = [event]
            with self.assertRaises(ValueError):
                self.run_check(st)

    def test_layout_must_map_every_loop_once(self):
        loops = [{'id': 'loop-1', 'bank': ['clip-big']}]
        cell = {'loop': 'loop-1', 'rect': ['0', '0', '1', '1']}
        for cells in ([], [cell, dict(cell)]):
            with self.assertRaises(ValueError):
                self.run_check(state(cells=cells, loops=loops))

    def test_crop_that_collapses_is_unusable_and_stills_skip_chroma_alignment(self):
        with self.assertRaises(ValueError):
            ec.sliced_size((270, 480), (0.001, 0.5))
        self.assertEqual(ec.sliced_size((270, 480), (0.5, 0.5)), (134, 240))
        self.assertEqual(ec.sliced_size((270, 480), (0.5, 0.5), align=1), (135, 240))
        self.assertEqual(ec.sliced_size((270, 480), (0.01, 0.5), align=1), (2, 240))


class MainTests(unittest.TestCase):
    def test_missing_file_is_usage_error(self):
        self.assertEqual(ec.main(['does-not-exist.json', '--size', 'portrait=10x10']), 2)

    def test_bad_limit_is_usage_error(self):
        with tempfile.NamedTemporaryFile(suffix='.json') as tmp:
            tmp.write(b'{}')
            tmp.flush()
            self.assertEqual(ec.main([tmp.name, '--size', 'portrait=10x10', '--limit', '0']), 2)


if __name__ == '__main__':
    unittest.main()
