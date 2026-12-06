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
from tools.verification.verify_library_playback import Unprepared, browser_executable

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
    staged = {path.parent.name for path in (site / "iterations").glob("*/index.html")}
    catalog = {record["slug"] for record in local}
    if staged != catalog:
        omitted = staged - catalog
        missing = catalog - staged
        detail = (["staged replay omitted from catalog: " + ", ".join(sorted(omitted))] if omitted else [])
        detail += (["catalog replay page is missing: " + ", ".join(sorted(missing))] if missing else [])
        raise GateFailure("; ".join(detail))
    return owners


VIDEO_STATE = """() => {
 const rows=[]; const visit=w=>{for(const v of w.document.querySelectorAll('video')) {const src=v.currentSrc||v.src; rows.push({src,time:v.currentTime,paused:v.paused,error:v.error&&v.error.message,identity:w.__iterationPublicBlobSources?.get(src)||src});}
 for(const f of w.document.querySelectorAll('iframe')){try{visit(f.contentWindow)}catch(e){}}}; visit(window); return rows;
}"""

# Track the library URL through fetch -> Blob/File -> object URL.  A page-wide
# "some library request happened" exemption cannot prove which bytes a video plays.
PROVENANCE_SCRIPT = """() => {
 const sources=new WeakMap(), urls=new Map(); window.__iterationPublicBlobSources=urls;
 const originalFetch=window.fetch;
 window.fetch=async function(...args){const response=await originalFetch.apply(this,args); const source=response.url;
   if(source.includes('/library/')&&!source.endsWith('/manifest.json')){const blob=response.blob.bind(response); response.blob=async()=>{const value=await blob();sources.set(value,source);return value;};} return response;};
 const NativeFile=window.File; window.File=function(parts,name,options){const value=new NativeFile(parts,name,options); const source=parts.map(p=>sources.get(p)).find(Boolean);if(source)sources.set(value,source);return value;}; window.File.prototype=NativeFile.prototype;
 const create=URL.createObjectURL.bind(URL); URL.createObjectURL=value=>{const url=create(value),source=sources.get(value);if(source)urls.set(url,source);return url;};
}"""


def _start_real_controls(page, deadline: float) -> None:
    """Use visitor controls, including wrapper controls and same-origin preserved frames."""
    ready = """() => {let rows=[];const visit=w=>{for(const v of w.document.querySelectorAll('video')){const src=v.currentSrc||v.src;rows.push(!v.paused&&(src.includes('/library/')||!!w.__iterationPublicBlobSources?.get(src)));}for(const f of w.document.querySelectorAll('iframe'))try{visit(f.contentWindow)}catch(e){}};visit(window);return rows.length>0&&rows.every(Boolean)}"""
    while time.monotonic() < deadline:
        clicked = page.evaluate("""() => {window.__iterationClickedControls??=new WeakSet();let hit=false; const visit=w=>{for(const b of w.document.querySelectorAll('button')){
          if(!window.__iterationClickedControls.has(b)&&!b.disabled&&b.offsetParent!==null&&/^(load public clips|play|start|begin|enter)/i.test((b.textContent||b.getAttribute('aria-label')||'').trim())){window.__iterationClickedControls.add(b);b.click();hit=true;}}
          for(const f of w.document.querySelectorAll('iframe'))try{visit(f.contentWindow)}catch(e){}};visit(window);return hit;}""")
        page.wait_for_timeout(250 if clicked else 100)
        if page.evaluate(ready):
            return


def assess_progress(samples: list[list[dict]], public_urls: set[str]) -> str:
    after = samples[-1]
    if not after:
        raise GateFailure("no video element was created")
    errors = [row["error"] for row in after if row.get("error")]
    if errors:
        raise GateFailure("media error: " + str(errors[0]))
    sources = [row.get("identity", row["src"]).split("#", 1)[0].split("?", 1)[0] for row in after if row.get("src")]
    if any(source not in public_urls for source in sources):
        raise GateFailure("a video did not use the staged pinned public library")
    if len(sources) > 1 and len(set(sources)) != len(sources):
        raise GateFailure("distinct clips are required but a public media source was reused")
    advanced = False
    for earlier, later in zip(samples, samples[1:]):
        prior = {row["src"]: row["time"] for row in earlier}
        # A backwards jump is a loop wrap and is also positive proof of playback.
        advanced |= any(row.get("src") in prior and (row["time"] > prior[row["src"]] + .05 or
                        row["time"] < prior[row["src"]] - .05) for row in later)
    if not advanced:
        raise GateFailure("public video currentTime stalled")
    return f"{len(set(sources))} distinct public video(s); currentTime advanced"


def probe(page, url: str, public_urls: set[str], timeout_ms: int) -> str:
    runtime_errors, failed_assets = [], []
    # Chromium requests this browser decoration even though it is not a replay
    # asset.  Satisfy it locally so its 404 cannot become a console error.
    page.route("**/favicon.ico", lambda route: route.fulfill(status=204, body=""))
    page.on("pageerror", lambda error: runtime_errors.append(str(error)))
    page.on("console", lambda message: runtime_errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: failed_assets.append(f"{response.status} {response.url}")
            if response.status >= 400 and urlsplit(response.url).path != "/favicon.ico" else None)
    deadline = time.monotonic() + timeout_ms / 1000
    page.add_init_script(PROVENANCE_SCRIPT)
    remaining = lambda: max(1, int((deadline - time.monotonic()) * 1000))
    page.goto(url, wait_until="domcontentloaded", timeout=remaining())
    _start_real_controls(page, deadline)
    page.wait_for_function("() => document.querySelector('video') || [...document.querySelectorAll('iframe')].some(f=>{try{return f.contentDocument.querySelector('video')}catch(e){return false}})", timeout=remaining())
    samples = []
    for _ in range(5):
        samples.append(page.evaluate(VIDEO_STATE))
        if len(samples) < 5:
            page.wait_for_timeout(min(300, remaining()))
    if failed_assets:
        raise GateFailure("missing asset: " + failed_assets[0])
    if runtime_errors:
        raise GateFailure("runtime error: " + runtime_errors[0])
    # Preserved Studios use their real file-import control. Their wrapper supplies
    # fetched library bytes as blob URLs, whose identities the init script retained.
    return assess_progress(samples, public_urls)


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
    except (GateFailure, OSError, ValueError, ImportError, Unprepared) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
