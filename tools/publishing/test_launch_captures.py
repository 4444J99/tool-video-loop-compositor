"""The README's launch section: its captures come from the running Studio and the text matches the code.

``CaptureRegenerationTests`` builds the generated library, drives the staged Studio in headless Chromium and
makes every capture twice: each must be a non-empty PNG of its declared size, and both runs must give the
same bytes. Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH), FFmpeg
and ffprobe. Missing tools fail; nothing skips.

The other suites read the repository only: the README shows every tracked capture with its caption, links
the live Studio, lists every play mode with the preset table's own words, and its quick start runs only
commands that the tested quick start guide runs.
"""
from __future__ import annotations

import re
import shutil
import unittest
from urllib.parse import parse_qs, urlsplit

from simvltanea.authoring.play_presets import PRESET_TABLE
from tools.paths import LAYOUT, REPO_ROOT, WORK_DIR
from tools.publishing import launch_captures as lc
from tools.verification.verify_live_site import LIVE_URL


def readme() -> str:
    return (REPO_ROOT / 'README.md').read_text(encoding='utf-8')


def quick_start() -> str:
    return (LAYOUT.path('docs') / 'authoring' / 'QUICK_START.md').read_text(encoding='utf-8')


def section(text: str, title: str) -> str:
    start = text.index(f'\n## {title}\n')
    end = text.find('\n## ', start + 1)
    return text[start:end if end >= 0 else len(text)]


def code_lines(text: str) -> list[str]:
    return [line.strip() for block in re.findall(r'```(?:bash|powershell)\n(.*?)```', text, flags=re.S)
            for line in block.splitlines() if line.strip() and not line.strip().startswith('#')]


class CaptureDefinitionTests(unittest.TestCase):
    def test_every_capture_is_a_distinct_valid_studio_address(self):
        self.assertEqual(len({shot.name for shot in lc.CAPTURES}), len(lc.CAPTURES))
        for shot in lc.CAPTURES:
            query = parse_qs(urlsplit(shot.address).query)
            self.assertEqual(urlsplit(shot.address).path, '/watch.html')
            self.assertEqual(query['seed'], [str(lc.SEED)])
            self.assertEqual((query['fx'], query['evolve']), (['0'], ['0']))
            mix = query['mix'][0]
            self.assertEqual(mix[0], shot.family[0])
            loops = [int(index) for index in mix[1:].split('.')]
            # Distinct clips that the generated library has: no filler, no duplication.
            self.assertEqual(len(set(loops)), len(loops))
            self.assertTrue(all(0 <= index < len(lc.GENERATORS) for index in loops))
            self.assertEqual(query.get('welcome'), ['1'] if shot.welcome else None)
        ranges = {'strips': range(1, 13), 'authored': range(2, 8)}
        for shot in lc.CAPTURES:
            self.assertIn(shot.panels, ranges[shot.family])

    def test_tracked_captures_are_pngs_of_their_declared_size(self):
        for shot in lc.CAPTURES:
            data = (lc.CAPTURE_DIR / shot.name).read_bytes()
            self.assertGreater(len(data), 10000, shot.name)
            self.assertEqual(lc.png_size(data), (shot.width, shot.height), shot.name)

    def test_a_png_of_the_wrong_size_or_not_a_png_is_refused(self):
        shot = lc.CAPTURES[0]
        with self.assertRaises(lc.CaptureError):
            lc.check_png(b'not a picture', shot)
        wrong = lc.PNG_SIGNATURE + b'\x00\x00\x00\rIHDR' + (1).to_bytes(4, 'big') + (1).to_bytes(4, 'big')
        with self.assertRaises(lc.CaptureError):
            lc.check_png(wrong, shot)


class ReadmeLaunchSectionTests(unittest.TestCase):
    def test_opening_paragraph_links_the_live_studio(self):
        opening = readme().split('\n\n')[1]
        self.assertTrue(opening.startswith('Reusable software for independently clocked simultaneous audiovisual '
                                           'compositions.'))
        self.assertIn(f'<{LIVE_URL}>', readme().split('\n## ')[0])

    def test_every_capture_is_shown_with_its_caption(self):
        studio = section(readme(), 'The Studio')
        for shot in lc.CAPTURES:
            path = lc.CAPTURE_DIR.relative_to(REPO_ROOT).as_posix() + '/' + shot.name
            self.assertIn(path, studio)
            self.assertIn(f'\n{shot.caption}\n', studio)
        self.assertIn('python3 -m tools.publishing.launch_captures', studio)

    def test_every_play_mode_has_one_line_in_the_preset_tables_words(self):
        lines = [line for line in section(readme(), 'Play modes').splitlines() if line.startswith('- `')]
        self.assertEqual(lines, [f"- `{name}`: {entry['description']}" for name, entry in PRESET_TABLE.items()])

    def test_own_library_section_links_existing_guides(self):
        own = section(readme(), 'Your own library')
        links = re.findall(r'\]\(([^)]+)\)', own)
        self.assertGreaterEqual(len(links), 3)
        for link in links:
            self.assertTrue((REPO_ROOT / link).is_file(), link)

    def test_quick_start_runs_only_commands_the_tested_guide_runs(self):
        commands = code_lines(section(readme(), 'Quick start'))
        self.assertGreaterEqual(len(commands), 5)
        guide = set(code_lines(quick_start()))
        self.assertEqual([command for command in commands if command not in guide], [])


class CaptureRegenerationTests(unittest.TestCase):
    """Make every capture from the running Studio, twice, and compare."""

    def test_captures_regenerate_non_empty_and_byte_identical(self):
        for name in ('ffmpeg', 'ffprobe'):
            self.assertIsNotNone(shutil.which(name), f'{name} must be on PATH (no skip substituted)')
        root = WORK_DIR / 'launch-captures-test'
        if root.exists():
            shutil.rmtree(root)
        runs = []
        for run in ('first', 'second'):
            written = lc.make_captures(root / run / 'out', work=root / run)
            self.assertEqual([path.name for path in written], [shot.name for shot in lc.CAPTURES])
            runs.append({path.name: path.read_bytes() for path in written})
        for shot in lc.CAPTURES:
            data = runs[0][shot.name]
            self.assertGreater(len(data), 10000, shot.name)
            self.assertEqual(lc.png_size(data), (shot.width, shot.height), shot.name)
            self.assertEqual(data, runs[1][shot.name], f'{shot.name} differs between two runs')


if __name__ == '__main__':
    unittest.main()
