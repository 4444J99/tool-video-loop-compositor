"""#227: the staged public site ships _headers, 404.html, robots.txt and link-preview metadata.

The site is staged by the real Pages build path (``build_studio_site`` with a local library), then every
launch file is read back the way Cloudflare Pages and a link-preview crawler read it.
"""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import json
import re
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from simvltanea.browser import (PUBLIC_SITE_URL, SHARE_PREVIEW_FILE, SHARE_PREVIEW_SIZE, SHARE_TITLE,
                                STUDIO_FILES, WELCOME_LINE)
from tools.publishing import launch_files as lf
from tools.publishing.build_studio_site import build_studio_site
from tools.publishing.stage_library_site import FORBIDDEN_METADATA

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / 'README.md'

CSP_DIRECTIVES = {'default-src', 'script-src', 'script-src-elem', 'script-src-attr', 'style-src',
                  'style-src-elem', 'style-src-attr', 'img-src', 'media-src', 'connect-src', 'font-src',
                  'frame-src', 'child-src', 'worker-src', 'manifest-src', 'object-src', 'base-uri',
                  'form-action', 'frame-ancestors', 'upgrade-insecure-requests', 'sandbox'}
CSP_SOURCE = re.compile(r"""^(?:'(?:none|self|unsafe-inline|unsafe-eval|strict-dynamic|wasm-unsafe-eval)'
    |\*
    |'sha(?:256|384|512)-[A-Za-z0-9+/]+={0,2}'
    |[a-z][a-z0-9+.-]*:
    |(?:https?://)?(?:\*\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*(?::\d+)?(?:/[^\s;,]*)?)$""", re.X)
CACHE_DIRECTIVE = re.compile(r'^(?:public|private|no-cache|no-store|must-revalidate|immutable|'
                             r'(?:max-age|s-maxage|stale-while-revalidate)=\d+)$')
PERMISSION = re.compile(r'^[a-z][a-z-]*=\((?:\s*(?:self|"[^"]+"))*\s*\)$')
REFERRER_POLICIES = {'no-referrer', 'no-referrer-when-downgrade', 'origin', 'origin-when-cross-origin',
                     'same-origin', 'strict-origin', 'strict-origin-when-cross-origin', 'unsafe-url'}
PALETTES = (['blue', 'gold'], ['red'], [], ['green', 'white'], ['nonsense', 'teal', 'black'], ['pink', 'gray'])


def parse_csp(policy: str) -> dict[str, list[str]]:
    """A policy's directives; fails on an unknown directive, a repeated one or a malformed source."""
    directives: dict[str, list[str]] = {}
    for part in policy.split(';'):
        tokens = part.split()
        if not tokens:
            continue
        name, sources = tokens[0].lower(), tokens[1:]
        if name not in CSP_DIRECTIVES or name in directives:
            raise ValueError(f'unknown or repeated directive {name!r}')
        bad = [source for source in sources if not CSP_SOURCE.match(source)]
        if bad or ("'none'" in sources and len(sources) > 1):
            raise ValueError(f'{name}: malformed sources {bad or sources}')
        directives[name] = sources
    if not directives:
        raise ValueError('empty policy')
    return directives


CHAIN = {'script-src-elem': ('script-src',), 'script-src-attr': ('script-src',), 'style-src-elem': ('style-src',),
         'style-src-attr': ('style-src',), 'frame-src': ('child-src',), 'worker-src': ('child-src', 'script-src')}
FETCH = sorted(name for name in CSP_DIRECTIVES if name.endswith('-src') and name != 'default-src')


def effective(policy: dict[str, list[str]], directive: str) -> set[str] | None:
    """The sources a policy allows for one fetch directive, following CSP's fallback chain."""
    for name in (directive, *CHAIN.get(directive, ()), 'default-src'):
        if name in policy:
            return set(policy[name]) - {"'none'"}
    return None


def at_least_as_strict(header: str, meta: str) -> bool:
    strict, declared = parse_csp(header), parse_csp(meta)
    for directive in FETCH:
        allowed = effective(declared, directive)
        if allowed is None:
            continue
        sent = effective(strict, directive)
        if sent is None or not sent <= allowed:
            return False
    for directive in ('base-uri', 'form-action', 'frame-ancestors'):
        if directive in declared:
            if directive not in strict or not set(strict[directive]) - {"'none'"} <= (
                    set(declared[directive]) - {"'none'"}):
                return False
    return True


class Head(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.title, self.links = None, []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'meta':
            key = values.get('property') or values.get('name')
            if key:
                self.meta.setdefault(key, []).append(values.get('content'))
        if tag == 'title':
            self._in_title = True
        if tag == 'a':
            self.links.append(values.get('href'))

    def handle_endtag(self, tag):
        if tag == 'title':
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title or '') + data


def head(html: str) -> Head:
    parser = Head()
    parser.feed(html)
    return parser


def png_pixel(data: bytes, x: int, y: int) -> tuple[int, int, int]:
    """Decode one pixel of an unfiltered 8-bit RGB PNG (the only kind share_preview_png writes)."""
    width = struct.unpack('>I', data[16:20])[0]
    raw, offset = b'', 8
    while offset < len(data):
        (length,) = struct.unpack('>I', data[offset:offset + 4])
        if data[offset + 4:offset + 8] == b'IDAT':
            raw += data[offset + 8:offset + 8 + length]
        offset += 12 + length
    rows = zlib.decompress(raw)
    stride = 1 + width * 3
    assert rows[y * stride] == 0
    start = y * stride + 1 + x * 3
    return tuple(rows[start:start + 3])


def make_library(folder: Path) -> list[dict]:
    (folder / 'clips').mkdir(parents=True)
    clips = []
    for index, palette in enumerate(PALETTES):
        data = b'\x00\x00\x00\x18ftypisom' + f'public clip {index}'.encode()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (folder / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': 480, 'height': 270,
                      'orientation': 'landscape', 'duration_seconds': 2, 'bytes': len(data),
                      'tags': {'palette': palette}})
    (folder / 'manifest.json').write_text(json.dumps({'schema': 'simvltanea.public-demo/1', 'clips': clips}))
    return clips


def tree(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob('*')) if path.is_file()}


class StagedLaunchFilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix='launch-files-test-'))
        cls.clips = make_library(cls.temp / 'library')
        build_studio_site(cls.temp / 'site', library=cls.temp / 'library')
        cls.site = cls.temp / 'site'
        cls.rules = lf.parse_headers((cls.site / '_headers').read_text(encoding='utf-8'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def files(self) -> list[str]:
        return sorted(path.relative_to(self.site).as_posix() for path in self.site.rglob('*') if path.is_file())

    def test_the_launch_files_are_staged_beside_the_studio(self):
        top = {path.name for path in self.site.iterdir() if path.is_file()}
        # build.json (the source commit, read by check.html) and the reproducible manifest.json
        # (#374, every published file's hash) are the other top-level files.
        self.assertEqual(top, {*STUDIO_FILES, *lf.LAUNCH_FILES, 'build.json', 'manifest.json'})
        self.assertEqual(set(lf.LAUNCH_FILES), {'_headers', '404.html', 'robots.txt', SHARE_PREVIEW_FILE,
                                                  'feed.xml', 'sitemap.xml', 'versions.json'})

    def test_staging_twice_gives_the_same_bytes(self):
        again = self.temp / 'again'
        build_studio_site(again, library=self.temp / 'library')
        self.assertEqual(tree(again), tree(self.site))

    def test_robots_allows_every_crawler(self):
        self.assertEqual((self.site / 'robots.txt').read_text(), 'User-agent: *\nAllow: /\n\nSitemap: ' + PUBLIC_SITE_URL + 'sitemap.xml\n')

    def test_not_found_page_links_back_to_the_studio_in_its_own_style(self):
        html = (self.site / '404.html').read_text(encoding='utf-8')
        page = head(html)
        self.assertEqual(page.title, 'Page not found · SIMVLTANEA')
        self.assertEqual(page.meta['robots'], ['noindex'])
        self.assertIn('Open the Studio', html)
        self.assertIn('#0a0a0b', html)  # the Studio's background
        policy = parse_csp(lf.meta_policies(html)[0])
        self.assertEqual(policy['default-src'], ["'none'"])
        style = re.search(r'<style>(.*?)</style>', html, re.S).group(1)
        script = re.search(r'<script>(.*?)</script>', html, re.S).group(1)
        self.assertEqual(policy['style-src'], [f"'sha256-{lf.NOT_FOUND_STYLE_HASH}'"])
        self.assertEqual(policy['script-src'], [f"'sha256-{lf.NOT_FOUND_SCRIPT_HASH}'"])
        self.assertEqual(policy['form-action'], ["'self'"])
        self.assertEqual(lf.NOT_FOUND_STYLE_HASH, __import__('base64').b64encode(
            hashlib.sha256(style.encode()).digest()).decode())
        self.assertEqual(lf.NOT_FOUND_SCRIPT_HASH, __import__('base64').b64encode(
            hashlib.sha256(script.encode()).digest()).decode())
        self.assertEqual(html.count('<script'), 1)
        self.assertNotIn('src=', html.replace('<script>', ''))  # no external script or image
        self.assertNotIn('http', html.replace('http-equiv', ''))

    def test_not_found_page_links_resolve_and_list_every_version(self):
        from simvltanea.browser import ENGINEERED_ITERATIONS
        html = (self.site / '404.html').read_text(encoding='utf-8')
        hrefs = re.findall(r'<a href="([^"]+)"', html)
        for target in ('/', '/iterations.html', '/process.html', '/not-recovered/'):
            self.assertIn(target, hrefs)
        action = re.search(r'<form action="([^"]+)" method="get"', html).group(1)
        self.assertEqual(action, '/iterations.html')
        self.assertIn('name="search"', html)
        for href in hrefs:
            self.assertTrue(href.startswith('/'), href)
            path = self.site / href.lstrip('/')
            self.assertTrue(path.is_file() or (path / 'index.html').is_file(), href)
        slugs = [item['slug'] for item in ENGINEERED_ITERATIONS if item.get('url')]
        self.assertTrue(slugs)
        for slug in slugs:
            self.assertIn(f'<li data-slug="{slug.lower()}"><a href="/versions/{slug}/">', html)

    def test_not_found_page_is_not_in_the_offline_precache(self):
        from simvltanea.browser.browser_offline import read_worker_build
        build = read_worker_build((self.site / 'sw.js').read_text(encoding='utf-8'))
        self.assertNotIn('404.html', build['files'])

    def test_nearest_versions_by_edit_distance(self):
        slugs = ['alpha', 'alphabet', 'beta', 'gamma', 'delta', 'epsilon']
        self.assertEqual(lf.nearest_slugs('/versions/alpah/', slugs), ['alpha', 'alphabet', 'beta', 'gamma', 'delta'])
        self.assertEqual(lf.nearest_slugs('GAMMA.html', slugs)[0], 'gamma')
        self.assertEqual(len(lf.nearest_slugs('x', slugs)), 5)

    def test_page_script_agrees_with_the_python_reference(self):
        import json as _json
        import shutil as _shutil
        from simvltanea import subprocess_retry as retry
        node = _shutil.which('node')
        if node is None:
            self.skipTest('node is not installed')
        slugs = ['alpha', 'alphabet', 'beta', 'gamma', 'delta', 'epsilon']
        harness = (
            "const [script, slugs, path] = JSON.parse(process.argv[1]);\n"
            "const mk = s => ({getAttribute: n => s, cloneNode(){ return {slug: s}; }});\n"
            "const lis = slugs.map(mk); const out = [];\n"
            "const els = {'all-versions': {querySelectorAll: () => lis}, near: {hidden: true},\n"
            "  'near-list': {appendChild: x => out.push(x.slug)}};\n"
            "global.document = {getElementById: id => els[id]};\n"
            "global.location = {pathname: path};\n"
            "eval(script);\n"
            "console.log(JSON.stringify({out, shown: els.near.hidden === false}));")
        for path in ('/versions/alpah/', '/GAMMA.html', '/deltaa', '/x'):
            with self.subTest(path=path):
                result = retry.run([node, '-e', harness, _json.dumps([lf.NOT_FOUND_SCRIPT, slugs, path])],
                                        capture_output=True, text=True, check=True)
                got = _json.loads(result.stdout)
                self.assertEqual(got['out'], lf.nearest_slugs(path, slugs))
                self.assertTrue(got['shown'])

    def test_studio_pages_carry_share_preview_metadata(self):
        readme_line = ' '.join(README.read_text(encoding='utf-8').split('\n\n')[1].split()).split('. ')[0] + '.'
        self.assertEqual(readme_line, WELCOME_LINE)
        for name, url in (('watch.html', PUBLIC_SITE_URL + 'watch.html'), ('index.html', PUBLIC_SITE_URL)):
            with self.subTest(page=name):
                page = head((self.site / name).read_text(encoding='utf-8'))
                self.assertTrue(page.title)
                meta = {key: values[0] for key, values in page.meta.items() if len(values) == 1}
                self.assertEqual({key for key, values in page.meta.items() if len(values) > 1}, set())
                for key in ('description', 'og:description', 'twitter:description'):
                    self.assertEqual(meta[key], WELCOME_LINE)
                self.assertEqual(meta['og:title'], SHARE_TITLE)
                self.assertEqual(meta['twitter:title'], SHARE_TITLE)
                self.assertEqual(meta['og:url'], url)
                self.assertEqual(meta['og:type'], 'website')
                self.assertEqual(meta['og:image'], PUBLIC_SITE_URL + SHARE_PREVIEW_FILE)
                self.assertEqual(meta['twitter:image'], meta['og:image'])
                self.assertEqual((int(meta['og:image:width']), int(meta['og:image:height'])), SHARE_PREVIEW_SIZE)
                self.assertEqual(meta['twitter:card'], 'summary_large_image')
                self.assertTrue(meta['og:image:alt'] and meta['twitter:image:alt'])

    def test_share_preview_is_a_plain_png_drawn_from_the_library(self):
        data = (self.site / SHARE_PREVIEW_FILE).read_bytes()
        self.assertEqual(lf.png_chunk_types(data), ['IHDR', 'IDAT', 'IEND'])
        self.assertEqual(struct.unpack('>II', data[16:24]), SHARE_PREVIEW_SIZE)
        self.assertFalse([marker for marker in (*FORBIDDEN_METADATA, b'Exif', b'eXIf', b'tEXt', b'iTXt',
                                                b'zTXt', b'tIME', b'loci') if marker in data])
        self.assertLessEqual(len(data), lf.MAX_PREVIEW_BYTES)
        # The first four clips (id order) with known palette tags give the panels' top colours.
        ordered = [clip for clip in sorted(self.clips, key=lambda clip: clip['id'])
                   if any(name in lf.PALETTE for name in clip['tags']['palette'])][:4]
        tops = [lf.PALETTE[next(name for name in clip['tags']['palette'] if name in lf.PALETTE)]
                for clip in ordered]
        width = SHARE_PREVIEW_SIZE[0]
        span = (width - lf.PREVIEW_GAP * 3) / 4
        for index, colour in enumerate(tops):
            self.assertEqual(png_pixel(data, round(index * (span + lf.PREVIEW_GAP) + span / 2), 0), colour)
        self.assertEqual(png_pixel(data, round(span + lf.PREVIEW_GAP / 2), 300), lf.BACKGROUND)

    def test_share_preview_passes_the_public_media_metadata_rules(self):
        from tools.verification import test_media_metadata_stripping as rules
        if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
            self.skipTest('FFmpeg prerequisite (the same condition the metadata-stripping suite has)')
        self.assertEqual(rules.leaks(self.site / SHARE_PREVIEW_FILE), [])

    def test_every_header_value_parses(self):
        self.assertTrue(self.rules)
        for pattern, headers in self.rules:
            self.assertTrue(pattern.startswith('/'))
            for name, value in headers:
                with self.subTest(pattern=pattern, header=name):
                    if name == 'Content-Security-Policy':
                        parse_csp(value)
                    elif name == 'Cache-Control':
                        self.assertTrue(all(CACHE_DIRECTIVE.match(part.strip()) for part in value.split(',')))
                    elif name == 'Permissions-Policy':
                        items = [part.strip() for part in value.split(',')]
                        self.assertTrue(all(PERMISSION.match(item) for item in items), items)
                        self.assertEqual(len({item.split('=')[0] for item in items}), len(items))
                    elif name == 'Referrer-Policy':
                        self.assertIn(value, REFERRER_POLICIES)
                    elif name == 'X-Content-Type-Options':
                        self.assertEqual(value, 'nosniff')
                    else:
                        self.fail(f'unexpected header {name}')

    def test_security_headers_reach_every_staged_file(self):
        for name in self.files():
            for path in lf.request_paths(name):
                sent = lf.headers_for(self.rules, path)
                self.assertEqual(sent['x-content-type-options'], 'nosniff', path)
                self.assertEqual(sent['referrer-policy'], 'no-referrer', path)
                self.assertIn('camera=()', sent['permissions-policy'])
                self.assertIn('microphone=()', sent['permissions-policy'])
                self.assertIn('geolocation=()', sent['permissions-policy'])
                self.assertNotIn('fullscreen', sent['permissions-policy'])  # the Studio's fullscreen button

    def test_no_page_uses_a_denied_feature(self):
        apis = {'camera': 'getUserMedia', 'microphone': 'getUserMedia', 'geolocation': 'geolocation',
                'payment': 'PaymentRequest', 'usb': 'navigator.usb', 'accelerometer': 'Accelerometer',
                'gyroscope': 'Gyroscope', 'magnetometer': 'Magnetometer'}
        self.assertEqual(set(apis), set(lf.DENIED_FEATURES))
        code = ''.join((self.site / name).read_text(encoding='utf-8') for name in self.files()
                       if name.endswith(('.js', '.html')))
        self.assertEqual([feature for feature, api in apis.items() if api in code], [])

    def test_header_policy_matches_each_page_and_is_never_looser(self):
        pages = [name for name in self.files() if name.endswith('.html')]
        declared = 0
        for name in pages:
            policies = lf.meta_policies((self.site / name).read_text(encoding='utf-8'))
            for path in lf.request_paths(name):
                sent = lf.headers_for(self.rules, path).get('content-security-policy')
                with self.subTest(path=path):
                    if name.startswith('iterations/') and not name.startswith('iterations/era/'):
                        # Replays and their originals share compact route rules that carry only the
                        # framing directive; their own meta policy stays in force.
                        self.assertEqual(sent, 'frame-ancestors *')
                        continue
                    if not policies:
                        # A page that declares no policy is not given one it was never written against.
                        self.assertEqual(sent, "frame-ancestors 'self'")
                        continue
                    # Everything else gets its meta policy plus the one directive a meta tag cannot set.
                    self.assertEqual(sent, policies[0].rstrip().rstrip(';') + "; frame-ancestors 'self'")
                    self.assertTrue(at_least_as_strict(sent, policies[0]))
            declared += bool(policies)
        self.assertGreaterEqual(declared, 7)  # the shell, Watch, Compose, Lab, the catalog, space and 404
        for name in ('index.html', 'watch.html', 'workspace.html', 'lab.html', 'iterations.html', 'space.html',
                     '404.html'):
            self.assertTrue(lf.meta_policies((self.site / name).read_text(encoding='utf-8')), name)

    def test_cache_lifetimes_follow_content_addressing(self):
        for name in self.files():
            for path in lf.request_paths(name):
                cache = lf.headers_for(self.rules, path).get('cache-control')
                with self.subTest(path=path):
                    if re.fullmatch(r'library/clips/[0-9a-f]{12}\.mp4', name):
                        digest = hashlib.sha256((self.site / name).read_bytes()).hexdigest()[:12]
                        self.assertEqual(name, f'library/clips/{digest}.mp4')
                        self.assertEqual(cache, lf.IMMUTABLE_CACHE)
                    else:
                        self.assertNotIn('immutable', cache or '')
                        if name.endswith('.html') or name == 'library/manifest.json':
                            self.assertEqual(cache, lf.REVALIDATE_CACHE)

    def test_no_header_is_set_twice_for_any_path(self):
        # Pages joins a header repeated by two matching rules with a comma; the build refuses that.
        lf.check_single_sources(self.site, self.rules)

    def test_headers_file_round_trips(self):
        rules = lf.header_rules(self.site)
        self.assertEqual(lf.parse_headers(lf.headers_text(rules).decode()), rules)
        self.assertEqual(lf.headers_text(rules), (self.site / '_headers').read_bytes())


class LaunchFileUnitTests(unittest.TestCase):
    def test_pattern_matching_follows_pages(self):
        self.assertTrue(lf.pattern_matches('/*', '/'))
        self.assertTrue(lf.pattern_matches('/library/clips/*', '/library/clips/abc.mp4'))
        self.assertFalse(lf.pattern_matches('/library/clips/*', '/library/manifest.json'))
        self.assertFalse(lf.pattern_matches('/iterations/*', '/iterations.html'))
        self.assertTrue(lf.pattern_matches('/', '/'))
        self.assertFalse(lf.pattern_matches('/', '/watch'))
        self.assertTrue(lf.pattern_matches('/:page/x', '/a/x'))

    def test_request_paths_include_pretty_urls(self):
        self.assertEqual(lf.request_paths('index.html'), ['/', '/index.html'])
        self.assertEqual(lf.request_paths('watch.html'), ['/watch', '/watch.html'])
        self.assertEqual(lf.request_paths('iterations/a/index.html'), ['/iterations/a/', '/iterations/a/index.html'])
        self.assertEqual(lf.request_paths('library/manifest.json'), ['/library/manifest.json'])

    def test_repeated_headers_are_joined_and_refused_at_build(self):
        rules = [('/*', [('Cache-Control', 'a')]), ('/x', [('Cache-Control', 'b')])]
        self.assertEqual(lf.headers_for(rules, '/x'), {'cache-control': 'a, b'})
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / 'x').write_text('')
            with self.assertRaisesRegex(lf.LaunchFilesError, 'from both'):
                lf.check_single_sources(Path(temporary), rules)

    def test_too_many_rules_or_bad_lines_are_refused(self):
        with self.assertRaisesRegex(lf.LaunchFilesError, 'at most 100'):
            lf.headers_text([(f'/{index}', [('X-A', 'b')]) for index in range(101)])
        with self.assertRaises(lf.LaunchFilesError):
            lf.headers_text([('/', [('X-A', 'b\nc')])])
        with self.assertRaises(lf.LaunchFilesError):
            lf.parse_headers('  Orphan: header\n')

    def test_existing_launch_files_are_never_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / 'robots.txt').write_text('mine')
            with self.assertRaisesRegex(lf.LaunchFilesError, 'already holds robots.txt'):
                lf.write_launch_files(Path(temporary), [])
            self.assertEqual((Path(temporary) / 'robots.txt').read_text(), 'mine')

    def test_two_meta_policies_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            policy = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
            (Path(temporary) / 'a.html').write_text(policy * 2)
            with self.assertRaisesRegex(lf.LaunchFilesError, 'more than one'):
                lf.header_rules(Path(temporary))

    def test_directory_rules_fold_into_a_splat_only_past_the_pages_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            for index in range(lf.MAX_HEADER_RULES):
                (site / f'page{index}.html').write_text('<p>x</p>')
            (site / 'gallery').mkdir()
            (site / 'gallery' / 'index.html').write_text('<p>x</p>')
            patterns = [pattern for pattern, _ in lf.header_rules(site)]
            self.assertIn('/gallery/*', patterns)
            self.assertNotIn('/gallery/index.html', patterns)
            small = Path(temporary) / 'small'
            small.mkdir()
            (small / 'gallery').mkdir()
            (small / 'gallery' / 'index.html').write_text('<p>x</p>')
            self.assertIn('/gallery/index.html', [p for p, _ in lf.header_rules(small)])

    def test_preview_without_palettes_is_neutral_and_deterministic(self):
        clips = [{'id': f'{index:012x}', 'tags': {}} for index in range(3)]
        self.assertEqual(lf.preview_panels(clips), [lf.NEUTRAL] * 4)
        self.assertEqual(lf.share_preview_png(clips), lf.share_preview_png(list(reversed(clips))))

    def test_strictness_check_rejects_a_looser_policy(self):
        meta = "default-src 'none'; script-src 'self'; base-uri 'none'"
        self.assertTrue(at_least_as_strict(meta, meta))
        self.assertTrue(at_least_as_strict(meta + "; frame-ancestors 'self'", meta))
        self.assertFalse(at_least_as_strict("default-src 'none'; script-src 'self' https:; base-uri 'none'", meta))
        self.assertFalse(at_least_as_strict("default-src 'none'; script-src 'self'", meta))
        self.assertFalse(at_least_as_strict("script-src 'self'; base-uri 'none'", meta))
        with self.assertRaises(ValueError):
            parse_csp("default-src 'none'; default-src 'self'")


if __name__ == '__main__':
    unittest.main()
