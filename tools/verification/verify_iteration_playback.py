#!/usr/bin/env python3
"""Prove that every locally reconstructed iteration starts pinned public media.

With no ``--site`` this command builds a fresh site from the pinned public library.  It
never opens deployment URLs: preserved external deployments receive an offline catalog
contract check and an explicit ``NOT EXERCISED`` result instead.
"""
from __future__ import annotations

import argparse
import functools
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
from tools.verification.verify_library_playback import browser_executable

LOCAL_PREFIX = "iterations/"
DEPLOYMENT_HOST = re.compile(r"^(?:[0-9a-f]{8}\.)?loop-compositor-studio\.pages\.dev$")
PER_PAGE_SECONDS = 45
TOTAL_SECONDS = 900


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
    covered = {r["slug"] for r in local + external}
    playable = {r["slug"] for r in records if r.get("url")}
    if covered != playable:
        raise GateFailure("catalog replay omitted from playback coverage: " + ", ".join(sorted(playable - covered)))
    return local, external


def validate_site(site: Path, local: list[dict]) -> dict[str, str]:
    """Fail before launching Chromium when catalog pages or public assets are absent."""
    try:
        manifest = json.loads((site / "library/manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GateFailure("staged pinned public-library manifest is missing or unreadable") from error
    clips = manifest.get("clips") if isinstance(manifest, dict) else None
    if not isinstance(clips, list) or not clips:
        raise GateFailure("staged pinned public-library manifest has no clips")
    owners = {}
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("id"), str) or not isinstance(clip.get("file"), str):
            raise GateFailure("staged pinned public-library manifest has an invalid clip")
        asset = site / "library" / clip["file"]
        if not asset.is_file() or asset.stat().st_size != clip.get("bytes"):
            raise GateFailure(f"missing public media asset: {clip['file']}")
        owners[asset.resolve().as_uri()] = clip["id"]
    for record in local:
        if not (site / record["url"] / "index.html").is_file():
            raise GateFailure(f"{record['slug']}: catalog replay page is missing")
    return owners


VIDEO_STATE = """() => {
 const rows=[]; const visit=w=>{for(const v of w.document.querySelectorAll('video')) rows.push({src:v.currentSrc||v.src,time:v.currentTime,paused:v.paused,error:v.error&&v.error.message});
 for(const f of w.document.querySelectorAll('iframe')){try{visit(f.contentWindow)}catch(e){}}}; visit(window); return rows;
}"""


def _start_real_controls(page) -> None:
    """Use visitor controls, including wrapper controls and same-origin preserved frames."""
    for _ in range(3):
        clicked = page.evaluate("""() => {let hit=false; const visit=w=>{for(const b of w.document.querySelectorAll('button')){
          if(!b.disabled && b.offsetParent!==null && /^(load public clips|play|start|begin|enter)/i.test((b.textContent||b.getAttribute('aria-label')||'').trim())){b.click();hit=true;}}
          for(const f of w.document.querySelectorAll('iframe'))try{visit(f.contentWindow)}catch(e){}};visit(window);return hit;}""")
        if clicked:
            page.wait_for_timeout(500)


def assess_progress(before: list[dict], after: list[dict], public_urls: set[str], *, allow_public_blobs=False) -> str:
    if not after:
        raise GateFailure("no video element was created")
    errors = [row["error"] for row in after if row.get("error")]
    if errors:
        raise GateFailure("media error: " + str(errors[0]))
    sources = [row["src"].split("#", 1)[0].split("?", 1)[0] for row in after if row.get("src")]
    if any(source not in public_urls and not (allow_public_blobs and source.startswith("blob:"))
           for source in sources):
        raise GateFailure("a video did not use the staged pinned public library")
    if len(sources) > 1 and len(set(sources)) != len(sources):
        raise GateFailure("distinct clips are required but a public media source was reused")
    prior = {row["src"]: row["time"] for row in before}
    if not any(row.get("src") in prior and row["time"] > prior[row["src"]] + .15 for row in after):
        raise GateFailure("public video currentTime stalled")
    return f"{len(set(sources))} distinct public video(s); currentTime advanced"


def probe(page, url: str, public_urls: set[str], timeout_ms: int) -> str:
    runtime_errors, failed_assets, public_requests = [], [], []
    page.on("pageerror", lambda error: runtime_errors.append(str(error)))
    page.on("console", lambda message: runtime_errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: failed_assets.append(f"{response.status} {response.url}") if response.status >= 400 else None)
    page.on("request", lambda request: public_requests.append(request.url)
            if "/library/" in request.url and not request.url.endswith("manifest.json") else None)
    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    _start_real_controls(page)
    page.wait_for_function("() => document.querySelector('video') || [...document.querySelectorAll('iframe')].some(f=>{try{return f.contentDocument.querySelector('video')}catch(e){return false}})", timeout=timeout_ms)
    before = page.evaluate(VIDEO_STATE)
    page.wait_for_timeout(1200)
    after = page.evaluate(VIDEO_STATE)
    if failed_assets:
        raise GateFailure("missing asset: " + failed_assets[0])
    if runtime_errors:
        raise GateFailure("runtime error: " + runtime_errors[0])
    # Preserved Studios use their real file-import control.  Their wrapper fetches
    # admitted library clips and supplies those bytes as browser blob URLs; accepting
    # a blob therefore requires observing the corresponding local library request.
    return assess_progress(before, after, public_urls, allow_public_blobs=bool(public_requests))


def run(site: Path, executable: str | None = None, per_page=PER_PAGE_SECONDS, total=TOTAL_SECONDS) -> bool:
    local, external = classify_catalog()
    owners = validate_site(site, local)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    deadline, passed = time.monotonic() + total, True
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = silent_launch(playwright.chromium, executable_path=executable or browser_executable(),
                                    headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                for record in local:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        print(f"FAIL {record['slug']}: total {total}s timeout exhausted")
                        passed = False
                        continue
                    context = browser.new_context()
                    try:
                        origin = f"http://127.0.0.1:{server.server_port}/"
                        public = {uri.replace((site.resolve()).as_uri() + "/", origin) for uri in owners}
                        reason = probe(context.new_page(), origin + record["url"], public,
                                       int(min(per_page, remaining) * 1000))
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
    except (GateFailure, OSError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
