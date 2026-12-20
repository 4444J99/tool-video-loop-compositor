#!/usr/bin/env python3
"""Record 8 s clips of the version replays, with sound for the versions that have audio.

The command builds the staged site from the same FFmpeg-generator library as ``launch_captures``, plays each
replay in headless Chromium (its own profile, nothing on any screen) and photographs the page for 8 s. The browser stays
silent (``silent_launch``), so capture makes no sound on the machine. A version whose catalog record says its
sound is not ``silent`` (Spatial audio and Viewport composition) then gets the generated library's own audio
muxed into its clip: the first three library clips' tracks, mixed. Every clip is H.264 yuv420p, 8 s; an audio
clip also carries one AAC track. No owner footage is read.

The two preserved workspaces (``panel-workspace`` and ``parallel-workspace``) are not replays: they are
recorded by opening each one's published pages.dev deployment read-only, answering its ``/library/`` requests
from ``--library`` and loading three of the library's clips, about ``CLIP_SECONDS`` seconds each, onto its
panels through the page's own file input. They need ``--library`` and network access to the deployments, and
are silent like every ``unrecorded`` version. Naming them (or running every version with ``--library``)
records them; a replay-only run without ``--library`` leaves them out as before.

    python3 -m tools.publishing.version_clips                       # every replay
    python3 -m tools.publishing.version_clips spatial-audio         # named versions
    python3 -m tools.publishing.version_clips panel-workspace --library path/to/library
    python3 -m tools.publishing.version_clips panel-workspace --library path/to/library --workspace-sound   # mixed source sound
    python3 -m tools.publishing.version_clips --output var/work/version-clips/check
    python3 -m tools.publishing.version_clips --library path/to/library     # the replays play, and sound comes from, that folder

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH), FFmpeg and ffprobe.
Output goes to the ignored ``var/work/version-clips`` by default.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from tools.paths import WORK_DIR
from tools.publishing import clip_sound, freeze_check
from tools.publishing.iteration_replays import _select_clips
from tools.publishing.post_kit_allowlist import AllowlistError, load_allowlist
from tools.publishing.stage_library_site import check_library
from tools.publishing.launch_captures import CaptureError, serve
from tools.publishing.version_stills import build_site, records, seed_script
from tools.verification.verify_library_playback import Unprepared, browser_executable
from simvltanea.browser import DEPLOYED_ITERATIONS, EARLY_ITERATIONS, SOUND_BY_KIND, silent_launch

OUTPUT_DIR = WORK_DIR / 'version-clips'
WORK = WORK_DIR / 'version-clips-build'
SECONDS = 8
FPS = 24
SIZE = (960, 540)
AUDIO_CLIPS = 3
SILENT = ('silent', 'unrecorded')
FRAME_CSS = (
    'html,body{margin:0!important;width:%dpx!important;height:%dpx!important;overflow:hidden!important}'
    '#stage,#original{position:fixed!important;inset:0!important;width:%dpx!important;height:%dpx!important;'
    'max-width:none!important;aspect-ratio:auto!important;margin:0!important;border:0!important}'
    'body>header,body>main>header,#status,#replay-status,.intro,.transport,.hint,details{display:none!important}'
    # The portrait view is a 9:16 player centred in the frame (the replay chooses its layout from the player's shape).
    '#stage.portrait{inset:0 auto 0 calc(50%% - %dpx)!important;width:%dpx!important}')
PORTRAIT_WIDTH = SIZE[1] * 9 // 16
# What each version's clip shows beyond playing: (second, operation) pairs run on the replay's own controls, so the
# 8 s clip holds the behaviour that sets that version apart. Operations: ``portrait`` / ``landscape`` press the
# orientation button, ``pause`` / ``resume`` press the transport. A version that has no operation is held as it opens.
CAPTURE_SCRIPTS = {
    # Independent clocks that keep their places when the screen turns: turn to portrait, then back.
    'authored-loops': ((2.5, 'portrait'), (5.5, 'landscape')),
    # Cropped windows and feathered joins are visible from the first frame: hold the landscape field.
    'seamed-slices': (),
    # The first renderer with its own pause and resume: turn to portrait, stop all loops at 4 s, and let them go on
    # from where they stopped at 6 s (the sound itself is the soundtrack muxed into the clip).
    'spatial-audio': ((1.5, 'portrait'), (4.0, 'pause'), (6.0, 'resume')),
    # Per-source viewports: turn to portrait at 4 s so the viewports are seen reframed.
    'viewport-composition': ((4.0, 'portrait'),),
}
OPERATIONS = {
    'portrait': "() => { const b=document.querySelector('#orientation'); if (!b.matches('[aria-pressed=true]')) b.click(); }",
    'landscape': "() => { const b=document.querySelector('#orientation'); if (b.matches('[aria-pressed=true]')) b.click(); }",
    'pause': "() => document.querySelector('#pause').click()",
    'resume': "() => document.querySelector('#play').click()",
}

# The preserved external deployments this tool can record: the two editing workspaces, which take three
# local clips on their panels through the page's own file input. The other deployments keep start flows the
# capture does not drive, so naming one is an error rather than a silent skip.
DEPLOYED = {item['slug']: item for item in DEPLOYED_ITERATIONS}
PANEL_DEPLOYMENTS = ('panel-workspace', 'parallel-workspace')
DEPLOYMENT_URLS = {slug: DEPLOYED[slug]['url'] for slug in PANEL_DEPLOYMENTS}
# Each panel's clip is looped to about this many seconds, far past the SECONDS capture, so no clip ends,
# fades or wraps inside the recording the way the short transport loops did.
CLIP_SECONDS = 40
CLIP_SIZE = '640:360'  # panels are a few hundred pixels wide in the 960x540 frame; this is ample

# The workspaces draw their clips to a canvas: the engine's own video elements are never in the DOM, so
# "is it playing" is read from the page's engine snapshot when it exposes one, with a DOM video count as
# the fallback for a page that does attach them.
WORKSPACE_STATE = """() => {
  const videos = [...document.querySelectorAll('video')]
    .filter(v => v.readyState >= 2 && !v.paused).length;
  const e = window.SimvltaneaLabUI && window.SimvltaneaLabUI.engine;
  if (e && e.snapshot) {
    const s = e.snapshot();
    return {playing: !!s.playing, active: s.clips.filter(c => c.active).length, videos};
  }
  return {playing: videos > 0, active: videos, videos};
}"""
KICK = ("() => { for (const v of document.querySelectorAll('video')) "
        "if (v.paused) v.play().catch(() => {}); }")


def pauses(script, slack: float = 0.5) -> tuple[tuple[float, float], ...]:
    """The intervals a capture script stands still on purpose: each ``pause`` until the next ``resume`` (or the end),
    widened by ``slack`` seconds for the press and the first moving frame."""
    found, began = [], None
    for second, name in script:
        if name == 'pause' and began is None:
            began = second
        elif name == 'resume' and began is not None:
            found.append((began - slack, second + slack))
            began = None
    if began is not None:
        found.append((began - slack, float(SECONDS)))
    return tuple(found)


def has_sound(record: dict) -> bool:
    """A version has audio unless its catalog sound is ``silent``; a record that names none takes its kind's default
    (``SOUND_BY_KIND``), exactly as ``build_iterations`` resolves it."""
    return (record.get('sound') or SOUND_BY_KIND[record['kind']]) not in SILENT


def clip_name(slug: str) -> str:
    return f'{slug}.mp4'


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise CaptureError(f'{name} must be on PATH to record the version clips')
    return found


def run(command: list[str]) -> None:
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        raise CaptureError(f'{Path(command[0]).name} failed with exit status {done.returncode}:\n'
                           + '\n'.join(done.stderr.strip().splitlines()[-12:]))


def library_audio(site: Path) -> list[Path]:
    """The generated library's first clips, the audio the sound versions carry."""
    manifest = None
    for candidate in sorted(site.rglob('manifest.json')):
        data = json.loads(candidate.read_text(encoding='utf-8'))
        if isinstance(data, dict) and data.get('schema') == 'simvltanea.public-demo/1':
            manifest = candidate
            break
    if manifest is None:
        raise CaptureError('the staged site holds no public-demo manifest to take sound from')
    files = [manifest.parent / clip['file'] for clip in json.loads(manifest.read_text(encoding='utf-8'))['clips']]
    files = [path for path in files if path.is_file()][:AUDIO_CLIPS]
    if len(files) < AUDIO_CLIPS:
        raise CaptureError('the staged library has too few clips to mix the sound')
    return files


ARCHIVED_SECONDS = (1, 15)  # the archived interfaces load the first three manifest clips whose length lies in this range


def chosen_audio(library: Path, archived: bool = False,
                 allowlist: dict[str, str] | None = None) -> list[Path]:
    """The sound of a chosen library: the three clips the replays show, those of them with a track.

    The early replays show ``iteration_replays._select_clips``' three; the archived interfaces load the first three
    manifest clips of ``ARCHIVED_SECONDS``. Either way the replays wait for ``AUDIO_CLIPS`` videos, so a library
    that cannot supply them is refused here, before any browser work. A library whose chosen clips are all silent
    returns an empty list; only a version that has sound then refuses it.

    When ``allowlist`` is given, every clip the replays would show (and so whose sound is used) must have its id on
    the checked-in allowlist; otherwise the library is refused, since the replays build from the whole library."""
    try:
        clips = clip_sound.library_clips(library)
        listed = check_library(Path(library))
        if archived:
            low, high = ARCHIVED_SECONDS
            chosen = [clip for clip in listed if low <= clip['duration_seconds'] <= high][:AUDIO_CLIPS]
        else:
            chosen = _select_clips(listed)  # the clips the replays will actually show (it may skip unusable ones)
        if len(chosen) < AUDIO_CLIPS:
            raise CaptureError(f'--library {library}: only {len(chosen)} of its {len(listed)} clips are usable by the '
                               f'{"archived" if archived else "early"} replays; they wait for {AUDIO_CLIPS}')
        if allowlist is not None:
            unlisted = [clip['id'] for clip in chosen if clip['id'] not in allowlist]
            if unlisted:
                raise CaptureError(f'--library {library}: the replays would show clips that are not on the post-kit '
                                   f'allowlist ({", ".join(unlisted)}); review them first or use another library')
        shown = {clip['file'] for clip in chosen}
        return clip_sound.with_audio([path for path, clip in zip(clips, listed) if clip['file'] in shown])
    except clip_sound.SoundError as error:
        raise CaptureError(str(error)) from None


def require_sound(files: list[Path], library: Path) -> None:
    if not files:
        raise CaptureError(f'--library {library}: none of the clips the replays show has sound')


def _ready(page, slug: str) -> None:
    """Wait until the replay's three videos are playing, pressing an archived interface's start control."""
    if slug in {item['slug'] for item in EARLY_ITERATIONS}:
        page.wait_for_function("() => document.querySelectorAll('#stage video').length === 3 && "
                               "[...document.querySelectorAll('#stage video')].every(v => v.readyState >= 2)",
                               timeout=60000)
        # The preserved runtimes only start on the wrapper's Play button; press it once it is enabled and
        # wait for the wrapper's own running state.
        page.wait_for_function("() => { const b=document.querySelector('#play'); return b && !b.disabled; }",
                               timeout=60000)
        page.click('#play')
        page.wait_for_function("() => /^Playing/.test(document.querySelector('#replay-status')?.textContent || '')",
                               timeout=60000)
    else:
        page.wait_for_function(
            "() => { const d=document.querySelector('#original')?.contentDocument; if (!d) return false; "
            "const v=[...d.querySelectorAll('video')]; "
            "if (v.length < 3) { const s=d.querySelector('#start'); if (s && !s.disabled) s.click(); return false; } "
            "const active=v.filter(x => x.currentSrc || x.getAttribute('src')); "
            "return active.length >= 3 && active.every(x => x.readyState >= 2); }", polling=250, timeout=60000)


def operate(page, steps, began: float, done: int) -> int:
    """Run the next scripted operation now due (``steps[done:]``, ordered by second); return how many have run.

    Only one operation runs per call, so overdue actions are never applied
    back-to-back without a captured frame between them: ``record`` captures a
    frame after every call, so each operation's effect is photographed before
    the next one starts.
    """
    if done < len(steps) and time.monotonic() - began >= steps[done][0]:
        page.evaluate(OPERATIONS[steps[done][1]])
        done += 1
    return done


def record(page, folder: Path, steps=()) -> list[float]:
    """Screenshot the playing page for ``SECONDS`` into ``folder/NNNNN.jpg``; return each frame's capture time in seconds.

    Screenshots need no recorder binary beyond the browser itself, so the same command works wherever the
    browser does. Every frame keeps its own wall-clock time, so ``encode`` puts a scripted operation at the
    second it ran even when screenshots were slower before it than after it.
    """
    folder.mkdir(parents=True, exist_ok=True)
    began, stamps, done = time.monotonic(), [], 0
    while time.monotonic() - began < SECONDS:
        done = operate(page, steps, began, done)
        (folder / f'{len(stamps):05d}.jpg').write_bytes(page.screenshot(type='jpeg', quality=85, animations='allow',
                                                                  caret='hide'))
        stamps.append(time.monotonic() - began)
    if len(stamps) < SECONDS:
        raise CaptureError(f'only {len(stamps)} frames in {stamps[-1]:.1f} s; the page is too slow to record')
    if done < len(steps):
        missed = ', '.join(f'{operation} at {second} s' for second, operation in steps[done:])
        raise CaptureError(f'the page was too slow to run every scripted operation in {SECONDS} s (not run: {missed}); '
                           'the clip would not show the behaviour it is meant to')
    return stamps


def frame_list(frames: Path, stamps: list[float]) -> Path:
    """Write an FFmpeg concat list that shows each frame from its capture time until the next frame's.

    The first frame is shown from time zero (the recording began there, even if the first screenshot was slow) and
    the last is held to ``SECONDS``, so the timeline is exactly ``SECONDS`` long with every frame at its real time.
    """
    lines = []
    for number, stamp in enumerate(stamps):
        start = 0.0 if number == 0 else stamp
        after = stamps[number + 1] if number + 1 < len(stamps) else max(float(SECONDS), stamp + 1 / FPS)
        lines += [f"file '{number:05d}.jpg'", f'duration {after - start:.6f}']  # relative to the list: no path to escape
    lines.append(lines[-2])  # the concat demuxer needs the last file named again for its duration to count
    listing = frames / 'frames.txt'
    listing.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return listing


def encode(frames: Path, stamps: list[float], target: Path, sound: list[Path] | None,
           still: tuple[tuple[float, float], ...] = ()) -> None:
    """Encode the frames, each shown from its capture time, to ``SECONDS`` of H.264 yuv420p, muxing the mixed ``sound`` when given."""
    command = [tool('ffmpeg'), '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(frame_list(frames, stamps))]
    if sound:
        for path in sound:
            command += ['-i', str(path)]
        command += ['-filter_complex',
                    f'[0:v]fps={FPS},scale={SIZE[0]}:{SIZE[1]},format=yuv420p[v];'
                    + clip_sound.mix_filter(1, len(sound), SECONDS, None, [clip_sound.picture_period(path) for path in sound]),  # each track wraps with its picture, then they mix
                    '-map', '[v]', '-map', '[a]', '-c:a', 'aac', '-b:a', '128k']
    else:
        command += ['-vf', f'fps={FPS},scale={SIZE[0]}:{SIZE[1]},format=yuv420p', '-an']
    command += ['-t', str(SECONDS), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24', '-threads', '1',
                '-pix_fmt', 'yuv420p', '-map_metadata', '-1', '-movflags', '+faststart', str(target)]
    run(command)
    freeze_check.check_moving(target, CaptureError, allowed=still)


def library_route(library: Path):
    """A Playwright route answering ``**/library/**`` from the fixture ``library`` folder.

    A request for a file the folder does not hold (or one resolving outside it) is aborted; a Range request
    gets a 206 slice, anything else a 200 with ``Accept-Ranges``, so media elements can seek.
    """
    root = library.resolve()

    def handler(route) -> None:
        path = urlparse(route.request.url).path.split('/library/', 1)[1]
        file = (root / path).resolve()
        if root not in file.parents or not file.is_file():
            return route.abort()
        data = file.read_bytes()
        kind = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        asked = route.request.headers.get('range')
        if asked and asked.startswith('bytes='):
            a, b = asked[6:].split('-')[:2]
            a, b = int(a or 0), int(b) if b else len(data) - 1
            return route.fulfill(status=206, body=data[a:b + 1], content_type=kind, headers={
                'Content-Range': f'bytes {a}-{b}/{len(data)}', 'Accept-Ranges': 'bytes'})
        route.fulfill(status=200, body=data, content_type=kind, headers={'Accept-Ranges': 'bytes'})
    return handler


def lengthen_clip(source: Path, target: Path) -> Path:
    """A ``CLIP_SECONDS`` copy of ``source``, looped and resized for a workspace panel."""
    target.parent.mkdir(parents=True, exist_ok=True)
    run([tool('ffmpeg'), '-v', 'error', '-y', '-stream_loop', '-1', '-i', str(source),
         '-t', str(CLIP_SECONDS), '-an', '-vf', f'fps=30,scale={CLIP_SIZE}:force_original_aspect_ratio=decrease:'
         'force_divisible_by=2',
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p',
         '-movflags', '+faststart', str(target)])
    return target


def panel_choice(library: Path, allowlist: dict[str, str] | None = None) -> dict[str, list[dict]]:
    """The three library clips each preserved workspace shows, in manifest order.

    Each workspace gets its own three so the two clips do not show the same footage; a library with only
    three usable clips gives both the same set. With ``allowlist`` only listed clip ids are used, the same
    rule ``chosen_audio`` applies to the sound versions.
    """
    clips = [clip for clip in check_library(library)
             if clip['file'].lower().endswith(('.mp4', '.webm', '.mov', '.m4v'))]
    if allowlist is not None:
        clips = [clip for clip in clips if clip['id'] in allowlist]
    if len(clips) < 3:
        raise CaptureError(f'--library {library}: the preserved workspaces need at least three video clips '
                           f'(found {len(clips)})')
    second = clips[3:6] if len(clips) >= 6 else clips[:3]
    return dict(zip(PANEL_DEPLOYMENTS, (clips[:3], second)))


def panel_sources(library: Path, work: Path,
                  allowlist: dict[str, str] | None = None) -> dict[str, list[Path]]:
    """Three ``CLIP_SECONDS`` clips per workspace, in manifest order, written under ``work`` (see ``panel_choice``)."""
    return {slug: [lengthen_clip(library / clip['file'], work / slug / f'{number}.mp4')
                   for number, clip in enumerate(chosen, 1)]
            for slug, chosen in panel_choice(library, allowlist).items()}


def panel_sound(library: Path, allowlist: dict[str, str] | None = None) -> dict[str, list[Path]]:
    """The tracks each workspace's mix takes: the source clips its panels show that carry audio.

    A workspace whose three clips are all silent maps to an empty list, so its recording stays silent.
    """
    try:
        return {slug: clip_sound.with_audio([Path(library) / clip['file'] for clip in chosen])
                for slug, chosen in panel_choice(library, allowlist).items()}
    except clip_sound.SoundError as error:
        raise CaptureError(str(error)) from None


def prepare_workspace(page, clips: list[Path]) -> None:
    """Load three long clips into a preserved workspace's panels and start its transport once.

    The same steps the season screen recordings used: each panel is selected in turn and given one file
    through the page's own ``#media-input``, the transport loop is switched off so no wrap holds a still
    frame, the inspector closes to leave the pictures the frame, and Play is pressed.
    """
    page.keyboard.press('Escape')
    for number, clip in enumerate(clips, 1):
        page.get_by_role('button', name=re.compile(f'^Select Panel {number},')).click()
        page.locator('#media-input').set_input_files(str(clip))
        page.wait_for_timeout(2500)
    page.locator('#loop-enabled').set_checked(False)
    page.locator('#toggle-inspector').click()
    # Framing for the capture only: the preview takes most of the height, so the pictures carry the clip.
    page.add_style_tag(content='.center-workspace{grid-template-rows:minmax(0,1fr) 150px!important}')
    page.evaluate("() => window.dispatchEvent(new Event('resize'))")
    page.locator('#transport-stop').click()
    page.locator('#transport-play').click()


def workspace_playing(page, seconds: float = 60) -> int:
    """Wait until the workspace's panels are playing; return how many clips are playing.

    Pressing Play once is not always enough (a clip still loading holds its layer inactive), so while the
    wait runs paused DOM videos are asked to play and, when the engine itself reports not playing, Play is
    pressed once more. A workspace that never plays a clip is a ``CaptureError``; one playing fewer than
    three panels still records, since the freeze check on the encoded clip is the arbiter of whether it
    moved.
    """
    state = {'playing': False, 'active': 0, 'videos': 0}
    nudged, deadline = False, time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = page.evaluate(WORKSPACE_STATE)
        if state['active'] >= 3 or state['videos'] >= 3:
            break
        page.evaluate(KICK)
        if not state['playing'] and not nudged:
            page.locator('#transport-play').click()
            nudged = True
        page.wait_for_timeout(700)
    playing = max(state['active'], state['videos'])
    if playing < 1:
        raise CaptureError('the preserved workspace never played a panel clip')
    return playing


def record_deployed(browser, slug: str, url: str, library: Path, clips: list[Path],
                    shots: Path, output: Path, sound: list[Path] | None = None) -> Path:
    """Open one preserved deployment read-only and record ``SECONDS`` of its playing panels.

    ``**/library/**`` requests are answered from ``library``; ``clips`` (about ``CLIP_SECONDS`` seconds
    each) go onto the panels through the page's own file input, the transport loop is switched off and
    Play pressed. The clip is encoded exactly like a replay's and the same freeze check applies. ``sound``
    (library clips with a track) is mixed into the clip like a sound replay's; empty or ``None`` keeps it silent.
    """
    context = browser.new_context(viewport={'width': SIZE[0], 'height': SIZE[1]},
                                  locale='en-GB', timezone_id='UTC', color_scheme='dark')
    page = context.new_page()
    page.route('**/library/**', library_route(library))
    try:
        page.goto(url, timeout=60000)
        prepare_workspace(page, clips)
        workspace_playing(page)
        stamps = record(page, shots / slug)
    finally:
        context.close()
    target = output / clip_name(slug)
    encode(shots / slug, stamps, target, sound or None)
    return target


def make_clips(output: Path, slugs: list[str] | None = None, work: Path = WORK,
               library: Path | None = None,
               allowlist: dict[str, str] | None = None, workspace_sound: bool = False) -> list[Path]:
    """Record the named versions (all by default) into ``output``; ``library`` replaces the generated library.
    With ``allowlist`` a library whose replays would show an unlisted clip is refused. With ``workspace_sound`` the
    preserved workspaces carry the mixed sound of the library clips on their panels (silent when none has a track).

    The preserved workspaces join the run when they are named or when ``slugs`` is empty and ``library``
    is given (it is their fixture media); without ``library`` they cannot be recorded and a run that
    names one is refused."""
    wanted = None if slugs is None else set(slugs)
    chosen = [item for item in records() if wanted is None or item['slug'] in wanted]
    deployed = [slug for slug in PANEL_DEPLOYMENTS if wanted is None or slug in wanted]
    if wanted is None and library is None:
        deployed = []
    known = {item['slug'] for item in records()} | set(DEPLOYED)
    outside = sorted((wanted or set()) & (set(DEPLOYED) - set(PANEL_DEPLOYMENTS)))
    if outside:
        raise CaptureError(f'{", ".join(outside)}: preserved deployments this tool does not record')
    unknown = sorted((wanted or set()) - known)
    if unknown:
        raise CaptureError(f'unknown version: {", ".join(unknown)}')
    if deployed and library is None:
        raise CaptureError('the preserved workspaces need --library: it answers their /library/ requests '
                           'and supplies the clips their panels play')
    from playwright.sync_api import sync_playwright

    early = {item['slug'] for item in EARLY_ITERATIONS}
    sounds = site = None
    if chosen:
        # Refuse a library the replays cannot use before any browser work (early and archived replays choose differently).
        sounds = ({'early': chosen_audio(library, allowlist=allowlist),
                   'archived': chosen_audio(library, archived=True, allowlist=allowlist)}
                  if library is not None else None)
        if sounds is not None:
            for item in chosen:
                if has_sound(item):
                    require_sound(sounds['early' if item['slug'] in early else 'archived'], library)
        site = build_site(work / 'build', library)
        if sounds is None:
            generated = library_audio(site)
            sounds = {'early': generated, 'archived': generated}
    panels = panel_sources(library, work / 'panel-clips', allowlist) if deployed else {}
    workspace_tracks = panel_sound(library, allowlist) if deployed and workspace_sound else {}
    shots = work / 'frames'
    shutil.rmtree(shots, ignore_errors=True)
    shots.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    written = []
    executable = browser_executable()
    with sync_playwright() as playwright:
        browser = silent_launch(playwright.chromium, executable_path=executable, headless=True,
                                args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
                                      '--font-render-hinting=none', '--force-color-profile=srgb'])
        try:
            if chosen:
                with serve(site) as origin:
                    for item in chosen:
                        slug = item['slug']
                        folder = shots / slug
                        context = browser.new_context(viewport={'width': SIZE[0], 'height': SIZE[1]},
                                                      locale='en-GB', timezone_id='UTC', color_scheme='dark')
                        page = context.new_page()
                        page.add_init_script(seed_script(slug))
                        page.goto(f'{origin}/iterations/{slug}/')
                        _ready(page, slug)
                        # Frame the player alone, in the whole viewport, with the wrapper hidden (as the stills do).
                        page.add_style_tag(content=FRAME_CSS % (SIZE[0], SIZE[1], SIZE[0], SIZE[1], PORTRAIT_WIDTH // 2, PORTRAIT_WIDTH))
                        page.wait_for_timeout(500)
                        stamps = record(page, folder, CAPTURE_SCRIPTS.get(slug, ()))
                        context.close()
                        target = output / clip_name(slug)
                        encode(folder, stamps, target,
                               sounds['early' if slug in early else 'archived'] if has_sound(item) else None,
                               pauses(CAPTURE_SCRIPTS.get(slug, ())))
                        written.append(target)
                        print(f'wrote {target}', flush=True)
            for slug in deployed:
                target = record_deployed(browser, slug, DEPLOYMENT_URLS[slug], library, panels[slug],
                                         shots, output, workspace_tracks.get(slug))
                written.append(target)
                print(f'wrote {target}', flush=True)
        finally:
            browser.close()
    shutil.rmtree(shots, ignore_errors=True)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('slugs', nargs='*',
                        help='versions to record (default: every replay, plus the preserved workspaces '
                             'when --library is given)')
    parser.add_argument('--output', type=Path, default=OUTPUT_DIR)
    parser.add_argument('--library', type=Path, default=None,
                        help='manifest.json + clips/ folder to play and take sound from (default: a generated '
                             'library); also the fixture media the preserved workspaces are recorded with.')
    parser.add_argument('--allowlist', type=Path, default=None,
                        help='checked-in id-to-description allowlist (default: config/post-kit-allowlist.json).')
    parser.add_argument('--workspace-sound', action='store_true',
                        help='mix the sound of the library clips on the preserved workspaces\' panels into their '
                             'clips (default: silent); a workspace whose clips have no audio stays silent.')
    args = parser.parse_args(argv)
    try:
        allowlist = None
        if args.library is not None:
            allowlist_path = args.allowlist or Path(__file__).resolve().parents[2] / 'config' / 'post-kit-allowlist.json'
            allowlist = load_allowlist(allowlist_path)
        make_clips(args.output, args.slugs or None, library=args.library, allowlist=allowlist,
                    workspace_sound=args.workspace_sound)
    except (CaptureError, Unprepared, AllowlistError) as error:
        print(f'version_clips: error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
