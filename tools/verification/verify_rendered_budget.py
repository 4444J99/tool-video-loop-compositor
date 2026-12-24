"""Hold the built public site to its page-weight and host budget as a real browser renders it.

``verify_site_budget`` reads the built files as text, so it cannot see ``srcset`` candidates beyond the largest,
``srcdoc`` documents, media sources chosen at run time, ``<base href>`` changes or anything a script adds. This check
serves the built site (``SITE_DIR`` or ``--site-dir``) on a local port, opens every HTML page in headless Chromium with
the offline worker blocked, lets it load without any interaction, and records every request the page and its frames
make. It then applies the same rules as the static gate, from ``config/site-budget.json``:

* the bytes of every response body the page received, summed, must not exceed the page's kind budget (the first kind
  whose ``match`` glob fits the page; ``also_loads`` is not needed, because a framed document is really loaded).
  Clip media (``.mp4``, ``.webm``, ``.mp3`` and the like) is streamed as the Studio plays and is not counted, exactly
  as in the static gate; it is reported in its own column. The local server does not honour range requests, so a
  clip's byte count here is its whole file and says nothing about what the host would send;
* a kind may carry ``rendered_max_bytes`` (with a ``rendered_reason``) when its pages load more than the static scan
  can see; the rendered check uses it in place of ``max_bytes``;
* every request must go to the site's own origin. A request to any other host fails, whether or not the host is in
  ``hosts.allowed``: that list covers links a visitor may follow, never a load. Foreign requests and WebSocket connections are aborted, so
  nothing leaves the machine.

``data:`` and ``blob:`` URLs are not network requests and are not counted. A request to the site's own origin that
fails (a missing file) is reported as a finding too, because a page that asks for something that is not there is
broken. A response whose size cannot be read, or that is still unread when the wait for it ends, is a finding as well:
a page is never passed on bytes nobody counted. Run ``python3 -m tools.verification.verify_rendered_budget`` after the site build; the exit status is
non-zero on any finding, and 2 when the browser could not be prepared.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

from tools.paths import SITE_DIR  # first: it puts src/ on sys.path for a checkout without an install
from simvltanea.browser import silent_launch
from tools.verification.verify_library_playback import Unprepared, browser_executable
from tools.verification.verify_site_budget import CLIP_MEDIA, config_path, kind_of, load_config
from tools.verification.verify_studio_accessibility import served

SETTLE_MS = 1500        # quiet time after the load event for requests made by scripts and frames
LOAD_TIMEOUT_MS = 30000
IDLE_TIMEOUT_MS = 15000
DRAIN_TIMEOUT_MS = 15000  # longest wait for requests still unmeasured after the settle time
DRAIN_STEP_MS = 50


def page_names(site: Path) -> list[str]:
    return sorted(p.relative_to(site).as_posix() for p in site.rglob("*.html"))


def body_size(request) -> int | None:
    """The bytes of a finished request's response body, or ``None`` when nothing can say how many there were.

    Chromium's own count is the data it had received less the headers. It can be zero or less for a response that did
    have a body, and it can be only the first part of one: Chromium stops counting an image at the piece that shows it
    cannot be decoded. So the count is never taken alone; the larger of it and the response's ``Content-Length`` (or,
    without one, the length of its body) is the answer.
    """
    try:
        counted = max(0, request.sizes()["responseBodySize"])  # a Playwright call: other handlers run while it waits
    except Exception:  # noqa: BLE001 - the response itself is asked next
        counted = 0
    try:
        response = request.response()
        if request.method == "HEAD" or response.status in (204, 304) or 300 <= response.status < 400:
            return counted
        declared = response.header_value("content-length")
        return max(counted, int(declared) if declared is not None else len(response.body()))
    except Exception:  # noqa: BLE001 - the caller reports a size nobody could read; the count alone may be a part
        return None


def render_page(browser, origin: str, page_name: str) -> dict:
    """Open one page and return what it requested on its own.

    The keys are ``bytes``, ``media_bytes``, ``requests`` (URL to bytes), ``foreign``, ``failed`` and ``unmeasured``.
    """
    local = urlsplit(origin).netloc
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    requests: dict[str, int] = {}
    media: dict[str, int] = {}
    foreign: list[str] = []
    failed: list[str] = []
    unmeasured: set[str] = set()

    def is_clip(request) -> bool:
        return request.resource_type == "media" or Path(urlsplit(request.url).path).suffix.lower() in CLIP_MEDIA

    def route(route_handle):
        url = route_handle.request.url
        if urlsplit(url).netloc == local:
            route_handle.continue_()
        else:
            foreign.append(url)
            route_handle.abort()

    inflight: set = set()  # local requests started and not yet measured (finished) or recorded (failed)

    def started(request):
        if urlsplit(request.url).netloc == local:
            inflight.add(request)

    def finished(request):
        if urlsplit(request.url).netloc != local:
            return
        clip = is_clip(request)
        into = media if clip else requests
        size = body_size(request)
        if size is None and not clip:
            unmeasured.add(request.url)
        into[request.url] = into.get(request.url, 0) + (size or 0)  # read and write with no call between them
        inflight.discard(request)

    def request_failed(request):
        if urlsplit(request.url).netloc == local:
            failed.append(f"{request.url} ({(request.failure or 'failed')})")
        inflight.discard(request)

    def response(resp):
        if urlsplit(resp.url).netloc == local and resp.status >= 400:
            failed.append(f"{resp.url} (HTTP {resp.status})")

    def socket(web_socket):
        # A WebSocket is not an HTTP request, so context.route never sees it; it is held to the same host policy.
        if urlsplit(web_socket.url).netloc == local:
            web_socket.connect_to_server()
        else:
            foreign.append(web_socket.url)
            # Do not call web_socket.close() here: with the pinned playwright 1.57.0 the sync close waits on the
            # same dispatcher that runs this route handler and never returns. Not connecting the routed socket to a
            # server already keeps the page from opening it, and the finding above records the foreign host.

    context.route("**/*", route)
    context.route_web_socket("**/*", socket)
    page.on("request", started)
    page.on("requestfinished", finished)
    page.on("requestfailed", request_failed)
    page.on("response", response)
    try:
        page.goto(f"{origin}/{page_name}", wait_until="load", timeout=LOAD_TIMEOUT_MS)
        try:
            page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        except Exception:  # noqa: BLE001 - a page that never goes idle (streaming) is measured at the timeout
            pass
        page.wait_for_timeout(SETTLE_MS)
        # A request a script made late may still be on the wire or be measured by now: close the context only once
        # every local request is counted (or failed), not after a fixed quiet time alone.
        waited = 0
        while inflight and waited < DRAIN_TIMEOUT_MS:
            page.wait_for_timeout(DRAIN_STEP_MS)
            waited += DRAIN_STEP_MS
        unmeasured.update(request.url for request in inflight if not is_clip(request))
    finally:
        context.close()
    return {"bytes": sum(requests.values()), "media_bytes": sum(media.values()), "requests": requests, "foreign": sorted(set(foreign)), "failed": sorted(set(failed)),
            "unmeasured": sorted(unmeasured)}


def rendered_budget(kind: dict) -> int:
    """A kind's ``rendered_max_bytes`` when it has one (a page that loads more than the static scan can see), else ``max_bytes``."""
    return kind.get("rendered_max_bytes", kind["max_bytes"])


def judge(page_name: str, result: dict, config: dict) -> list[str]:
    """The findings for one rendered page under ``config``."""
    kind = kind_of(page_name, config["kinds"])
    findings = []
    budget = rendered_budget(kind)
    if result["bytes"] > budget:
        findings.append(f"{page_name}: rendered first load {result['bytes']} bytes exceeds the {kind['name']} budget of "
                        f"{budget} ({len(result['requests'])} requests)")
    for url in result["foreign"]:
        findings.append(f"{page_name}: requests {url}, a host other than the site's own; hosts.allowed covers links, "
                        f"not loads")
    for item in result["failed"]:
        findings.append(f"{page_name}: request to the site's own origin failed: {item}")
    for url in result["unmeasured"]:
        findings.append(f"{page_name}: the size of {url} could not be read, so its bytes are not in the total")
    return findings


def check(site: Path, config: dict, executable: str | None = None, pages: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """Render ``pages`` (every page of ``site`` by default); return the table rows and the findings."""
    from playwright.sync_api import Error as PlaywrightError, sync_playwright

    names = pages if pages is not None else page_names(site)
    if not names:
        return [], [f"{site}: no HTML pages to render"]
    executable = executable or browser_executable()
    rows: list[dict] = []
    findings: list[str] = []
    with served(site) as origin, sync_playwright() as playwright:
        try:
            browser = silent_launch(playwright.chromium, executable_path=executable, headless=True,
                                    args=["--no-sandbox", "--disable-dev-shm-usage"])
        except PlaywrightError as error:
            raise Unprepared(f"Chromium could not start: {error}") from error
        try:
            for name in names:
                result = render_page(browser, origin, name)
                kind = kind_of(name, config["kinds"])
                rows.append({"page": name, "kind": kind["name"], "bytes": result["bytes"],
                             "requests": len(result["requests"]), "media": result["media_bytes"], "budget": rendered_budget(kind)})
                findings += judge(name, result, config)
        finally:
            browser.close()
    return sorted(rows, key=lambda row: -row["bytes"]), findings


def table(rows: list[dict]) -> str:
    lines = [f"{'bytes':>10}  {'budget':>10}  {'reqs':>5}  {'media':>10}  {'kind':<9} page"]
    lines += [f"{r['bytes']:>10}  {r['budget']:>10}  {r['requests']:>5}  {r['media']:>10}  {r['kind']:<9} {r['page']}" for r in rows]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site-dir", type=Path, default=Path(SITE_DIR), help="the built site (default: SITE_DIR)")
    parser.add_argument("--config", type=Path, default=None, help="budget file (default: config/site-budget.json)")
    parser.add_argument("--page", action="append", default=None, help="render only this page (repeatable)")
    args = parser.parse_args(argv)
    if not args.site_dir.is_dir():
        print(f"no built site at {args.site_dir}; run python3 -m tools.publishing.build_studio_site first")
        return 1
    config = load_config(args.config or config_path())
    try:
        rows, findings = check(args.site_dir, config, pages=args.page)
    except (Unprepared, RuntimeError, OSError) as error:
        print(f"rendered site budget: could not prepare the browser: {error}", file=sys.stderr)
        return 2
    print(table(rows))
    for finding in findings:
        print(finding)
    if findings:
        print(f"{len(findings)} rendered site budget finding(s)")
        return 1
    print("rendered site budget ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
