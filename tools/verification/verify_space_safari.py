#!/usr/bin/env python3
"""Drive the sessions space in real desktop Safari over WebDriver, with generated clips only.

For a hosted macOS runner: safaridriver opens a visible window. No private media is read. It checks that the
page starts, that pictures and sound run, that a held button and the keys move and stop, and that turning and a
fast drag cover real distance. Dimming by the flash limiter is measured and reported, and a control copy with
full-strength pictures and fast turning shows the measurement can move. Synthetic clips say nothing about how
much the real sessions dim.
"""
from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from simvltanea.browser import space_files

SESSIONS = 30
# x, z, yaw, surface pairing
STARTS = [(0, 0, 0.0, 0), (2, -2, 3.1, 2)]
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
ARROW_RIGHT = "\ue014"
ERRORS = ("<script>window.errors=[];addEventListener('error',e=>errors.push(String(e.message)));"
          "addEventListener('unhandledrejection',e=>errors.push(String(e.reason)));</script>")
LOG = """const s = SimvltaneaSpace.state; window.rows = []; window.frames = 0; window.pointers = [];
const count = () => { window.frames += 1; requestAnimationFrame(count); }; requestAnimationFrame(count);
window.began = performance.now();
window.timer = setInterval(() => rows.push({level: s.level, yaw: s.yaw, x: s.x, z: s.z}), 100);
addEventListener('pointerdown', e => pointers.push(e.pointerType), true);"""
READ = """clearInterval(window.timer);
return {rows: window.rows, fps: window.frames / ((performance.now() - window.began) / 1000),
  limiter: SimvltaneaSpace.limiter.state(), pointers: window.pointers, errors: window.errors};"""
# Runs after the page's own frame callback, while the drawing buffer is still there.
LIT = """const done = arguments[arguments.length - 1];
requestAnimationFrame(() => {
  const stage = document.getElementById('space'), copy = document.createElement('canvas');
  copy.width = 72; copy.height = 54;
  const two = copy.getContext('2d', {willReadFrequently: true});
  two.drawImage(stage, 0, 0, 72, 54);
  const seen = two.getImageData(0, 0, 72, 54).data;
  const gl = stage.getContext('webgl2'), all = new Uint8Array(stage.width * stage.height * 4);
  gl.readPixels(0, 0, stage.width, stage.height, gl.RGBA, gl.UNSIGNED_BYTE, all);
  const share = data => { let lit = 0; for (let i = 0; i < data.length; i += 4)
    if (Math.max(data[i], data[i + 1], data[i + 2]) > 24) lit += 1; return lit / (data.length / 4); };
  done({copy: share(seen), drawn: share(all), level: SimvltaneaSpace.state.level});
});"""
# Where the picture is lost: bare WebGL, each video's state, the video in a 2D canvas and as a texture,
# detached as the page holds it and again attached to the document.
PROBE = """const done = arguments[arguments.length - 1];
const out = {bare: null, videos: []};
const tried = f => { try { return f(); } catch (e) { return `${e.name}: ${e.message}`; } };
const top = data => { let m = 0; for (let i = 0; i < data.length; i += 4) m = Math.max(m, data[i], data[i + 1], data[i + 2]); return m; };
const copied = source => { const c = document.createElement('canvas'); c.width = c.height = 32;
  const two = c.getContext('2d', {willReadFrequently: true}); two.drawImage(source, 0, 0, 32, 32);
  return top(two.getImageData(0, 0, 32, 32).data); };
const canvas = document.createElement('canvas'); canvas.width = canvas.height = 32;
const gl = canvas.getContext('webgl2');
const pixels = new Uint8Array(32 * 32 * 4);
gl.clearColor(1, 0.5, 0.25, 1); gl.clear(gl.COLOR_BUFFER_BIT);
gl.readPixels(0, 0, 32, 32, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
out.bare = {read: top(pixels), copy: tried(() => copied(canvas))};
const plain = document.createElement('canvas'); plain.width = plain.height = 64;
const paint = plain.getContext('2d'); paint.fillStyle = 'rgb(200,100,50)'; paint.fillRect(0, 0, 64, 64);
out.flat = {copy: tried(() => copied(plain)), texture: tried(() => texture(plain))};
const texture = source => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
  while (gl.getError() !== gl.NO_ERROR) {}
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
  const error = gl.getError(), f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
  const complete = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
  const w = source.videoWidth || source.width, h = source.videoHeight || source.height;
  const seen = new Uint8Array(32 * 32 * 4);
  if (complete) gl.readPixels(Math.max(0, (w >> 1) - 16), Math.max(0, (h >> 1) - 16), 32, 32, gl.RGBA, gl.UNSIGNED_BYTE, seen);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  return {error, complete, top: top(seen)}; };
const look = (video, i) => ({i, ready: video.readyState, width: video.videoWidth, paused: video.paused,
  time: video.currentTime, error: video.error && video.error.code, copy: tried(() => copied(video)), texture: tried(() => texture(video))});
const chosen = SimvltaneaSpace.videos.map((v, i) => [v, i]).filter(([v]) => v && !v.paused).slice(0, 3);
out.videos = chosen.map(([v, i]) => look(v, i));
for (const [v] of chosen) { v.style.cssText = 'position:fixed;left:0;top:0;width:2px;height:2px;opacity:0.01';
  document.body.appendChild(v); v.play().catch(() => {}); }
setTimeout(() => { out.attached = chosen.map(([v, i]) => look(v, i));
  requestAnimationFrame(() => { const stage = document.getElementById('space'), g = stage.getContext('webgl2');
    const all = new Uint8Array(stage.width * stage.height * 4);
    g.readPixels(0, 0, stage.width, stage.height, g.RGBA, g.UNSIGNED_BYTE, all);
    out.stage_top = top(all); out.stage_error = g.getError(); done(out); }); }, 1500);"""
HERE = "const s = SimvltaneaSpace.state; return {x: s.x, z: s.z, yaw: s.yaw};"


def make_clip(number: int, destination: pathlib.Path) -> None:
    """A moving picture with a tone; every third one is bright, so that turning changes what fills the view."""
    if number % 3 == 0:
        picture = "color=c=white:s=240x320:r=24:d=3,drawbox=x=20:y=20:w=80:h=120:color=black:t=fill"
    else:
        picture = f"testsrc2=s=240x320:r=24:d=3,hue=h={number * 37 % 360}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "lavfi", "-i", picture, "-f", "lavfi", "-i",
                    f"sine=frequency={150 + number * 23}:sample_rate=48000:duration=3", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest",
                    "-movflags", "+faststart", str(destination)], check=True, timeout=120)


def build_pages(site: pathlib.Path) -> None:
    clips = site / "clips"
    clips.mkdir(parents=True)
    payload = []
    for number in range(SESSIONS):
        clip = clips / f"{number:03d}.mp4"
        make_clip(number, clip)
        payload.append({"media": base64.b64encode(clip.read_bytes()).decode("ascii")})
    data = "globalThis.SPACE_DATA=" + json.dumps({"note": "Generated clips.", "sessions": payload}) + ";\n"
    for name in ("page", "control", "demo"):
        (site / name).mkdir()
        files = dict(space_files())
        files["space.html"] = files["space.html"].replace(b"<head>", b"<head>" + ERRORS.encode(), 1)
        if name == "control":
            for old, new in ((b"const PICTURE_GAIN = 0.55;", b"const PICTURE_GAIN = 1.0;"),
                             (b"const TURN_RATE = 1.2;", b"const TURN_RATE = 6;")):
                if old not in files["space.js"]:
                    raise SystemExit(f"control page: {old!r} is no longer in the page script")
                files["space.js"] = files["space.js"].replace(old, new)
        for filename, content in files.items():
            (site / name / filename).write_bytes(content)
        (site / name / "space-data.js").write_text("" if name == "demo" else data, encoding="utf-8")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Driver:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        value = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {"browserName": "safari"}}})
        self.session = f"/session/{value['sessionId']}"
        self.capabilities = value["capabilities"]

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)["value"]
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"{method} {path}: {error.read().decode(errors='replace')[:600]}") from None

    def run(self, script: str, *args):
        return self.call("POST", self.session + "/execute/sync", {"script": script, "args": list(args)})

    def wait(self, expression: str, seconds: float = 60):
        end = time.monotonic() + seconds
        while not self.run(f"return Boolean({expression});"):
            if time.monotonic() > end:
                raise RuntimeError(f"timed out: {expression}; errors {self.run('return window.errors;')}")
            time.sleep(0.25)

    def element(self, selector: str) -> dict:
        return self.call("POST", self.session + "/element", {"using": "css selector", "value": selector})

    def actions(self, *actions, pointer: bool = False):
        source = {"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}} if pointer else {
            "type": "key", "id": "keys"}
        self.call("POST", self.session + "/actions", {"actions": [{**source, "actions": list(actions)}]})

    def key(self, value: str, milliseconds: int):
        self.actions({"type": "keyDown", "value": value}, {"type": "pause", "duration": milliseconds},
                     {"type": "keyUp", "value": value})

    def hold(self, selector: str, milliseconds: int):
        self.actions({"type": "pointerMove", "duration": 0, "x": 0, "y": 0, "origin": self.element(selector)},
                     {"type": "pointerDown", "button": 0}, {"type": "pause", "duration": milliseconds},
                     {"type": "pointerUp", "button": 0}, pointer=True)

    def drag(self):
        """About 5 s of continuous movement, 60 px a step, sweeping 18 steps each way."""
        width, height = self.run("return [innerWidth, innerHeight];")
        left, y = max(20, width // 2 - 540), height // 2
        moves = [{"type": "pointerMove", "duration": 30, "x": left + 60 * min(n % 36, 36 - n % 36), "y": y}
                 for n in range(150)]
        self.actions({"type": "pointerMove", "duration": 0, "x": left, "y": y}, {"type": "pointerDown", "button": 0},
                     *moves, {"type": "pointerUp", "button": 0}, pointer=True)


def fresh(driver: Driver, url: str, start) -> None:
    opened = driver.call("POST", driver.session + "/window/new", {"type": "window"})["handle"]
    driver.call("DELETE", driver.session + "/window")  # a new window each time; the old page goes with its own
    driver.call("POST", driver.session + "/window", {"handle": opened})
    driver.call("POST", driver.session + "/window/rect", {"x": 0, "y": 0, "width": 1280, "height": 900})
    time.sleep(1)
    driver.call("POST", driver.session + "/url", {"url": url})
    driver.wait("globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0")
    driver.call("POST", driver.session + f"/element/{driver.element('#enter')[ELEMENT]}/click", {})
    driver.wait("SimvltaneaSpace.audio")
    x, z, yaw, pairing = start
    driver.run("Object.assign(SimvltaneaSpace.state, {x: arguments[0], z: arguments[1], yaw: arguments[2], "
               "pairing: arguments[3]});", x, z, yaw, pairing)
    time.sleep(2.5)


def measured(driver: Driver, action) -> dict:
    driver.run(LOG)
    action()
    read = driver.run(READ)
    rows = read["rows"]
    pairs = list(zip(rows, rows[1:]))
    return {"turned_radians": round(sum(abs(b["yaw"] - a["yaw"]) for a, b in pairs), 2),
            "travelled": round(sum(((b["x"] - a["x"]) ** 2 + (b["z"] - a["z"]) ** 2) ** 0.5 for a, b in pairs), 2),
            "below_half": round(sum(r["level"] < 0.5 for r in rows) / max(1, len(rows)), 3),
            "lowest": round(min((r["level"] for r in rows), default=1), 2), "fps": round(read["fps"], 1),
            "peak": read["limiter"]["peakTransitions"], "peak_red": read["limiter"]["peakRedTransitions"],
            "pointer_types": sorted(set(read["pointers"])), "errors": read["errors"]}


def check(driver: Driver, origin: str, out: pathlib.Path, failures: list, start_only: bool = False) -> dict:
    def expect(truth, message):
        if not truth:
            failures.append(message)

    report: dict = {"browser": {k: driver.capabilities.get(k) for k in
                                ("browserName", "browserVersion", "platformName")},
                    "starts": STARTS}
    url = f"{origin}/page/space.html"

    fresh(driver, url, STARTS[0])
    times = "return SimvltaneaSpace.videos.map(v => v.paused ? null : v.currentTime);"
    first, clock = driver.run(times), driver.run("return SimvltaneaSpace.context.currentTime;")
    time.sleep(1)
    second = driver.run(times)
    started = driver.run("return {voices: SimvltaneaSpace.audio.voices.filter(v => v.started).length, "
                         "undecoded: SimvltaneaSpace.silent, state: SimvltaneaSpace.context.state, "
                         "errored: SimvltaneaSpace.videos.filter(v => v.error).length, "
                         "size: [innerWidth, innerHeight], check_error: SimvltaneaSpace.checkError || null, note: document.getElementById('note').textContent};")
    started["advancing"] = sum(a is not None and b is not None and a != b for a, b in zip(first, second))
    started["clock_advanced"] = round(driver.run("return SimvltaneaSpace.context.currentTime;") - clock, 2)
    started["lit"] = driver.call("POST", driver.session + "/execute/async", {"script": LIT, "args": []})
    started["probe"] = driver.call("POST", driver.session + "/execute/async", {"script": PROBE, "args": []})
    report["start"] = started
    expect(started["lit"]["drawn"] > 0.01, "nothing bright was drawn")
    expect(started["lit"]["copy"] > 0.01, "the copy the flash check reads is black")
    expect(started["voices"] == SESSIONS and started["undecoded"] == 0, "not every sound started")
    expect(started["state"] == "running" and started["clock_advanced"] > 0.5, "audio clock is not running")
    expect(started["advancing"] > 0 and started["errored"] == 0, "pictures are not playing")
    expect("Pictures are off" not in started["note"], "the page could not check pictures for flashing")
    (out / "safari-entered.png").write_bytes(base64.b64decode(driver.call("GET", driver.session + "/screenshot")))

    if start_only:
        fresh(driver, f"{origin}/demo/space.html", STARTS[0])
        report["demo"] = driver.call("POST", driver.session + "/execute/async", {"script": LIT, "args": []})
        return report

    for name, selector, field in (("held-forward", "[data-move=forward]", "travelled"),
                                  ("held-turn", "[data-move=turnRight]", "turned_radians")):
        fresh(driver, url, STARTS[0])
        row = measured(driver, lambda: driver.hold(selector, 2500))
        released = driver.run(HERE)
        time.sleep(1)
        later = driver.run(HERE)
        row["drift_after_release"] = round(max(abs(later[k] - released[k]) for k in later), 3)
        row["selected_text"] = driver.run("return String(getSelection());")
        report[name] = row
        expect(row[field] > 1, f"{name}: the view did not move while held")
        expect(row["drift_after_release"] < 0.05, f"{name}: still moving after release")
        expect(row["selected_text"] == "", f"{name}: the hold selected text")

    scenarios = (("turn", lambda: driver.key(ARROW_RIGHT, 5500), "turned_radians", 3),
                 ("walk", lambda: driver.key("w", 4000), "travelled", 3),
                 ("fast-drag", driver.drag, "turned_radians", 3))
    for page in ("page", "control"):
        for name, action, field, least in scenarios:
            rows = []
            for number, start in enumerate(STARTS):
                fresh(driver, f"{origin}/{page}/space.html", start)
                rows.append(measured(driver, action))
                if page == "page":
                    expect(rows[-1][field] > least, f"{name} start {number}: {field} {rows[-1][field]}")
                    expect(rows[-1]["lowest"] >= 0.33 or rows[-1]["peak_red"] > 0,
                           f"{name} start {number}: dimmed under the floor")
                    expect(not rows[-1]["errors"], f"{name} start {number}: {rows[-1]['errors']}")
            report[name if page == "page" else f"control-{name}"] = rows
            print(page, name, json.dumps(rows), flush=True)

    def worst(prefix):
        rows = [r for name, *_ in scenarios for r in report[prefix + name]]
        return [round(sum(r["below_half"] for r in rows), 3), sum(r["peak"] for r in rows)]

    report["dimming"] = {"page_below_half_sum_and_peak_sum": worst(""), "control": worst("control-")}
    report["control_is_worse"] = any(c > p for p, c in zip(worst(""), worst("control-")))
    expect(report["control_is_worse"], "the control page measured no worse, so the dimming numbers prove nothing")
    report["slow_frames"] = any(r["fps"] < 20 for name, *_ in scenarios for r in report[name])
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=pathlib.Path, required=True, help="new folder for the report")
    parser.add_argument("--port", type=int, default=4723)
    parser.add_argument("--start-only", action="store_true", help="stop after the start check")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    build_pages(out / "site")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(out / "site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    safaridriver = subprocess.Popen(["safaridriver", "--port", str(args.port)])
    failures: list[str] = []
    report: dict = {}
    driver = None
    try:
        time.sleep(3)
        driver = Driver(args.port)
        driver.call("POST", driver.session + "/window/rect", {"x": 0, "y": 0, "width": 1280, "height": 900})
        report = check(driver, f"http://127.0.0.1:{server.server_address[1]}", out, failures, args.start_only)
    except Exception as error:  # the report must say where it stopped
        failures.append(f"{type(error).__name__}: {error}")
    finally:
        if driver:
            driver.call("DELETE", driver.session)
        safaridriver.terminate()
        server.shutdown()
    report["failures"] = failures
    (out / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("browser", "start", "demo", "held-forward", "held-turn", "dimming",
                                                  "control_is_worse", "slow_frames", "failures")}, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
