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

from tools.paths import LAYOUT, WORK_DIR
from tools.publishing.build_studio_site import assemble_release
from tools.publishing.launch_captures import (CaptureError, make_library, png_size,
                                               serve)
from tools.verification.verify_library_playback import Unprepared, browser_executable
import simvltanea.browser as browser_package
from simvltanea.browser import ARCHIVED_ITERATIONS, EARLY_ITERATIONS, silent_launch

OUTPUT = LAYOUT.path('evidence') / 'visual-proof' / 'versions'
ALT_FILE = Path(browser_package.__file__).resolve().parent / 'version_still_alt.json'  # packaged with the browser
WORK = WORK_DIR / 'version-stills'
WIDTH, HEIGHT = 480, 270
MAX_BYTES = 40_000

# The reviewed alt text is kept only in the packaged JSON file, which the site renders from; edit it there.
ALT_TEXT = json.loads(ALT_FILE.read_text(encoding='utf-8'))
PALETTE = 64  # colours per still: keeps twelve stills near 200 KB in all, a deterministic median-cut palette

# The Lab keeps animating its own strips on timers the page does not expose, so its three stills match in layout
# but not byte for byte from one run to the next; every other still is byte-identical when the command is rerun.
NOT_REPRODUCIBLE = {'modular-lab', 'modular-preload', 'modular-integrated'}
# Seamed slices and Spatial audio share one visible plan (they differ in sound, which a still cannot show), so
# Spatial audio is photographed at a different fixed instant: every still is its own capture, never a copy.
SEEK_SECONDS = {'spatial-audio': 0.4}


SEED_SCRIPT = ("(() => { let a = __SEED__; const next = () => { a = (a + 0x6d2b79f5) | 0; "
               "let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; "
               "return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; Math.random = next; "
               "if (self.crypto) self.crypto.getRandomValues = (view) => { "
               "for (let i = 0; i < view.length; i++) view[i] = Math.floor(next() * 4294967296); return view; }; })();")


# A version whose first seed lands on a one- or two-panel arrangement is given the next seed: the stills show
# several loops together.
SEED_SALT = {'studio-library': 1}


def seed_script(slug: str) -> str:
    """The seeding script for one replay: a fixed seed derived from its slug, so reruns match and versions differ."""
    seed = int.from_bytes(hashlib.sha256(f'{slug}:{SEED_SALT.get(slug, 0)}'.encode()).digest()[:4], 'big')
    return SEED_SCRIPT.replace('__SEED__', hex(seed))


def palette_png(data: bytes) -> bytes:
    """Re-encode a screenshot as a 64-colour optimised PNG; the same pixels always give the same bytes."""
    from PIL import Image
    import io
    picture = Image.open(io.BytesIO(data)).convert('RGB')
    out = io.BytesIO()
    picture.quantize(PALETTE, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(
        out, 'PNG', optimize=True)
    return out.getvalue()


def records() -> tuple[dict, ...]:
    return (*EARLY_ITERATIONS, *ARCHIVED_ITERATIONS)


def build_site(folder: Path, library: Path | None = None) -> Path:
    """The assembled site; ``library`` (a checked manifest + clips folder) stands in for the generated one."""
    if folder.exists():
        shutil.rmtree(folder)
    if library is None:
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
        # The archived interfaces open on a setup screen; loading the files does not start playback, so press the
        # interface's own start control (when it has one) and wait for the videos themselves, never for a status line.
        page.wait_for_function(
            "() => { const d=document.querySelector('#original')?.contentDocument; if (!d) return false; "
            "const v=[...d.querySelectorAll('video')]; "
            "if (v.length < 3) { const s=d.querySelector('#start'); if (s && !s.disabled) s.click(); return false; } "
            "return v.every(x => x.readyState >= 2); }", polling=250, timeout=60000)
    # A fixed box makes every recorded PNG's dimensions explicit. Hiding the wrapper
    # makes an archived still the preserved interface alone.
    page.add_style_tag(content=(
        'html,body{margin:0!important;width:480px!important;height:270px!important;overflow:hidden!important}'
        '#stage,#original{position:fixed!important;inset:0!important;width:480px!important;height:270px!important;'
        'max-width:none!important;aspect-ratio:auto!important;margin:0!important;border:0!important}'
        'body>header,body>main>header,#status,.intro,.transport,.hint,details{display:none!important}'))
    page.evaluate("""(seek) => {
      const docs=[document,document.querySelector('#original')?.contentDocument].filter(Boolean);
      for(const d of docs) for(const v of d.querySelectorAll('video')) {
        v.pause(); if(Number.isFinite(v.duration)&&v.duration>0) v.currentTime=Math.min(seek,v.duration/2);
      }
    }""", SEEK_SECONDS.get(slug, 1))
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
                # The preserved Studios and Labs shuffle clips with Math.random and crypto.getRandomValues; a seed fixed per version (in every frame)
                # makes the same clips land in the same places on every run without editing any preserved page.
                page.add_init_script(seed_script(item['slug']))
                page.goto(f"{origin}/iterations/{item['slug']}/")
                target = _freeze(page, item['slug'])
                data = palette_png(target.screenshot(type='png', animations='disabled', caret='hide'))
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
    return written


def verify_reproduction(first: Path, second: Path) -> None:
    """Fail when either real capture set is incomplete or a reproducible still changed."""
    for item in records():
        slug = item['slug']
        left = first / f'{slug}.png'
        right = second / f'{slug}.png'
        if not left.is_file() or not right.is_file():
            raise CaptureError(f'{slug}: reproduction capture is missing')
        if slug not in NOT_REPRODUCIBLE and left.read_bytes() != right.read_bytes():
            raise CaptureError(f'{slug}: captures are not byte-identical')


def _publish_stills(source: Path, output: Path) -> list[Path]:
    """Publish a completed temporary capture set without exposing partial files."""
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for item in records():
        destination = output / f"{item['slug']}.png"
        with tempfile.NamedTemporaryFile(dir=output, suffix='.png', delete=False) as handle:
            handle.write((source / destination.name).read_bytes())
            temporary = Path(handle.name)
        temporary.replace(destination)
        written.append(destination)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--verify', action='store_true',
                        help='capture twice and require every reproducible still to be byte-identical')
    args = parser.parse_args(argv)
    try:
        if args.verify:
            with tempfile.TemporaryDirectory(prefix='version-stills-verify-') as folder:
                root = Path(folder)
                first, second = root / 'first', root / 'second'
                make_stills(first, WORK / 'verify-first')
                make_stills(second, WORK / 'verify-second')
                verify_reproduction(first, second)
                paths = _publish_stills(first, args.output)
        else:
            paths = make_stills(args.output)
        for path in paths:
            print(f'{path}  {path.stat().st_size} bytes  sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:16]}')
    except (CaptureError, Unprepared, OSError) as error:
        print(f'version stills: {error}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
