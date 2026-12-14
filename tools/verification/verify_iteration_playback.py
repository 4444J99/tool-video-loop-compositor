#!/usr/bin/env python3
"""Prove that every locally reconstructed iteration starts pinned public media.

With no ``--site`` this command builds a fresh site from the pinned public library.  It
never opens deployment URLs: preserved external deployments receive an offline catalog
contract check and an explicit ``NOT EXERCISED`` result instead.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from tools.paths import REPO_ROOT  # first: make ``src`` importable from a checkout
from simvltanea.browser import ENGINEERED_ITERATIONS, silent_launch
from tools.publishing.build_studio_site import build_studio_site
from tools.verification.verify_library_playback import Unprepared, browser_executable

LOCAL_PREFIX = "iterations/"
DEPLOYMENT_HOST = re.compile(r"^(?:[0-9a-f]{8}\.)?loop-compositor-studio\.pages\.dev$")
PER_PAGE_SECONDS = 45
TOTAL_SECONDS = 900
SAMPLE_INTERVAL_MS = 300
SAMPLE_INTERVALS = 4


class GateFailure(RuntimeError):
    pass


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def classify_catalog(records=ENGINEERED_ITERATIONS) -> tuple[list[dict], list[dict]]:
    """Validate every catalog URL and return local replays and external deployments."""
    local, external = [], []
    seen = set()
    for record in records:
        slug, url = record.get("slug"), record.get("url")
        if not isinstance(slug, str) or not slug or slug in seen:
            raise GateFailure(f"invalid or duplicate catalog slug: {slug!r}")
        seen.add(slug)
        if not url:
            continue  # repository tags and editions are intentionally not playable pages
        if url == f"{LOCAL_PREFIX}{slug}/":
            local.append(record)
            continue
        parsed = urlsplit(url)
        if (record.get("kind") != "deployment" or parsed.scheme != "https" or
                not DEPLOYMENT_HOST.fullmatch(parsed.hostname or "") or
                parsed.query or parsed.fragment or parsed.path not in ("/", "/lab.html", "/workspace.html")):
            raise GateFailure(f"{slug}: external replay URL violates the pinned deployment contract")
        external.append(record)
    return local, external


def validate_site(site: Path, local: list[dict]) -> dict[int, dict[str, str]]:
    """Validate catalog coverage and index public assets by size and content ID."""
    try:
        manifest = json.loads((site / "library/manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GateFailure("staged pinned public-library manifest is missing or unreadable") from error
    clips = manifest.get("clips") if isinstance(manifest, dict) else None
    if not isinstance(clips, list) or not clips:
        raise GateFailure("staged pinned public-library manifest has no clips")
    assets = {}
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("id"), str) or not isinstance(clip.get("file"), str):
            raise GateFailure("staged pinned public-library manifest has an invalid clip")
        asset = site / "library" / clip["file"]
        if not asset.is_file() or asset.stat().st_size != clip.get("bytes"):
            raise GateFailure(f"missing public media asset: {clip['file']}")
        # The catalog id is descriptive, not a content address.  Bind a blob to
        # a library clip only after its bytes match the same digest as the staged
        # asset; size alone is deliberately insufficient.
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()[:12]
        assets.setdefault(clip["bytes"], {})[digest] = asset.resolve().as_uri()
    for record in local:
        if not (site / record["url"] / "index.html").is_file():
            raise GateFailure(f"{record['slug']}: catalog replay page is missing")
    staged = {path.parent.name for path in (site / "iterations").glob("*/index.html")}
    catalog = {record["slug"] for record in local}
    if staged != catalog:
        omitted = staged - catalog
        missing = catalog - staged
        detail = (["staged replay omitted from catalog: " + ", ".join(sorted(omitted))] if omitted else [])
        detail += (["catalog replay page is missing: " + ", ".join(sorted(missing))] if missing else [])
        raise GateFailure("; ".join(detail))
    return assets


VIDEO_STATE = "() => window.__iterationPlayback.state()"

# Identify the final Blob by its content address. Early replays construct a new
# Blob from an ArrayBuffer, and preserved Studios pass Files through DataTransfer
# across frame boundaries. Neither transformation preserves JS object identity.
PROVENANCE_SCRIPT = """publicClips => {
  const sources = new Map();
  const ids = new WeakMap();
  const clicked = new WeakSet();
  const create = URL.createObjectURL.bind(URL);
  let nextId = 0;

  URL.createObjectURL = value => {
    const url = create(value);
    if (value instanceof Blob && Object.hasOwn(publicClips, value.size)) {
      value.arrayBuffer().then(bytes => crypto.subtle.digest('SHA-256', bytes)).then(digest => {
        const id = Array.from(new Uint8Array(digest, 0, 6), b => b.toString(16).padStart(2, '0')).join('');
        const source = publicClips[value.size][id];
        if (source) sources.set(url, source);
      }).catch(() => {});
    }
    return url;
  };

  function visible(element) {
    return element.checkVisibility({opacityProperty: true, visibilityProperty: true});
  }

  function visit(w, inspect) {
    if (inspect(w)) return true;
    for (const frame of w.document.querySelectorAll('iframe')) {
      if (frame.contentDocument && visible(frame) &&
          visit(frame.contentWindow, inspect)) return true;
    }
    return false;
  }

  function state() {
    const rows = [];
    visit(window, w => {
      for (const video of w.document.querySelectorAll('video')) {
        if (!visible(video)) continue;
        const src = video.currentSrc || video.src;
        if (!ids.has(video)) ids.set(video, nextId++);
        rows.push({id: ids.get(video), src, time: video.currentTime,
                   paused: video.paused, error: video.error?.message,
                   identity: w.__iterationPlayback?.sources.get(src) || src});
      }
    });
    return rows;
  }

  function start(publicUrls) {
    const presentation = state().filter(row => row.src);
    if (presentation.length && presentation.every(row =>
        !row.paused && publicUrls.includes(row.identity.split(/[?#]/, 1)[0]))) {
      return true;
    }
    visit(window, w => {
      for (const button of w.document.querySelectorAll('button:enabled')) {
        const label = (button.textContent.trim() || button.getAttribute('aria-label') || '').trim();
        if (!clicked.has(button) && visible(button) && /^(load public clips|play|start|begin|enter)/i.test(label)) {
          clicked.add(button);
          button.click();
          return true;
        }
      }
    });
    return false;
  }
  window.__iterationPlayback = {sources, state, start};
}"""


def _start_real_controls(page, public_urls: set[str], timeout_ms: int) -> None:
    """Use visitor controls, including wrapper controls and same-origin preserved frames."""
    from playwright.sync_api import TimeoutError as BrowserTimeout

    if timeout_ms <= 0:
        raise GateFailure("no time left to start public playback and sample progress")
    try:
        page.wait_for_function("urls => window.__iterationPlayback.start(urls)",
                               arg=sorted(public_urls), polling=100, timeout=timeout_ms)
    except BrowserTimeout as error:
        raise GateFailure("visitor controls did not start public playback within the time budget") from error


def assess_progress(samples: list[list[dict]], public_urls: set[str]) -> str:
    after = samples[-1]
    if not after:
        raise GateFailure("no video element was created")
    errors = [row["error"] for row in after if row.get("error")]
    if errors:
        raise GateFailure("media error: " + str(errors[0]))
    active = [row for row in after if row.get("src")]
    if not active:
        raise GateFailure("no visible video had a media source")
    sources = [row.get("identity", row["src"]).split("#", 1)[0].split("?", 1)[0] for row in active]
    if any(source not in public_urls for source in sources):
        raise GateFailure("a video did not use the staged pinned public library")
    if len(set(sources)) != len(sources):
        raise GateFailure("distinct clips are required but a public media source was reused")

    def track(row):
        return row.get("id"), row["src"]

    advanced = set()
    for earlier, later in zip(samples, samples[1:]):
        prior = {track(row): row["time"] for row in earlier if not row.get("paused")}
        # A backwards jump can be a short clip looping between samples.
        advanced.update(track(row) for row in later if not row.get("paused")
                        and track(row) in prior and abs(row["time"] - prior[track(row)]) > .05)
    if any(row.get("paused") or track(row) not in advanced for row in active):
        raise GateFailure("public video currentTime stalled")
    return f"{len(set(sources))} distinct public video(s); currentTime advanced"


def probe(page, url: str, public_clips: dict[int, dict[str, str]], deadline: float) -> str:
    public_urls = {source for clips in public_clips.values() for source in clips.values()}
    runtime_errors, failed_assets = [], []
    # Chromium requests this browser decoration even though it is not a replay
    # asset.  Satisfy it locally so its 404 cannot become a console error.
    page.route("**/favicon.ico", lambda route: route.fulfill(status=204, body=""))
    page.on("pageerror", lambda error: runtime_errors.append(str(error)))
    page.on("console", lambda message: runtime_errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: failed_assets.append(f"{response.status} {response.url}")
            if response.status >= 400 and urlsplit(response.url).path != "/favicon.ico" else None)

    def remaining():
        milliseconds = int((deadline - time.monotonic()) * 1000)
        if milliseconds <= 0:
            raise GateFailure("replay exceeded the time budget")
        return milliseconds

    page.add_init_script(f"({PROVENANCE_SCRIPT})({json.dumps(public_clips)})")
    def page_problem():
        if failed_assets:
            return "missing asset: " + failed_assets[0]
        if runtime_errors:
            return "runtime error: " + runtime_errors[0]
        return None

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=remaining())
        _start_real_controls(page, public_urls, remaining() - SAMPLE_INTERVALS * SAMPLE_INTERVAL_MS)
        samples = [page.evaluate(VIDEO_STATE)]
        for _ in range(SAMPLE_INTERVALS):
            if remaining() < SAMPLE_INTERVAL_MS:
                raise GateFailure("replay exceeded the time budget during playback sampling")
            page.wait_for_timeout(SAMPLE_INTERVAL_MS)
            samples.append(page.evaluate(VIDEO_STATE))
        remaining()
    except GateFailure as failure:
        # The probe itself failed first: report that cause, and only add what
        # the page logged, so the real reason is never replaced by it.
        problem = page_problem()
        if problem:
            raise GateFailure(f"{failure} (the page also reported: {problem})") from failure
        raise
    problem = page_problem()
    if problem:
        raise GateFailure(problem)
    return assess_progress(samples, public_urls)


def run(site: Path, executable: str | None = None, per_page=PER_PAGE_SECONDS, total=TOTAL_SECONDS) -> bool:
    local, external = classify_catalog()
    assets = validate_site(site, local)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    deadline, passed = time.monotonic() + total, True
    origin = f"http://127.0.0.1:{server.server_port}/"
    site_uri = site.resolve().as_uri() + "/"
    public = {size: {clip_id: origin + uri.removeprefix(site_uri) for clip_id, uri in clips.items()}
              for size, clips in assets.items()}
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
        executable = executable or browser_executable()
        with sync_playwright() as playwright:
            launch_timeout = min(30_000, int((deadline - time.monotonic()) * 1000))
            if launch_timeout <= 0:
                raise GateFailure("total time budget expired before Chromium could start")
            try:
                browser = silent_launch(playwright.chromium, executable_path=executable, timeout=launch_timeout,
                                        headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            except BrowserError as error:
                raise GateFailure(f"Chromium could not start: {error}") from error
            try:
                for record in local:
                    now = time.monotonic()
                    if now >= deadline:
                        print(f"FAIL {record['slug']}: total {total}s timeout exhausted")
                        passed = False
                        continue
                    context = browser.new_context()
                    try:
                        reason = probe(context.new_page(), origin + record["url"], public,
                                       min(now + per_page, deadline))
                        print(f"PASS {record['slug']}: {reason}")
                    except Exception as error:
                        print(f"FAIL {record['slug']}: {error}")
                        passed = False
                    finally:
                        context.close()
            finally:
                browser.close()
    finally:
        server.shutdown(); server.server_close()
    for record in external:
        print(f"PASS {record['slug']}: offline catalog contract and URL shape; remote playback NOT EXERCISED")
    return passed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", type=Path, help="read an already staged site instead of staging the pinned library")
    parser.add_argument("--browser", help="absolute Chrome/Chromium executable")
    parser.add_argument("--per-page-timeout", type=int, default=PER_PAGE_SECONDS)
    parser.add_argument("--total-timeout", type=int, default=TOTAL_SECONDS)
    args = parser.parse_args(argv)
    if args.per_page_timeout <= 0 or args.total_timeout <= 0:
        print("FAIL: timeouts must be positive", file=sys.stderr); return 2
    try:
        if args.site:
            return 0 if run(args.site.resolve(), args.browser, args.per_page_timeout, args.total_timeout) else 1
        with tempfile.TemporaryDirectory(prefix="iteration-playback-") as temporary:
            site = Path(temporary) / "site"
            build_studio_site(site)
            return 0 if run(site, args.browser, args.per_page_timeout, args.total_timeout) else 1
    except (GateFailure, OSError, ValueError, ImportError, Unprepared) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
