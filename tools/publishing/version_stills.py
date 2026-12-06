#!/usr/bin/env python3
"""Make deterministic, media-safe stills for the twelve locally built version replays.

The command uses the same FFmpeg-generator library as ``launch_captures``, builds the
complete staged site, and photographs only each replay's player (never its wrapper or
browser chrome).  Media is stopped and sought to a fixed instant before capture.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from tools.paths import LAYOUT, REPO_ROOT, WORK_DIR
from tools.publishing.build_studio_site import assemble_release
from tools.publishing.launch_captures import (CaptureError, make_library, serve)
from tools.verification.verify_library_playback import Unprepared, browser_executable
from simvltanea.browser import ARCHIVED_ITERATIONS, EARLY_ITERATIONS, silent_launch

OUTPUT = LAYOUT.path('evidence') / 'visual-proof' / 'versions'
ALT_FILE = REPO_ROOT / 'src' / 'simvltanea' / 'browser' / 'version_still_alt.json'  # packaged with the browser
WORK = WORK_DIR / 'version-stills'
CAPTURE_WIDTH, CAPTURE_HEIGHT = 480, 270
WIDTH, HEIGHT = 104, 59
MAX_BYTES = 4_000

# The packaged JSON is the single reviewed source for card text.  Each check phrase
# is copied verbatim from the corresponding catalog description.
DESCRIPTION_PHRASE = {
    'authored-loops': 'independent loops',
    'seamed-slices': 'cropped windows',
    'spatial-audio': 'synchronized soundtrack',
    'viewport-composition': 'assigned panels',
    'studio-authored': 'authored portrait and landscape arrangements',
    'studio-strips': 'strips interface',
    'studio-instant': 'minimal, immediate-play interface',
    'studio-library': 'published clip library',
    'modular-lab': 'rack of controls',
    'modular-continuous': 'continuous-playback foundation',
    'modular-preload': 'prepares a new video',
    'modular-integrated': 'integrated',
}


def alt_text() -> dict[str, str]:
    return json.loads(ALT_FILE.read_text(encoding='utf-8'))


VARIABLE_CAPTURE_SLUGS = frozenset({
    'studio-instant', 'studio-library', 'modular-lab', 'modular-continuous',
    'modular-preload', 'modular-integrated',
})


def verify_reproduction(first: Path, second: Path) -> None:
    """Reject rerun differences outside the documented archived-interface boundary."""
    changed = {item['slug'] for item in records()
               if (first / f"{item['slug']}.webp").read_bytes() !=
                  (second / f"{item['slug']}.webp").read_bytes()}
    unexpected = changed - VARIABLE_CAPTURE_SLUGS
    if unexpected:
        raise CaptureError('unexpected non-reproducible stills: ' + ', '.join(sorted(unexpected)))


def records() -> tuple[dict, ...]:
    return (*EARLY_ITERATIONS, *ARCHIVED_ITERATIONS)


def build_site(folder: Path) -> Path:
    if folder.exists():
        shutil.rmtree(folder)
    library = folder / 'library-source'
    make_library(folder / 'generated')
    shutil.move(str(folder / 'generated' / 'library'), library)
    release = folder / 'site'
    assemble_release(release, library, '0' * 40)
    return release


def _freeze(page, slug: str):
    """Return the player locator after current public media is visible and fixed."""
    if slug in {item['slug'] for item in EARLY_ITERATIONS}:
        target = page.locator('#stage')
        page.wait_for_function("() => document.querySelectorAll('#stage video').length === 3 && "
                               "[...document.querySelectorAll('#stage video')].every(v => v.readyState >= 2)",
                               timeout=60000)
    else:
        frame = page.locator('#original')
        target = frame
        if slug in {'studio-authored', 'studio-strips'}:
            page.wait_for_function("() => document.querySelector('#status')?.textContent.includes('loaded')", timeout=60000)
            start = page.frame_locator('#original').locator('#start')
            start.wait_for(state='visible', timeout=60000)
            start.click()
        else:
            page.wait_for_function("() => document.querySelector('#original')?.contentDocument?.querySelectorAll('video').length >= 3 || document.querySelector('#status')?.textContent.includes('loaded')", timeout=60000)
        page.wait_for_function("() => { const d=document.querySelector('#original')?.contentDocument; "
                               "return d && [...d.querySelectorAll('video')].filter(v => "
                               "v.offsetWidth && v.offsetHeight && v.readyState >= 2).length >= 3; }", timeout=60000)
    # A fixed box makes every source capture's dimensions explicit. Hiding the wrapper
    # makes an archived still the preserved interface alone.
    page.add_style_tag(content=(
        f'html,body{{margin:0!important;width:{CAPTURE_WIDTH}px!important;height:{CAPTURE_HEIGHT}px!important;overflow:hidden!important}}'
        f'#stage,#original{{position:fixed!important;inset:0!important;width:{CAPTURE_WIDTH}px!important;height:{CAPTURE_HEIGHT}px!important;'
        'max-width:none!important;aspect-ratio:auto!important;margin:0!important;border:0!important}'
        'body>header,body>main>header,#status,.intro,.transport,.hint,details{display:none!important}'))
    instant = 1.5 if slug == 'spatial-audio' else 1
    page.evaluate("""instant => {
      const docs=[document,document.querySelector('#original')?.contentDocument].filter(Boolean);
      for(const d of docs) for(let timer=1;timer<10000;timer++) { d.defaultView.clearTimeout(timer); d.defaultView.clearInterval(timer); }
      for(const d of docs) for(const v of d.querySelectorAll('video')) {
        v.pause(); if(Number.isFinite(v.duration)&&v.duration>0) v.currentTime=Math.min(instant,v.duration/2);
      }
    }""", instant)
    page.wait_for_timeout(500)
    return target


def _webp(png: bytes, work: Path) -> bytes:
    """Downscale a capture through FFmpeg's deterministic still-image encoder."""
    source, destination = work / 'capture.png', work / 'capture.webp'
    work.mkdir(parents=True, exist_ok=True)
    source.write_bytes(png)
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', str(source), '-vf',
                    f'scale={WIDTH}:{HEIGHT}:flags=lanczos', '-frames:v', '1', '-c:v',
                    'libwebp', '-quality', '42', '-compression_level', '6', str(destination)],
                   check=True)
    return destination.read_bytes()


def make_stills(output: Path, work: Path = WORK) -> list[Path]:
    """Build and capture all replay players, committing output only after all succeed."""
    from playwright.sync_api import sync_playwright

    site = build_site(work / 'build')
    pictures: dict[str, bytes] = {}
    with serve(site) as origin, sync_playwright() as playwright:
        browser = silent_launch(playwright.chromium, executable_path=browser_executable(), headless=True,
                                args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
                                      '--font-render-hinting=none', '--force-color-profile=srgb'])
        try:
            for item in records():
                page = browser.new_page(viewport={'width': CAPTURE_WIDTH, 'height': CAPTURE_HEIGHT}, device_scale_factor=1,
                                        locale='en-GB', timezone_id='UTC', color_scheme='dark')
                page.goto(f"{origin}/iterations/{item['slug']}/")
                target = _freeze(page, item['slug'])
                png = target.screenshot(type='png', animations='disabled', caret='hide')
                data = _webp(png, work / 'encode' / item['slug'])
                if len(data) > MAX_BYTES:
                    raise CaptureError(f"{item['slug']}: {len(data)} bytes exceeds {MAX_BYTES}")
                pictures[item['slug']] = data
                page.close()
        finally:
            browser.close()
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for item in records():
        destination = output / f"{item['slug']}.webp"
        with tempfile.NamedTemporaryFile(dir=output, suffix='.webp', delete=False) as handle:
            handle.write(pictures[item['slug']]); temporary = Path(handle.name)
        temporary.replace(destination); written.append(destination)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    try:
        for path in make_stills(args.output):
            print(f'{path}  {path.stat().st_size} bytes  sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:16]}')
    except (CaptureError, Unprepared, OSError) as error:
        print(f'version stills: {error}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
