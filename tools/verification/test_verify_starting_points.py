"""The starting-point checker: pinned view, manifest files, the live download, and each relationship rule."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from simvltanea.browser import STARTING_POINTS
from tools.verification import verify_starting_points as checker



def load_pin() -> dict:
    return json.loads(checker.PIN_PATH.read_text(encoding='utf-8'))


PIN: dict = {}


def setUpModule():
    PIN.update(load_pin())


def manifest_from_pin(pin: dict) -> dict:
    """A public-demo manifest carrying exactly the facts the pin keeps (clips listed in reverse order)."""
    clips = []
    for id_, length in zip(pin['ids'], pin['frames']):
        tags = pin['tags'].get(id_, {'shot': 'medium', 'palette': [], 'mood': []})
        clips.append({'id': id_, 'file': f'clips/{id_}.mp4', 'duration_seconds': length / 48,
                      'tags': {'shot': tags['shot'], 'palette': tags['palette'], 'mood': tags['mood']},
                      'variants': {'boomerang': {'id': id_[::-1], 'duration_seconds': (length + 0.5) / 24}}})
    return {'schema': checker.LIBRARY_SCHEMA, 'clips': clips[::-1]}


def run(argv, opener=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = checker.main(argv, **({'opener': opener} if opener else {}))
    return code, out.getvalue(), err.getvalue()


class PinTests(unittest.TestCase):
    def test_the_pin_resolves_every_point_and_covers_their_clips(self):
        self.assertEqual(checker.check(checker.view_from_pin(PIN)), [])
        used = {clip for point in STARTING_POINTS for clip in point['clips']}
        self.assertEqual(set(PIN['tags']), used)
        self.assertEqual((PIN['format'], PIN['library'], PIN['clips']), (checker.PIN_FORMAT, checker.LIBRARY_SCHEMA,
                                                                          len(PIN['ids'])))
        code, out, _ = run([])
        self.assertEqual(code, 0)
        self.assertIn(f'{len(STARTING_POINTS)} starting points resolve against {len(PIN["ids"])} public clips', out)

    def test_a_pin_rebuilt_from_a_manifest_is_the_same_view_and_deterministic(self):
        data = json.dumps(manifest_from_pin(PIN)).encode()
        rebuilt = checker.pin_from_manifest(data)
        for key in ('ids', 'frames', 'tags', 'clips'):
            self.assertEqual(rebuilt[key], PIN[key])
        self.assertEqual(checker.pin_bytes(rebuilt), checker.pin_bytes(checker.pin_from_manifest(data)))
        with tempfile.TemporaryDirectory() as temp:
            manifest, pin = Path(temp) / 'manifest.json', Path(temp) / 'pin.json'
            manifest.write_bytes(data)
            code, out, _ = run(['--manifest', str(manifest), '--pin', str(pin), '--write-pin'])
            self.assertEqual(code, 0, out)
            self.assertEqual(pin.read_bytes(), checker.pin_bytes(rebuilt))
            self.assertEqual(run(['--pin', str(pin)])[0], 0)

    def test_the_live_manifest_is_downloaded_with_the_pages_user_agent(self):
        data = json.dumps(manifest_from_pin(PIN)).encode()
        seen = []

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(request, timeout):
            seen.append((request.full_url, request.get_header('User-agent'), timeout))
            return Response(data)

        code, out, _ = run(['--live'], opener=opener)
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [(checker.LIVE_MANIFEST, checker.USER_AGENT, 60)])

    def test_unreadable_input_exits_two(self):
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / 'bad.json'
            for text in ('not json', json.dumps({'schema': 'other/1', 'clips': []}),
                         json.dumps({'schema': checker.LIBRARY_SCHEMA, 'clips': [{'id': 'a'}]})):
                bad.write_text(text)
                code, _, err = run(['--manifest', str(bad)])
                self.assertEqual(code, 2, text)
                self.assertIn('cannot read the library', err)
            bad.write_text(json.dumps({**PIN, 'clips': 3}))
            self.assertEqual(run(['--pin', str(bad)])[0], 2)


class RuleTests(unittest.TestCase):
    """Each rule refuses a library in which the relationship no longer holds."""

    def view(self):
        return json.loads(json.dumps(checker.view_from_pin(PIN)))

    def point(self, slug):
        return next(point for point in STARTING_POINTS if point['slug'] == slug)

    def problems(self, slug, change):
        view = self.view()
        point = self.point(slug)
        change(view, point)
        return checker.check_point(point, view)

    def set_length(self, view, point, panel, frames):
        view['frames'][point['loops'][panel]] = frames

    def test_a_withdrawn_or_moved_clip_is_reported_by_id(self):
        view = self.view()
        view['ids'] = view['ids'][1:]
        view['frames'] = view['frames'][1:]
        problems = checker.check(view)
        self.assertTrue(problems)
        self.assertTrue(all(problem.split(':')[0] in {p['slug'] for p in STARTING_POINTS} for problem in problems))
        short = {'ids': PIN['ids'][:100], 'frames': PIN['frames'][:100], 'tags': PIN['tags']}
        self.assertIn('opposites: pool number 384 is beyond the library (100 clips)', checker.check(short))

    def test_length_rules(self):
        self.assertIn('lengths [134, 134, 134, 135] are not in the ratio 1:1:1:1',
                      self.problems('unison', lambda v, p: self.set_length(v, p, 3, 135))[0])
        self.assertIn('not in the ratio 2:3', self.problems('two-against-three', lambda v, p: self.set_length(v, p, 1, 109))[0])
        self.assertIn('not a whole number of shared cycles',
                      self.problems('three-against-four', lambda v, p: (self.set_length(v, p, 0, 75),
                                                                        self.set_length(v, p, 1, 100)))[0])
        self.assertIn('not one frame apart', self.problems('slow-drift', lambda v, p: self.set_length(v, p, 1, 74))[0])
        self.assertIn('not the drift cycle', self.problems('slow-drift', lambda v, p: (self.set_length(v, p, 0, 60),
                                                                                       self.set_length(v, p, 1, 61)))[0])
        self.assertIn('not the shortest and longest',
                      self.problems('shortest-and-longest', lambda v, p: v['frames'].__setitem__(0, 7))[0])
        self.assertIn('meet again within the piece',
                      self.problems('unrelated-lengths', lambda v, p: self.set_length(v, p, 1, 178))[0])

    def test_tag_rules(self):
        def retag(slug, panel, **tags):
            def change(view, point):
                view['tags'][point['clips'][panel]] = {**view['tags'][point['clips'][panel]], **tags}
            return self.problems(slug, change)
        self.assertIn('shot sizes are not all different', retag('opposites', 0, shot='wide')[0])
        self.assertIn('share a palette colour or a mood', retag('opposites', 2, mood=['serene'])[0])
        self.assertIn('do not alternate', retag('close-ups-and-wide-shots', 1, shot='medium')[0])
        self.assertIn('not every clip is green and serene', retag('green-and-serene', 3, palette=['blue'])[0])
        self.assertIn('tags of its clips are not known',
                      self.problems('opposites', lambda v, p: v['tags'].pop(p['clips'][0]))[0])
        code, out, _ = run(['--pin', str(checker.PIN_PATH)])
        self.assertEqual(code, 0, out)


if __name__ == '__main__':
    unittest.main()
