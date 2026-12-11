"""The post-kit allowlist: library clip identifiers cleared for post-kit footage.

The allowlist pairs each checked-in 12-hex id with a few words describing what the
clip shows, and the loader raises on anything not on it.
"""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from tools.paths import WORK_DIR
from tools.publishing import layout_clips, version_clips
from simvltanea.authoring import sha256_file
from tools.publishing.launch_captures import make_library
from tools.publishing.stage_library_site import check_library
from tools.publishing.post_kit_allowlist import (AllowlistError, allowlisted,
                                                 DEFAULT, load_allowlist)

ROOT = WORK_DIR / 'post-kit-allowlist-test'


def write_allowlist(entries: dict[str, str], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, indent=2) + '\n', encoding='utf-8')
    return path


class AllowlistLoadTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / 'allowlist.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def test_loads_each_id_with_what_it_shows(self):
        write_allowlist({'aaaa1111aaaa': 'wide shot of still water',
                         'bbbb2222bbbb': 'close-up of leaves in wind'}, self.path)
        self.assertEqual(load_allowlist(self.path),
                         {'aaaa1111aaaa': 'wide shot of still water',
                          'bbbb2222bbbb': 'close-up of leaves in wind'})

    def test_rejects_a_document_that_is_not_an_object(self):
        write_allowlist(['aaaa1111aaaa'], self.path)  # type: ignore[arg-type]
        with self.assertRaises(AllowlistError):
            load_allowlist(self.path)

    def test_rejects_an_id_that_is_not_twelve_hex_digits(self):
        write_allowlist({'not-a-clip-id': 'a clip'}, self.path)
        with self.assertRaises(AllowlistError):
            load_allowlist(self.path)

    def test_rejects_a_missing_description(self):
        write_allowlist({'aaaa1111aaaa': ''}, self.path)
        with self.assertRaises(AllowlistError):
            load_allowlist(self.path)

    def test_rejects_a_duplicate_id_in_the_document(self):
        self.path.write_text('{"aaaa1111aaaa": "water", "aaaa1111aaaa": "trees"}', encoding='utf-8')
        with self.assertRaises(AllowlistError):
            load_allowlist(self.path)

    def test_a_missing_file_is_an_allowlist_error(self):
        with self.assertRaises(AllowlistError):
            load_allowlist(ROOT / 'does-not-exist.json')

    def test_rejects_bad_json(self):
        self.path.write_text('{not closed', encoding='utf-8')
        with self.assertRaises(AllowlistError):
            load_allowlist(self.path)


class AllowlistedTests(unittest.TestCase):
    def setUp(self):
        self.allowlist = {'aaaa1111aaaa': 'wide shot of still water'}

    def test_returns_the_description_for_a_listed_identifier(self):
        self.assertEqual(allowlisted(self.allowlist, 'aaaa1111aaaa'),
                         'wide shot of still water')

    def test_raises_for_an_identifier_not_on_the_list(self):
        with self.assertRaises(AllowlistError) as caught:
            allowlisted(self.allowlist, 'zzzz9999zzzz')
        self.assertIn('zzzz9999zzzz', str(caught.exception))


class CheckedInAllowlistTests(unittest.TestCase):
    def test_checked_in_allowlist_covers_every_pinned_library_clip(self):
        pin = json.loads((Path(__file__).resolve().parents[2] / 'fixtures'
                          / 'public-library-pin.json').read_text(encoding='utf-8'))
        allowlist = load_allowlist(DEFAULT)
        self.assertEqual(set(allowlist), set(pin['ids']))
        for clip_id, what in allowlist.items():
            self.assertIsInstance(clip_id, str)
            self.assertEqual(len(clip_id), 12)
            self.assertTrue(all(char in '0123456789abcdef' for char in clip_id))
            self.assertIsInstance(what, str)
            self.assertGreater(len(what.split()), 2)


class LayoutClipAllowlistTests(unittest.TestCase):
    """``library_sources`` selects only allowlisted clips and refuses unlisted footage."""

    @classmethod
    def setUpClass(cls):
        cls.root = ROOT / 'library'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, ROOT, True)
        cls.manifest = make_library(cls.root)
        cls.library = cls.root / 'library'
        cls.ids = [clip['id'] for clip in cls.manifest['clips']]

    def test_selects_only_the_allowlisted_clips(self):
        allowlist = {clip_id: 'scenery reviewed across its duration' for clip_id in self.ids}
        sources, originals = layout_clips.library_sources(self.library, self.root / 'media',
                                                          allowlist)
        self.assertEqual(len(sources), 6)
        self.assertEqual([original.name for original in originals], [f'loop-{n}.mp4' for n in range(1, 7)])
        listed = check_library(self.library)
        self.assertEqual([sha256_file(original) for original in originals],
                         [sha256_file(self.library / clip['file']) for clip in listed[:6]])

    def test_refuses_a_library_with_fewer_than_six_allowlisted_clips(self):
        allowlist = {clip_id: 'scenery' for clip_id in self.ids[:4]}
        with self.assertRaises(layout_clips.LayoutClipError):
            layout_clips.library_sources(self.library, self.root / 'media', allowlist)

    def test_allows_sources_when_no_allowlist_is_given(self):
        sources, originals = layout_clips.library_sources(self.library, self.root / 'media')
        self.assertEqual(len(sources), 6)


class VersionClipAllowlistTests(unittest.TestCase):
    """``chosen_audio`` takes sound only from allowlisted clips."""

    @classmethod
    def setUpClass(cls):
        cls.root = ROOT / 'sound-library'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, ROOT, True)
        cls.manifest = make_library(cls.root)
        cls.library = cls.root / 'library'
        cls.ids = [clip['id'] for clip in cls.manifest['clips']]

    def test_picks_sound_only_from_allowlisted_clips(self):
        allowlist = {clip_id: 'scenery' for clip_id in self.ids}
        tracks = version_clips.chosen_audio(self.library, allowlist=allowlist)
        self.assertEqual(len(tracks), version_clips.AUDIO_CLIPS)

    def test_refuses_when_a_clip_the_replays_show_is_unlisted(self):
        allowlist = {clip_id: 'scenery' for clip_id in self.ids[:1]}
        with self.assertRaises(version_clips.CaptureError):
            version_clips.chosen_audio(self.library, allowlist=allowlist)

    def test_refuses_an_allowlist_that_lists_nothing_in_the_library(self):
        with self.assertRaises(version_clips.CaptureError):
            version_clips.chosen_audio(self.library, allowlist={'ffffffffffff': 'elsewhere'})


if __name__ == '__main__':
    unittest.main()
