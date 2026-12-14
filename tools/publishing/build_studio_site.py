#!/usr/bin/env python3
"""Build the Pages site with a pinned or locally admitted public clip library.

Run from the repository root with ``python3 -m tools.publishing.build_studio_site``.
Only staged browser assets and manifest-listed public clips enter ``var/site/deploy``.
The immutable deployment URL and manifest digest preserve the published library
without copying private source media or repository archives into the build.
Use ``--library PATH`` to stage a validated local public library with variants.
``build.json`` records the commit the site was built from (``--commit``, default the checkout's
``HEAD``); the device check page (``check.html``) puts it in its receipt.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import shutil
from urllib.error import URLError
from urllib.request import Request, urlopen

from tools.paths import REPO_ROOT, SITE_DIR
from simvltanea import subprocess_retry as retry
from simvltanea.browser import ENGINEERED_ITERATIONS, STUDIO_FILES, check_offline_site, stage_studio
from simvltanea.browser import version_page_files
from tools.publishing.version_embed_fallback import apply_embed_fallback
from tools.publishing.version_qr import add_version_qr
from tools.publishing.iteration_archive import preserved_iteration_files
from tools.publishing.launch_files import write_launch_files
from tools.publishing.page_previews import write_page_previews
from tools.media.flash_traces import FOLDER as TRACE_FOLDER, TraceError, build_traces, write_index
from tools.publishing.iteration_replays import historical_replay_files
from tools.publishing.stage_library_site import (MAX_THUMB_BYTES, LibrarySiteError, check_library, manifest_assets,
                                                 stage_library_site, validate_manifest)


LIBRARY_URL = 'https://158c6ce9.loop-compositor-studio.pages.dev/library/'
MANIFEST_SHA256 = '1f609598f0d7e6d84fe3ee53f9cbef1e17723aa4f833240ad4135905afdf6f89'
PAGES_MAX_BYTES = 25 * 1024 * 1024
BUILD_RECORD = 'build.json'
MANIFEST_FILE = 'manifest.json'
COMMIT = re.compile(r'^[0-9a-f]{40}$')
TRACE_MODES = ('auto', 'required', 'off')


# Hosted builds name the commit they check out even where the clone carries no usable .git.
COMMIT_ENVIRONMENT = ('CF_PAGES_COMMIT_SHA', 'GITHUB_SHA')


def source_commit(root: Path = REPO_ROOT) -> str:
    """The full SHA-1 of the checkout's ``HEAD`` (or the hosted build's commit); a site cannot name its build
    without one."""
    try:
        done = retry.run(['git', 'rev-parse', '--verify', 'HEAD^{commit}'], cwd=root, capture_output=True,
                         text=True, timeout=30)
        commit = done.stdout.strip() if done.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError):
        commit = ''
    for name in COMMIT_ENVIRONMENT:
        commit = commit or os.environ.get(name, '').strip().lower()
    if not COMMIT.match(commit):
        raise LibrarySiteError('the source commit could not be read (build from a git checkout or pass --commit)')
    return commit


def build_record(commit: str) -> bytes:
    """The bytes of ``build.json``: the commit only, so the same commit always gives the same bytes."""
    if not isinstance(commit, str) or not COMMIT.match(commit):
        raise LibrarySiteError('the build commit must be a full 40-character lowercase SHA-1')
    return (json.dumps({'commit': commit}, sort_keys=True) + '\n').encode()


def site_manifest(release: Path, commit: str) -> bytes:
    """The bytes of ``manifest.json``: path, byte size and sha256 of every published
    file plus the commit the site was built from. The manifest lists every file of
    the release tree except itself, with entries sorted by path and keys sorted, so
    the same commit always publishes the same manifest. No timestamps, no absolute
    paths and no personal data enter it."""
    if not isinstance(commit, str) or not COMMIT.match(commit):
        raise LibrarySiteError('the build commit must be a full 40-character lowercase SHA-1')
    files: dict[str, dict[str, object]] = {}
    for path in sorted(release.rglob('*')):
        if path.is_symlink() or not path.is_file():
            continue
        name = path.relative_to(release).as_posix()
        if name == MANIFEST_FILE:
            continue
        data = path.read_bytes()
        files[name] = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    document = {'commit': commit, 'files': files}
    return (json.dumps(document, sort_keys=True, indent=2) + '\n').encode()


def assemble_release(output: Path, library: Path, commit: str, flash_traces: str = 'auto',
                     ffmpeg: str | None = None) -> int:
    """Build every advertised local iteration before publishing one complete tree."""
    record = build_record(commit)
    clips = check_library(library)
    historical = preserved_iteration_files(clips)
    early = historical_replay_files(clips)
    if historical.keys() & early.keys():
        raise LibrarySiteError('historical iterations emitted overlapping assets')
    historical.update(early)
    for name, body in historical.items():
        path = PurePosixPath(name)
        if (path.is_absolute() or '..' in path.parts or not name.startswith('iterations/')
                or path.suffix not in ('.html', '.css', '.js', '.json')):
            raise LibrarySiteError('historical iteration emitted an unsafe asset path')
        if len(body) > PAGES_MAX_BYTES:
            raise LibrarySiteError('historical iteration exceeds the Pages 25 MiB file limit')
    for item in ENGINEERED_ITERATIONS:
        if item.get('url', '').startswith('iterations/') and item['url'] + 'index.html' not in historical:
            raise LibrarySiteError('advertised historical iteration is missing: ' + item['slug'])

    # A sibling staging tree makes the final rename atomic on the output filesystem.
    # A failed download, historical build, or media validation cannot publish half a site.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.studio-pages-build-', dir=output.parent) as temporary:
        staging = Path(temporary)
        studio, release = staging / 'studio', staging / 'release'
        stage_studio(studio)
        if any(path.stat().st_size > PAGES_MAX_BYTES for path in studio.iterdir()):
            raise LibrarySiteError('studio file exceeds the Pages 25 MiB file limit')
        count = stage_library_site(studio, library, release)
        trace_release(release / 'library', clips, flash_traces, ffmpeg)
        for name, body in historical.items():
            destination = release / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)
        for name, body in add_version_qr(apply_embed_fallback(version_page_files())).items():
            destination = release / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)
        from simvltanea.browser import edition_page_files
        for name, body in edition_page_files().items():
            destination = release / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)
        # _headers, 404.html, robots.txt and the About page must exist before the public-page walk below.
        write_launch_files(release, clips)
        # Link-preview tags and title cards for every public page outside the Studio, found by walking the tree;
        # before the offline check, because the catalog page is precached by content.
        write_page_previews(release)
        # The offline worker must name the cache this build's own files derive, or a visit could keep a stale build.
        problems = check_offline_site(release)
        if problems:
            raise LibrarySiteError('offline worker does not match this build: ' + '; '.join(problems))
        (release / BUILD_RECORD).write_bytes(record)
        # The manifest is written last so it covers every other published file, and never itself.
        (release / MANIFEST_FILE).write_bytes(site_manifest(release, commit))
        if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
            raise LibrarySiteError('output must still be absent or an empty directory')
        release.replace(output)
    return count


def trace_release(library: Path, clips: list[dict], mode: str, ffmpeg: str | None) -> None:
    """Write the flash traces the viewer-safety guard measures from (tools.media.flash_traces).

    ``required`` refuses when no clip could be traced (missing ffmpeg, empty library after skips);
    individual variable-frame-rate or otherwise unsafe clips are left untraced so their cuts soften.
    ``auto`` builds without them when ffmpeg is missing or every clip is skipped, and the Studio then
    softens every cut on WebKit instead of reading video back. Without traces (``off`` or a failed
    ``auto``) the library keeps the empty index staging wrote.
    """
    if mode not in TRACE_MODES:
        raise LibrarySiteError(f'flash traces must be one of {", ".join(TRACE_MODES)}')
    if mode == 'off':
        # The Studio still asks for the index; an empty one means every clip is measured as untraced.
        write_index(library)
        return
    try:
        index = build_traces(library, clips, ffmpeg)
    except (TraceError, OSError) as error:  # unreadable paths / folder escapes fall back as untraceable ones do
        shutil.rmtree(library / TRACE_FOLDER, ignore_errors=True)
        write_index(library)
        if mode == 'required':
            raise LibrarySiteError(f'flash traces: {error}') from None
        print(f'notice: built without flash traces ({error})', file=sys.stderr)
        return
    if clips and not index.get('clips'):
        shutil.rmtree(library / TRACE_FOLDER, ignore_errors=True)
        write_index(library)
        if mode == 'required':
            raise LibrarySiteError('flash traces: no clip could be traced')
        print('notice: built without flash traces (no clip could be traced)', file=sys.stderr)


def download(url: str, limit: int) -> bytes:
    """Read a bounded public asset using inherited proxy and TLS settings."""
    request = Request(url, headers={'User-Agent': 'simvltanea-pages-build/1'})
    with urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise LibrarySiteError('download exceeds its permitted file size')
    return data


def build_studio_site(output: Path, library_url: str = LIBRARY_URL,
                      manifest_sha256: str = MANIFEST_SHA256, *, library: Path | None = None,
                      commit: str | None = None, flash_traces: str = 'auto', ffmpeg: str | None = None) -> int:
    """Validate and assemble a complete site; leave existing content untouched."""
    output = Path(output)
    commit = source_commit() if commit is None else commit
    build_record(commit)
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise LibrarySiteError('output must be absent or an empty directory')
    if library is not None:
        library = Path(library)
        clips = check_library(library)
        if any(asset['bytes'] > PAGES_MAX_BYTES for asset in manifest_assets(clips)):
            raise LibrarySiteError('library clip exceeds the Pages 25 MiB file limit')
        if (library / 'manifest.json').stat().st_size > PAGES_MAX_BYTES:
            raise LibrarySiteError('library manifest exceeds the Pages 25 MiB file limit')
        return assemble_release(output, library, commit, flash_traces, ffmpeg)
    library_url = library_url.rstrip('/') + '/'
    manifest = download(library_url + 'manifest.json', PAGES_MAX_BYTES)
    if hashlib.sha256(manifest).hexdigest() != manifest_sha256:
        raise LibrarySiteError('library manifest SHA-256 does not match the pinned publication')
    clips = validate_manifest(json.loads(manifest))
    assets = manifest_assets(clips)
    if any(asset['bytes'] > PAGES_MAX_BYTES for asset in assets):
        raise LibrarySiteError('library clip exceeds the Pages 25 MiB file limit')

    with tempfile.TemporaryDirectory(prefix='studio-pages-build-') as temporary:
        staging = Path(temporary)
        library = staging / 'library'
        (library / 'clips').mkdir(parents=True)
        (library / 'manifest.json').write_bytes(manifest)

        def fetch_clip(clip: dict) -> None:
            data = download(library_url + clip['file'], clip['bytes'])
            if len(data) != clip['bytes']:
                raise LibrarySiteError('downloaded clip size does not match its manifest entry')
            (library / clip['file']).write_bytes(data)

        thumbnails = {clip['thumbnail']: clip.get('thumbnail_sha256') for clip in clips if 'thumbnail' in clip}
        if thumbnails:
            (library / 'thumbs').mkdir()
        if any(digest is None for digest in thumbnails.values()):
            raise LibrarySiteError('library manifest lists a thumbnail without a thumbnail_sha256 to pin it')

        def fetch_thumbnail(path: str) -> None:
            data = download(library_url + path, MAX_THUMB_BYTES)
            if hashlib.sha256(data).hexdigest() != thumbnails[path]:
                raise LibrarySiteError('downloaded thumbnail SHA-256 does not match its manifest entry')
            (library / path).write_bytes(data)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(fetch_clip, assets))
            list(executor.map(fetch_thumbnail, sorted(thumbnails)))
        # Existing staging checks every content hash and JPEG before creating the output.
        return assemble_release(output, library, commit, flash_traces, ffmpeg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, default=SITE_DIR / 'deploy')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--library-url', default=LIBRARY_URL)
    source.add_argument('--library', type=Path, help='already admitted public library with optional variants')
    parser.add_argument('--manifest-sha256', default=MANIFEST_SHA256)
    parser.add_argument('--commit', help='the source commit to record in build.json (default: HEAD)')
    parser.add_argument('--flash-traces', choices=TRACE_MODES, default='auto',
                        help='write viewer-safety flash traces (auto: when ffmpeg can make them)')
    parser.add_argument('--ffmpeg', help='ffmpeg for flash traces (default: $SIMVLTANEA_FFMPEG or ffmpeg)')
    args = parser.parse_args(argv)
    try:
        count = build_studio_site(args.output, args.library_url, args.manifest_sha256, library=args.library,
                                  commit=args.commit, flash_traces=args.flash_traces, ffmpeg=args.ffmpeg)
    except (LibrarySiteError, OSError, URLError, ValueError) as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    print(f'site built: {len(STUDIO_FILES)} studio files, {count} library clips, '
          f'{len(ENGINEERED_ITERATIONS)} named iterations')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
