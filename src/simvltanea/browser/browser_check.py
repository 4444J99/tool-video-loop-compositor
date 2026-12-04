"""The device check page staged beside the Studio: one tap, four panels, a receipt (issue 231).

``check.html`` embeds the Studio itself (``watch.html``, same origin) playing four fixed panels of the
site's library, and ``check.js`` (``browser.check.js``) measures it on the device that opened it: frames,
sound per panel, stalls, orientation changes, media errors and whether the page stayed on screen. At the
end it shows each item in plain words and a receipt that ``tools.verification.verify_device_receipt``
checks. The page reads ``build.json`` (written by ``tools.publishing.build_studio_site``) for the commit
the site was built from; it sends nothing anywhere.

HTML lives here as a string constant because HTML and CSS files are not permitted under ``src/``.
"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK_FILES = ('check.html', 'check.js')
CHECK_TITLE = 'SIMVLTANEA device check'

CHECK_STYLE = '''
:root{color-scheme:dark;--bg:#0a0a0b;--fg:rgba(255,255,255,.9);--dim:rgba(255,255,255,.6);--edge:rgba(255,255,255,.14);
--pass:#8fd19e;--fail:#ff9b8f}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
#device-check{max-width:44rem;margin:0 auto;padding:16px 16px calc(24px + env(safe-area-inset-bottom))}
h1{font-size:20px;margin:0 0 8px}h2{font-size:16px;margin:20px 0 8px}
p{margin:0 0 10px}.dim{color:var(--dim);font-size:14px}
a{color:inherit}
#check-frame{display:block;width:100%;height:auto;aspect-ratio:16/9;max-width:calc(80vh * 16 / 9);margin:0 auto;border:1px solid var(--edge);border-radius:8px;background:#000}
@media (orientation:portrait){#check-frame{aspect-ratio:3/4;max-width:min(36rem,calc(70vh * 3 / 4))}}
#check-status{font-weight:600;min-height:1.45em}
#check-results{list-style:none;padding:0;margin:0}
#check-results li{padding:6px 0;border-bottom:1px solid var(--edge)}
#check-results li[data-passed=true] strong{color:var(--pass)}
#check-results li[data-passed=false] strong{color:var(--fail)}
#check-receipt{white-space:pre-wrap;word-break:break-all;font:12px/1.4 ui-monospace,Menlo,Consolas,monospace;
background:rgba(255,255,255,.06);border:1px solid var(--edge);border-radius:8px;padding:10px;margin:0 0 10px;
user-select:all;-webkit-user-select:all}
button{font:inherit;color:var(--fg);background:rgba(255,255,255,.1);border:1px solid var(--edge);border-radius:999px;
min-height:44px;padding:0 18px;cursor:pointer}
button:focus-visible,a:focus-visible{outline:2px solid #fff;outline-offset:2px}
[hidden]{display:none!important}
'''
CHECK_STYLE_HASH = base64.b64encode(hashlib.sha256(CHECK_STYLE.encode()).digest()).decode()
# Same-origin script, the embedded Studio and build.json only.
CHECK_CONTENT_SECURITY_POLICY = ("default-src 'none'; script-src 'self'; connect-src 'self'; frame-src 'self'; "
                                 f"style-src 'sha256-{CHECK_STYLE_HASH}'; base-uri 'none'; form-action 'none'")

CHECK_HTML = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="''' + CHECK_CONTENT_SECURITY_POLICY + '''">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#0a0a0b">
<meta name="robots" content="noindex">
<title>''' + CHECK_TITLE + '''</title>
<style>''' + CHECK_STYLE + '''</style>
</head>
<body>
<main id="device-check">
<h1>Device check</h1>
<p>Plays four panels of the library on this device for one minute and checks that every panel shows new frames,
is heard, never freezes and survives turning the screen. Turn the sound up, then tap the playing picture once.
While it runs, turn the phone sideways and back once and keep the page on screen.</p>
<p class="dim">Nothing is sent anywhere. At the end, copy the receipt and record it as the
WebKit verification guide describes. <a href="./">Back to the Studio</a></p>
<p id="check-status" role="status" aria-live="polite">Loading the Studio…</p>
<iframe id="check-frame" title="The Studio, playing four panels" allow="autoplay; fullscreen"></iframe>
<section id="check-done" aria-labelledby="check-results-title" hidden>
<h2 id="check-results-title">Results</h2>
<ul id="check-results"></ul>
<h2 id="check-receipt-title">Receipt</h2>
<pre id="check-receipt" aria-labelledby="check-receipt-title" tabindex="0"></pre>
<button id="check-copy" type="button">Copy receipt</button>
<span id="check-copied" role="status" aria-live="polite"></span>
</section>
</main>
<script src="check.js" defer></script>
</body>
</html>
'''


def check_files() -> dict[str, bytes]:
    """The exact bytes of the device check page and its script."""
    return {'check.html': CHECK_HTML.encode(), 'check.js': (HERE / 'browser.check.js').read_bytes()}
