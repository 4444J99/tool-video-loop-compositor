#!/usr/bin/env python3
"""Run the device check page (``check.html``) headless over fixture clips and print its receipt (issue 231).

The page is meant for a physical iPhone; this runner proves the page itself in a silent headless browser.
It builds a staged Studio over synthetic fixture clips (``verify_library_playback``'s sixteen-colour test
patterns, each with its own sine tone; no personal media), writes the site's ``build.json`` with this
checkout's commit, serves it on 127.0.0.1, opens ``check.html``, taps the playing picture once inside the
embedded Studio, turns the viewport to landscape and back while the run lasts, and waits for the page to
finish. ``--broken`` replaces one of the four clips with bytes no browser can decode, the negative control:
the receipt then fails and names that clip.

Several sites can run at once in one browser (``run_pages``), so a passing and a failing run share the
same minute. The browser is launched through ``silent_launch``: nothing is played on the host.

Run:   python3 -m tools.verification.run_device_check [--engine chromium|webkit] [--broken] [--output PATH]
Exit:  0 the receipt passed, 1 it failed, 2 the site or browser could not be prepared.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from simvltanea.browser import silent_launch, stage_studio
from tools.paths import PROOFS_DIR, require_in_var
from tools.publishing.build_studio_site import BUILD_RECORD, build_record, source_commit
from tools.publishing.stage_library_site import stage_library_site
from tools.verification.verify_library_playback import Unprepared, browser_executable, build_fixture_library

FIXTURE_ROOT = PROOFS_DIR / 'device-check'
FIXTURE_CLIPS = 6
RUN_SECONDS = 60
TURN_AT = (15, 30)           # seconds into the run: to landscape, then back to portrait
PORTRAIT = {'width': 390, 'height': 844}
LANDSCAPE = {'width': 844, 'height': 390}
# Not a video: an MP4 type box followed by bytes no decoder accepts.
UNDECODABLE = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + bytes(range(256)) * 64
EXIT_FAILED, EXIT_UNPREPARED = 1, 2


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def break_clip(library: Path, manifest: dict) -> str:
    """Replace one clip the page plays with undecodable bytes, keeping the manifest's size and hash checks true.

    ``?mix=s0.1.2.3`` plays the four lowest clip ids (the Studio orders a library by id), so the
    replacement's bytes are chosen, deterministically, to give an id that is still among those four."""
    clips = sorted(manifest['clips'], key=lambda clip: clip['id'])
    clip, fourth = clips[0], clips[4]['id']
    for counter in range(1 << 16):
        data = UNDECODABLE + counter.to_bytes(2, 'big')
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        if clip_id < fourth:
            break
    (library / clip['file']).unlink()
    clip.update(id=clip_id, file=f'clips/{clip_id}.mp4', bytes=len(data))
    (library / clip['file']).write_bytes(data)
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return clip_id


def build_fixture_site(root: Path = FIXTURE_ROOT, *, broken: bool = False, commit: str | None = None) -> Path:
    """A fresh staged Studio with fixture clips and ``build.json``; returns the site directory.

    With ``broken`` one of the four clips the page plays cannot be decoded."""
    root = require_in_var(root, 'fixture root')
    for name in ('library', 'studio', 'site'):
        shutil.rmtree(root / name, ignore_errors=True)
    manifest = build_fixture_library(root / 'library', FIXTURE_CLIPS)
    if broken:
        break_clip(root / 'library', manifest)
    stage_studio(root / 'studio')
    stage_library_site(root / 'studio', root / 'library', root / 'site')
    (root / 'site' / BUILD_RECORD).write_bytes(build_record(commit or source_commit()))
    return root / 'site'


def _executable(engine: str) -> str | None:
    if engine == 'chromium':
        return browser_executable()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        path = playwright.webkit.executable_path
    if not path or not Path(path).is_file():
        raise Unprepared("Playwright's WebKit is not installed (python3 -m playwright install webkit)")
    return None


def run_pages(sites: list[Path], engine: str = 'chromium', timeout_s: float = RUN_SECONDS + 90) -> list[dict]:
    """Run ``check.html`` on every site at once; returns, per site, the receipt text, receipt and requests."""
    executable = _executable(engine)
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright
    servers = []
    for site in sites:
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                 functools.partial(_Quiet, directory=str(Path(site).resolve())))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
    try:
        with sync_playwright() as playwright:
            launcher = getattr(playwright, engine)
            options = {'headless': True}
            if engine == 'chromium':
                options.update(executable_path=executable, args=['--no-sandbox', '--disable-dev-shm-usage'])
            browser = silent_launch(launcher, **options)
            try:
                runs = []
                for server in servers:
                    context = browser.new_context(viewport=PORTRAIT)
                    page = context.new_page()
                    run = {'context': context, 'page': page, 'requests': [], 'problems': [],
                           'origin': f'http://127.0.0.1:{server.server_port}'}
                    page.on('request', lambda request, run=run: run['requests'].append(request.url))
                    page.on('pageerror', lambda error, run=run: run['problems'].append(str(error)))
                    page.goto(f"{run['origin']}/check.html")
                    runs.append(run)
                try:
                    for run in runs:
                        run['page'].wait_for_function("() => SimvltaneaDeviceCheck.state.phase === 'ready'",
                                                      timeout=60000)
                    for run in runs:
                        # One tap on the playing picture, inside the Studio's own document.
                        box = run['page'].locator('#check-frame').bounding_box()
                        run['page'].mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                    started = time.monotonic()
                    for at, size in zip(TURN_AT, (LANDSCAPE, PORTRAIT)):
                        time.sleep(max(0.0, started + at - time.monotonic()))
                        for run in runs:
                            run['page'].set_viewport_size(size)
                    for run in runs:
                        left = max(1.0, started + timeout_s - time.monotonic())
                        run['page'].wait_for_function("() => SimvltaneaDeviceCheck.state.phase === 'done'",
                                                      timeout=left * 1000)
                except PlaywrightTimeout as error:
                    raise Unprepared(f'the check page did not finish: {error}') from None
                results = []
                for run in runs:
                    text = run['page'].evaluate('() => SimvltaneaDeviceCheck.state.text')
                    shown = run['page'].locator('#check-receipt').text_content()
                    items = run['page'].evaluate('''() => [...document.querySelectorAll('#check-results li')]
                      .map(li => ({item: li.dataset.item, passed: li.dataset.passed === 'true', text: li.textContent}))''')
                    results.append({'text': text, 'shown': shown, 'receipt': json.loads(text), 'items': items,
                                    'requests': list(run['requests']), 'origin': run['origin'],
                                    'problems': list(run['problems'])})
                    run['context'].close()
                return results
            finally:
                browser.close()
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    parser.add_argument('--broken', action='store_true', help='make one of the four clips undecodable')
    parser.add_argument('--output', type=Path, help='also write the receipt to this file')
    args = parser.parse_args(argv)
    try:
        site = build_fixture_site(FIXTURE_ROOT / ('broken' if args.broken else 'fixture'), broken=args.broken)
        [result] = run_pages([site], args.engine)
    except Unprepared as error:
        print(f'not checked: {error}.', file=sys.stderr)
        return EXIT_UNPREPARED
    except subprocess.SubprocessError as error:
        print(f'not checked: {type(error).__name__} while building the fixture clips.', file=sys.stderr)
        return EXIT_UNPREPARED
    if args.output:
        args.output.write_text(result['text'] + '\n', encoding='utf-8')
    print(result['text'])
    for item in result['receipt']['results']:
        print(f"{'PASS' if item['passed'] else 'FAIL'} {item['item']}: {item['words']}", file=sys.stderr)
    return 0 if result['receipt']['passed'] else EXIT_FAILED


if __name__ == '__main__':
    sys.exit(main())
