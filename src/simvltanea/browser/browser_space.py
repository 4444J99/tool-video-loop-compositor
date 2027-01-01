"""The space mode: a static page where every session plays at once on its own implied cube.

``space-data.js`` is optional and private. It is built by ``tools.media.build_space`` beside a local copy of this
page and is never staged here, so a staged site shows demonstration tones only.
"""
from __future__ import annotations

from pathlib import Path

_HERE = Path(__file__).resolve().parent
SPACE_FILES = ('space.html', 'space.js')

SPACE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; media-src blob:; img-src 'self' data:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex">
<title>SIMVLTANEA space</title>
<style>
html,body{margin:0;height:100%;overflow:hidden;background:#000;color:#eee;font:14px/1.4 system-ui,sans-serif}
#space{position:fixed;inset:0;width:100%;height:100%;touch-action:none;cursor:grab}
#top{position:fixed;left:12px;right:12px;top:12px;pointer-events:none}
header{pointer-events:auto;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
header a{color:#eee}
button,select{font:inherit;color:#eee;background:#161618;border:1px solid #333;border-radius:999px;min-height:44px;padding:0 16px}
#enter{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);min-height:64px;padding:0 34px;font-size:18px}
#enter[hidden]{display:none}
nav{position:fixed;left:50%;bottom:calc(14px + env(safe-area-inset-bottom));transform:translateX(-50%);
display:grid;grid-template-columns:repeat(5,52px);gap:6px}
nav button{padding:0;touch-action:none;user-select:none;-webkit-user-select:none}
#note{position:fixed;left:12px;bottom:calc(120px + env(safe-area-inset-bottom));margin:0;color:#888;font-size:12px;pointer-events:none;max-width:24rem}
#stuck{margin:8px 0 0;color:#ccc;font-size:12px;max-width:24rem}
</style>
</head>
<body>
<canvas id="space" aria-label="Sessions projected around you. Drag to look. W A S D move, arrows turn."></canvas>
<div id="top"><header><a href="./" target="_top">Studio</a><span id="count"></span>
<label>Surfaces <select id="pairing"></select></label></header>
<p id="stuck" role="status"></p></div>
<button id="enter" type="button">Enter</button>
<p id="note"></p>
<nav aria-label="Move">
<button type="button" data-move="turnLeft" aria-label="Turn left">&#8634;</button>
<button type="button" data-move="left" aria-label="Step left">&#8592;</button>
<button type="button" data-move="forward" aria-label="Forward">&#8593;</button>
<button type="button" data-move="right" aria-label="Step right">&#8594;</button>
<button type="button" data-move="turnRight" aria-label="Turn right">&#8635;</button>
<span></span><span></span>
<button type="button" data-move="back" aria-label="Back">&#8595;</button>
</nav>
<script src="space-data.js"></script>
<script src="space.js"></script>
</body>
</html>
"""


def space_files() -> dict[str, bytes]:
    """Return the space shell and script for static staging."""
    script = b'\n'.join((_HERE / name).read_bytes() for name in ('browser.safety.js', 'browser.space.js'))
    return {'space.html': SPACE_HTML.encode('utf-8'), 'space.js': script}
