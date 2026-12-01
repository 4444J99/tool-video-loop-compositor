#!/usr/bin/env python3
"""Capture the README's launch pictures from the running Studio, so they never go stale.

The command builds a small public library from FFmpeg's own generators (nothing personal, nothing
downloaded), stages the Studio exactly as Pages receives it, serves that directory on 127.0.0.1 and
drives it in headless Chromium. Each capture opens ``watch.html`` on the address of one composition (a
seed and the Studio's own ``mix=`` record of family and clips), lets the field play until its layout has
settled, pauses it with the Studio's pause button, shows every panel at the same point of its own clip and
takes one screenshot. The same Studio, clips and browser give the same bytes.

    python3 -m tools.publishing.launch_captures            # rewrite the tracked captures
    python3 -m tools.publishing.launch_captures --output var/work/launch-captures/check

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH), FFmpeg and
ffprobe. Build files go under ``var/work/launch-captures``; only the PNGs are written to ``--output``.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from tools.paths import LAYOUT, REPO_ROOT, WORK_DIR
from simvltanea.browser import silent_launch, stage_studio  # noqa: E402  (tools.paths puts src on the path)
from tools.publishing.stage_library_site import stage_library_site
from tools.verification.verify_library_playback import Unprepared, browser_executable

# The README shows these; evidence/visual-proof/frames is where the repository keeps inspected PNG frames.
CAPTURE_DIR = LAYOUT.path('evidence') / 'visual-proof' / 'frames'
WORK = WORK_DIR / 'launch-captures'
SEED = 7
SETTLE_MS = 60000
STEADY_MS = 3000  # the layout holds still this long before the pause
SETTLE_LIMIT_MS = 150000  # the longest a field may take to start and settle
POINT = 0.4  # how far into its own clip each panel is shown
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'

# (generator, seconds, tone in Hz). Every clip has its own length, so every loop runs on its own period,
# and its own tone, so every panel is heard. Every generator is seeded or seedless, so the bytes repeat, and
# slow, so the Studio's flashing limiter never has to lower the contrast of the picture. The two colours of
# each game of life are close in luminance for the same reason.
GENERATORS = (
    ('mandelbrot=size={w}x{h}:rate=30:start_scale=2.4:end_scale=1.6', 2.0, 220),
    ('gradients=size={w}x{h}:rate=30:seed=3:speed=0.01:c0=#0b6e4f:c1=#f4d35e:c2=#ee964b', 2.3, 247),
    ('life=size={w}x{h}:rate=30:seed=11:ratio=0.2:mold=0:life_color=#c8553d:death_color=#2a6f97', 2.6, 262),
    ('gradients=size={w}x{h}:rate=30:seed=8:speed=0.01:c0=#3d348b:c1=#f7b801:c2=#f35b04:type=radial', 2.9, 294),
    ('mandelbrot=size={w}x{h}:rate=30:start_x=-0.7435669:start_y=0.1314023:start_scale=0.02:end_scale=0.015', 3.2, 330),
    ('gradients=size={w}x{h}:rate=30:seed=13:speed=0.01:c0=#e63946:c1=#a8dadc:c2=#1d3557:type=spiral', 3.5, 349),
    ('gradients=size={w}x{h}:rate=30:seed=21:speed=0.01:c0=#2b2d42:c1=#8d99ae:c2=#ef233c:type=circular', 3.8, 392),
    ('life=size={w}x{h}:rate=30:seed=23:ratio=0.3:mold=0:life_color=#7a9e7e:death_color=#a26769', 4.1, 440),
    ('gradients=size={w}x{h}:rate=30:seed=34:speed=0.01:c0=#6a4c93:c1=#1982c4:c2=#8ac926', 4.4, 494),
    ('mandelbrot=size={w}x{h}:rate=30:start_x=-1.25066:start_y=0.02012:start_scale=0.05:end_scale=0.04', 4.7, 523),
    ('gradients=size={w}x{h}:rate=30:seed=55:speed=0.01:c0=#ffbe0b:c1=#fb5607:c2=#8338ec:type=radial', 5.0, 587),
    ('gradients=size={w}x{h}:rate=30:seed=89:speed=0.01:c0=#003049:c1=#d62828:c2=#fcbf49:type=spiral', 5.3, 659),
)


@dataclass(frozen=True)
class Capture:
    """One picture: a file name, a window, the composition to reach, and what the README says about it."""

    name: str
    width: int
    height: int
    family: str
    loops: tuple[int, ...]
    welcome: bool
    caption: str

    @property
    def panels(self) -> int:
        return len(self.loops)

    @property
    def address(self) -> str:
        """The Studio's own address for this composition: the seed, the family's initial and the clips by number.

        Clip presence filters follow the composition clock, which a paused picture would freeze at a moment
        that depends on how long the page ran, so they are bypassed (``fx=0``); the loops are held
        (``evolve=0``) so no clip is replaced while the field settles.
        """
        mix = self.family[0] + '.'.join(str(index) for index in self.loops)
        return f'/watch.html?seed={SEED}&fx=0&evolve=0&mix={mix}' + ('&welcome=1' if self.welcome else '')


CAPTURES = (
    Capture('launch-first-visit.png', 1280, 720, 'strips', (5, 0, 3, 10), True,
            'A first visit: four loops in strips, the one-sentence card and the flashing notice.'),
    Capture('launch-twelve-strips.png', 1280, 720, 'strips', (8, 6, 2, 0, 3, 7, 1, 10, 9, 5, 4, 11), False,
            'Twelve strips: twelve independent loops, each on its own clock.'),
    Capture('launch-authored-portrait.png', 720, 1280, 'authored', (4, 9, 1, 11, 6), False,
            'Five loops in an authored layout, in a portrait window.'),
)


class CaptureError(RuntimeError):
    """A capture could not be made."""


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise CaptureError(f'{name} must be on PATH to make the launch captures')
    return found


def make_library(folder: Path) -> dict:
    """Generated clips with a tone, named by digest, and their ``simvltanea.public-demo/1`` manifest."""
    raw, library = folder / 'raw', folder / 'library'
    raw.mkdir(parents=True)
    (library / 'clips').mkdir(parents=True)
    clips = []
    for number, (generator, seconds, tone) in enumerate(GENERATORS):
        width, height = (320, 240) if number % 2 == 0 else (240, 320)
        source = raw / f'clip-{number}.mp4'
        subprocess.run([tool('ffmpeg'), '-v', 'error', '-y',
                        '-f', 'lavfi', '-i', generator.format(w=width, h=height),
                        '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000', '-t', f'{seconds:.2f}',
                        '-c:v', 'libx264', '-preset', 'veryfast', '-threads', '1', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest', '-map_metadata', '-1',
                        '-fflags', '+bitexact', '-flags', '+bitexact', '-movflags', '+faststart', str(source)],
                       check=True, timeout=120)
        probe = subprocess.run([tool('ffprobe'), '-v', 'error', '-show_entries', 'format=duration',
                                '-of', 'json', str(source)], check=True, capture_output=True, text=True, timeout=60)
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': round(float(json.loads(probe.stdout)['format']['duration']), 3),
                      'bytes': len(data)})
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return manifest


def build_site(folder: Path) -> Path:
    """The Pages build path on generated clips: library, staged Studio, assembled site."""
    if folder.exists():
        shutil.rmtree(folder)
    make_library(folder)
    stage_studio(folder / 'studio')
    stage_library_site(folder / 'studio', folder / 'library', folder / 'site')
    return folder / 'site'


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def serve(site: Path):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(site)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


# With every loop paused, seek each panel to the same point of its own clip and wait until the browser says
# that frame is presented, so the picture does not depend on how long the page ran.
FREEZE = '''async fraction => {
  const nodes = [...compositionRuntime.nodes.values()];
  const within = (promise, ms, what) => Promise.race([promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(what + ' timed out')), ms))]);
  const seek = (media, time) => {
    const seeked = new Promise(resolve => media.addEventListener('seeked', resolve, {once: true}));
    media.currentTime = time;
    return within(seeked, 20000, 'seek');
  };
  const settled = await Promise.all(nodes.map(async node => {
    const media = node.media;
    media.pause();
    // Every presented frame, from now on: a callback for a frame may arrive before or after its 'seeked'.
    let shown = null, active = true;
    const watch = (now, frame) => { shown = frame.mediaTime; if (active) media.requestVideoFrameCallback(watch); };
    media.requestVideoFrameCallback(watch);
    // The middle of a frame at the same fraction of every clip, so the decoder cannot round to either
    // neighbour. One seek only: the flashing limiter counts every jump of the picture.
    const target = (Math.floor(media.duration * fraction * 30) + 0.5) / 30;
    const frameOf = time => Math.floor(time * 30 + 1e-6);
    const already = frameOf(media.currentTime) === frameOf(target);
    await seek(media, target);
    const started = performance.now();
    // A frame already on screen is not presented again, so it reports no callback.
    while (!(Math.abs(shown - target) <= 1 / 30) && !already && performance.now() - started < 20000) {
      await new Promise(resolve => setTimeout(resolve, 20));
    }
    active = false;
    return (already || Math.abs(shown - target) <= 1 / 30) && media.readyState >= 2 && media.paused;
  }));
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  return settled; }'''

# The page writes its own state into the address and fades its chrome; both settle before the picture.
CHROME_SETTLED = '''welcome => { const studio = document.querySelector('#studio');
  const toast = document.querySelector('#toast');
  const quiet = !toast || !toast.classList.contains('on');
  return quiet && (welcome || studio.classList.contains('idle')); }'''


def ready(page) -> None:
    page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                           'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null && '
                           "SimvltaneaStudio.snapshot().source === 'library' && !SimvltaneaStudio.snapshot().busy",
                           timeout=SETTLE_MS)


def problems_of(page) -> list[str]:
    found: list[str] = []
    page.on('pageerror', lambda error: found.append(f'page error: {error}'))
    page.on('console', lambda message: message.type == 'error' and found.append(f'console error: {message.text}'))
    page.on('response', lambda response: response.status >= 400 and found.append(f'HTTP {response.status}: {response.url}'))
    return found


def new_context(browser, shot: Capture, returning: bool):
    context = browser.new_context(viewport={'width': shot.width, 'height': shot.height}, device_scale_factor=1,
                                  reduced_motion='no-preference', color_scheme='dark', locale='en-GB',
                                  timezone_id='UTC')
    if returning:  # a returning visitor: the first-visit card and the flashing notice were dismissed
        context.add_init_script("try { localStorage.setItem('simvltanea.welcome', 'seen'); "
                                "localStorage.setItem('simvltanea.safety-notice', 'seen'); } catch (e) {}")
    return context


# Pause once the field has settled. While a strips field plays, the Studio's ecology widens and narrows each
# strip by its prominence among its neighbours, and with the loops held (&evolve=0) that territory settles to
# one fixed layout after about half a minute. The pause comes in the same task that sees the layout unchanged
# for STEADY_MS with every panel playing, so nothing moves in between. A click on the pause button (no pointer
# press, no key) leaves the first-visit card up.
PAUSE_WHEN_SETTLED = '''([family, panels, steady, limit]) => new Promise((resolve, reject) => {
  const started = performance.now();
  let layout = null, since = 0;
  const check = () => {
    const s = SimvltaneaStudio.snapshot(), r = compositionRuntime, nodes = [...r.nodes.values()];
    const playing = s.family === family && s.panels === panels && !s.busy && !s.held && r.running &&
      nodes.length === panels && nodes.every(n => !n.busy && n.media && n.media.readyState >= 2 && !n.media.paused);
    const now = performance.now();
    const current = playing ? nodes.map(n => n.box.style.cssText).join('|') : null;
    if (current !== layout) { layout = current; since = now; }
    if (playing && now - since >= steady) {
      document.querySelector('#play').click();
      resolve(Math.round(now - started));
    } else if (now - started > limit) {
      reject(new Error(playing ? 'the layout did not settle' : 'the composition did not start playing'));
    } else {
      requestAnimationFrame(check);
    }
  };
  check();
})'''


def open_shot(browser, origin: str, shot: Capture):
    """A fresh visitor's page on the composition's address: (context, page, problems)."""
    context = new_context(browser, shot, returning=not shot.welcome)
    page = context.new_page()
    page.set_default_timeout(SETTLE_MS)
    problems = problems_of(page)
    page.goto(origin + shot.address)
    return context, page, problems


def finish_shot(page, problems: list[str], shot: Capture) -> bytes:
    """Pause the settled field, freeze every panel on its frame and return the picture."""
    ready(page)
    page.evaluate(PAUSE_WHEN_SETTLED, [shot.family, shot.panels, STEADY_MS, SETTLE_LIMIT_MS])
    page.wait_for_function('() => SimvltaneaStudio.snapshot().paused && !compositionRuntime.running',
                           timeout=SETTLE_MS)
    if not all(page.evaluate(FREEZE, POINT)):
        raise CaptureError(f'{shot.name}: a panel did not settle on its frame')
    if not shot.welcome:
        page.mouse.move(shot.width // 2, shot.height // 2)
    page.wait_for_function(CHROME_SETTLED, arg=shot.welcome, timeout=SETTLE_MS)
    page.wait_for_timeout(1500)  # longer than every CSS transition on the page
    safety = page.evaluate('SimvltaneaStudio.snapshot().safety')
    # A loop's wrap can trip the limiter while the field settles; by the pause it must be back to full.
    if safety and safety['contrast'] != 1:
        raise CaptureError(f'{shot.name}: the flashing limiter has lowered the contrast ({safety}); '
                           'the picture would not be the composition')
    if problems:
        raise CaptureError(f'{shot.name}: ' + '; '.join(problems))
    data = page.screenshot(type='png', animations='disabled', caret='hide')
    check_png(data, shot)
    return data


def make_captures(output: Path, work: Path = WORK) -> list[Path]:
    """Build the site, capture every picture into ``output`` and return their paths.

    The composition comes from its address, not from key presses: each edit is a cut, and the flashing
    limiter counts cuts and lowers the stage's contrast after a burst; which clip an added panel gets also
    depends on what the page has already fetched. All pages open at once, so their fields settle together.
    Nothing is written unless every picture was made.
    """
    from playwright.sync_api import sync_playwright

    site = build_site(work / 'build')
    pictures: dict[str, bytes] = {}
    with serve(site) as origin, sync_playwright() as playwright:
        browser = silent_launch(playwright.chromium, executable_path=browser_executable(), headless=True,
                                args=['--no-sandbox', '--disable-dev-shm-usage', '--font-render-hinting=none',
                                      '--disable-gpu', '--force-color-profile=srgb'])
        try:
            opened = [(shot, *open_shot(browser, origin, shot)) for shot in CAPTURES]
            for shot, _context, page, problems in opened:
                pictures[shot.name] = finish_shot(page, problems, shot)
        finally:
            browser.close()
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for shot in CAPTURES:
        # Write beside the target and rename, so a reader never sees half a picture.
        with tempfile.NamedTemporaryFile(dir=output, suffix='.png', delete=False) as handle:
            handle.write(pictures[shot.name])
            temporary = Path(handle.name)
        temporary.replace(output / shot.name)
        written.append(output / shot.name)
    return written


def png_size(data: bytes) -> tuple[int, int]:
    if not data.startswith(PNG_SIGNATURE) or data[12:16] != b'IHDR':
        raise CaptureError('not a PNG')
    return int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')


def check_png(data: bytes, shot: Capture) -> None:
    if png_size(data) != (shot.width, shot.height):
        raise CaptureError(f'{shot.name}: expected {shot.width}x{shot.height}, got {png_size(data)}')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, default=CAPTURE_DIR,
                        help=f'directory for the PNGs (default: {CAPTURE_DIR.relative_to(REPO_ROOT)})')
    args = parser.parse_args(argv)
    try:
        for path in make_captures(args.output):
            print(f'{path}  {path.stat().st_size} bytes  sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:16]}')
    except (CaptureError, Unprepared, subprocess.CalledProcessError, OSError) as error:
        print(f'launch captures: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
