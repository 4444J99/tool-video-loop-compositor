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
import tempfile
from pathlib import Path

from tools.paths import LAYOUT, REPO_ROOT, WORK_DIR
from tools.publishing.build_studio_site import assemble_release
from tools.publishing.launch_captures import (CaptureError, make_library, png_size,
                                               serve)
from tools.verification.verify_library_playback import Unprepared, browser_executable
from simvltanea.browser import ARCHIVED_ITERATIONS, EARLY_ITERATIONS, silent_launch

OUTPUT = LAYOUT.path('evidence') / 'visual-proof' / 'versions'
ALT_FILE = REPO_ROOT / 'src' / 'simvltanea' / 'browser' / 'version_still_alt.json'  # packaged with the browser
WORK = WORK_DIR / 'version-stills'
WIDTH, HEIGHT = 480, 270
MAX_BYTES = 180_000

# These sentences describe the fixed replay plans/current public-library adaptation,
# not unavailable historical media.  The distinguishing phrase in each sentence is
# also present in that replay's catalog description.
ALT_TEXT = {
    'authored-loops': 'Several independent video loops appear side by side in the authored landscape layout.',
    'seamed-slices': 'Several cropped video loops appear as side-by-side seamed slices.',
    'spatial-audio': 'Several synchronized video loops appear side by side in the spatial-audio replay.',
    'viewport-composition': 'Several video loops appear side by side in their assigned viewport panels.',
    'studio-authored': 'Several public-library loops appear in the authored Studio layout.',
    'studio-strips': 'Several public-library loops appear as full-bleed vertical strips.',
    'studio-instant': 'Several public-library loops appear in the minimal immediate-play Studio.',
    'studio-library': 'Several public-library loops appear side by side in the library Studio.',
    'modular-lab': 'Several public-library loops appear in the modular Lab instrument.',
    'modular-continuous': 'Several public-library loops appear in the Lab continuous-playback layout.',
    'modular-preload': 'Several public-library loops appear in the Lab prepared-successor layout.',
    'modular-integrated': 'Several public-library loops appear in the integrated modular Lab layout.',
}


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
        page.wait_for_function("() => { const f=document.querySelector('#original'); const d=f?.contentDocument; "
                               "return d && (d.querySelectorAll('video').length >= 3 || "
                               "document.querySelector('#status')?.textContent.includes('loaded')); }", timeout=60000)
    # A fixed box makes every recorded PNG's dimensions explicit. Hiding the wrapper
    # makes an archived still the preserved interface alone.
    page.add_style_tag(content=(
        'html,body{margin:0!important;width:480px!important;height:270px!important;overflow:hidden!important}'
        '#stage,#original{position:fixed!important;inset:0!important;width:480px!important;height:270px!important;'
        'max-width:none!important;aspect-ratio:auto!important;margin:0!important;border:0!important}'
        'body>header,body>main>header,#status,.intro,.transport,.hint,details{display:none!important}'))
    page.evaluate("""() => {
      const docs=[document,document.querySelector('#original')?.contentDocument].filter(Boolean);
      for(const d of docs) for(const v of d.querySelectorAll('video')) {
        v.pause(); if(Number.isFinite(v.duration)&&v.duration>0) v.currentTime=Math.min(1,v.duration/2);
      }
    }""")
    page.wait_for_timeout(1200)
    return target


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
                page = browser.new_page(viewport={'width': WIDTH, 'height': HEIGHT}, device_scale_factor=1,
                                        locale='en-GB', timezone_id='UTC', color_scheme='dark')
                page.goto(f"{origin}/iterations/{item['slug']}/")
                target = _freeze(page, item['slug'])
                data = target.screenshot(type='png', animations='disabled', caret='hide')
                if png_size(data) != (WIDTH, HEIGHT):
                    raise CaptureError(f"{item['slug']}: expected {WIDTH}x{HEIGHT}, got {png_size(data)}")
                if len(data) > MAX_BYTES:
                    raise CaptureError(f"{item['slug']}: {len(data)} bytes exceeds {MAX_BYTES}")
                pictures[item['slug']] = data
                page.close()
        finally:
            browser.close()
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for item in records():
        destination = output / f"{item['slug']}.png"
        with tempfile.NamedTemporaryFile(dir=output, suffix='.png', delete=False) as handle:
            handle.write(pictures[item['slug']]); temporary = Path(handle.name)
        temporary.replace(destination); written.append(destination)
    ALT_FILE.write_text(json.dumps(ALT_TEXT, indent=2, ensure_ascii=False, sort_keys=True) + '\n')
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
