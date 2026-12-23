#!/usr/bin/env python3
"""Stage the SIMVLTANEA web studio: a static page of loops on their own clocks.

The studio is client-only and plays on load: built-in generative loops, recorded
in the browser, in a random family, panel count and order (``?seed=`` repeats a
roll), with each loop's own sound once the visitor first touches the page. A
visitor may drop their own videos (or a layout file); the page checks, hashes and
compiles them in the browser. The families and the counts each offers come from
``layouts.json``, the ``simvltanea.layout-bundle/2`` that ``layout_bundle_v2()``
builds. Files never leave the device. ``stage_studio(output)`` writes the flat, relative-URL site::

    index.html  shell.js  watch.html  iterations.html  process.html
    engineered-iterations.json  iterations.json
    support.js  runtime.js  compiler.js  studio.js  layouts.json  starting-points.json
    workspace.html  lab.html  lab_model.js  lab_engine.js  lab_ui.js  lab_audio.js
    lab_compiler.js  lab_layouts.js
    check.html  check.js
    manifest.webmanifest  apple-touch-icon.png  icon-192.png  icon-512.png  offline.js  sw.js

The last six install the Studio to a home screen and keep it working offline
(``browser_offline``); ``sw.js`` names a cache derived from every other file's bytes.
A public clip library (``library/manifest.json`` and ``library/clips/``) is added
beside these at deploy time by ``tools.publishing.stage_library_site``, never here.

The HTML shell lives here as a string constant because HTML and CSS files are
not permitted under ``src/``. Staging is deterministic and touches no network,
media or subprocess, so the same sources always yield the same bytes::

    python -m simvltanea.browser.browser_studio --output var/site/studio
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
from pathlib import Path

from independent_loop_compositor.version import get_version

from simvltanea.browser.layout_bundle import layout_bundle_v2
from simvltanea.browser.browser_lab import LAB_FILES, lab_files
from simvltanea.browser.browser_check import CHECK_FILES, check_files
from simvltanea.browser.browser_space import SPACE_FILES, space_files
from simvltanea.browser.browser_offline import HEAD_TAGS as OFFLINE_HEAD_TAGS, OFFLINE_FILES, offline_files
from simvltanea.browser.browser_starting_points import gallery_bytes as starting_points_gallery
from simvltanea.browser.browser_iterations import ENGINEERED_ITERATIONS
from simvltanea.browser.process_graphic import PNG_PATH as PROCESS_PNG_PATH, render_png as process_png
from simvltanea.browser.edition_diagrams import configuration_png, configuration_svg, diagram_path
from simvltanea.browser.browser_share_meta import SHARE_TITLE, WELCOME_LINE, feed_links, share_meta

HERE = Path(__file__).resolve().parent
STUDIO_TITLE = SHARE_TITLE
# WELCOME_LINE, the one line a first-time visitor reads, is README.md's own description, verbatim (a test holds
# them equal); browser_share_meta keeps it so link previews describe the page with the same words.
# The help overlay names the build. It comes from the one version source (pyproject.toml, through the
# installed metadata), read when the page is staged, so the page and `independent-loop-compositor --version` agree.
STUDIO_VERSION = get_version()
EDITION_DIAGRAM_FILES = tuple(path for item in ENGINEERED_ITERATIONS if item.get('configuration')
                              for path in (diagram_path(item['slug']), diagram_path(item['slug'], 'png')))
STUDIO_FILES = ('shell.js', 'watch.html', 'support.js', 'iterations.html', 'process.html', PROCESS_PNG_PATH, 'engineered-iterations.json',
                'iterations.json', 'index.html', 'runtime.js', 'compiler.js',
                'studio.js', 'layouts.json', 'starting-points.json', *EDITION_DIAGRAM_FILES, *LAB_FILES, *CHECK_FILES, *OFFLINE_FILES, *SPACE_FILES)

STYLE = '''
:root{color-scheme:dark;--bg:#0a0a0b;--fg:rgba(255,255,255,.88);--dim:rgba(255,255,255,.55);
--glass:rgba(20,20,23,.74);--edge:rgba(255,255,255,.09);--ease:cubic-bezier(.2,.7,.2,1)}
*{box-sizing:border-box}
html,body{margin:0;height:100%;overflow:hidden;background:var(--bg);color:var(--fg);
font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
[hidden]{display:none!important}
.visually-hidden{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;
clip:rect(0 0 0 0);clip-path:inset(50%);white-space:nowrap;border:0}
#studio{position:fixed;inset:0}
#studio.idle{cursor:none}
#frame,#stage,#preview,#ghost{position:absolute;inset:0}
#frame{z-index:0}
#bar,#corner,#start,#toast,#drop{z-index:2}
#about{z-index:4}
#stage{overflow:hidden;background:#000}
#stage:focus-visible{outline:none}
#preview,#ghost{pointer-events:none;opacity:0;transition:opacity 220ms var(--ease)}
#preview.on,#ghost.on{opacity:1}
#ghost.on{transition:none}
.loop{position:absolute;overflow:hidden;background:#000}
.loop video,.loop img,.loop canvas{width:100%;height:100%;display:block}
#preview canvas{object-fit:cover}
#bar,#corner{position:fixed;display:flex;align-items:center;gap:2px;padding:5px;border-radius:999px;
background:var(--glass);border:1px solid var(--edge);box-shadow:0 10px 40px rgba(0,0,0,.35);
-webkit-backdrop-filter:blur(18px) saturate(150%);backdrop-filter:blur(18px) saturate(150%);
transition:opacity 240ms var(--ease),transform 240ms var(--ease)}
#bar{left:50%;bottom:calc(16px + env(safe-area-inset-bottom));transform:translateX(-50%);width:max-content;
max-width:calc(100vw - 12px)}
#corner{top:calc(14px + env(safe-area-inset-top));right:calc(14px + env(safe-area-inset-right))}
.idle #bar{opacity:0;transform:translate(-50%,10px);pointer-events:none}
.idle #corner{opacity:0;transform:translateY(-10px);pointer-events:none}
.sep{width:1px;height:22px;margin:0 4px;background:var(--edge)}
button{font:inherit;color:var(--fg);background:transparent;border:0;border-radius:999px;width:44px;height:44px;flex:none;
padding:0;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;position:relative;
transition:background-color 160ms var(--ease),color 160ms var(--ease),opacity 160ms var(--ease)}
button:active{background:rgba(255,255,255,.16)}
button:disabled{opacity:.3;cursor:default;background:transparent}
button svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
:focus-visible{outline:2px solid #fff;outline-offset:2px}
#play svg .fill,#start svg .fill{fill:currentColor;stroke:none}
#play[data-state=playing] .when-paused,#play[data-state=paused] .when-playing{display:none}
#bar [role=group]{display:flex;align-items:center}
#panel-count{width:2ch;text-align:center;font-variant-numeric:tabular-nums;font-weight:500;color:#fff}
#families{display:flex}
#families button[aria-checked=true]{background:rgba(255,255,255,.17);color:#fff}
#families button[aria-checked=false]{color:var(--dim)}
#effects[aria-pressed=true]{background:rgba(255,255,255,.17);color:#fff}
.lab-link{color:var(--fg);text-decoration:none;font-size:12px;padding:0 12px;min-height:44px;display:inline-flex;align-items:center;
border-radius:999px;white-space:nowrap}
#sound{display:flex;align-items:center}
#volume,#panel-volume{width:0;opacity:0;margin:0;height:44px;accent-color:#fff;cursor:pointer;
transition:width 200ms var(--ease),opacity 200ms var(--ease),margin 200ms var(--ease)}
#panel-volume{accent-color:#bbb}
#sound:focus-within #volume,#sound:focus-within #panel-volume{width:84px;opacity:1;margin:0 8px 0 2px}
[data-sound=on] .s-off,[data-sound=on] .s-lock,[data-sound=off] .s-on,[data-sound=off] .s-lock,
[data-sound=locked] .s-on,[data-sound=locked] .s-off{display:none}
[data-sound=locked] #speaker::after{content:"";position:absolute;inset:6px;border-radius:999px;
border:1.5px solid rgba(255,255,255,.7);animation:pulse 2.4s var(--ease) infinite}
@keyframes pulse{0%{transform:scale(.8);opacity:.9}70%,100%{transform:scale(1.35);opacity:0}}
#help{font-weight:600;font-size:17px}
#start{position:fixed;left:50%;top:50%;width:88px;height:88px;transform:translate(-50%,-50%);display:none;
background:var(--glass);border:1px solid var(--edge);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px)}
#start svg{width:34px;height:34px}
.held #start{display:inline-flex}
.welcoming #start{display:none}
#toast{position:fixed;left:50%;bottom:calc(84px + env(safe-area-inset-bottom));transform:translate(-50%,6px);
max-width:min(92vw,32rem);padding:10px 16px;border-radius:14px;background:var(--glass);border:1px solid var(--edge);
-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);text-align:center;font-size:14px;opacity:0;
pointer-events:none;transition:opacity 200ms var(--ease),transform 200ms var(--ease)}
#toast.on{opacity:1;transform:translate(-50%,0)}
#about{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);width:min(88vw,22rem);margin:0;
padding:18px 20px;border-radius:18px;background:rgba(16,16,18,.9);border:1px solid var(--edge);
-webkit-backdrop-filter:blur(22px);backdrop-filter:blur(22px);box-shadow:0 20px 60px rgba(0,0,0,.5)}
#about{max-height:calc(100vh - 32px);overflow:auto}
#about p{margin:0 0 8px}#about p:last-of-type{color:var(--dim);font-size:13px}
#about a{color:inherit}
#about-check,#about-site{display:inline-flex;align-items:center;min-height:44px}
#about h2{font-size:14px;margin:12px 0 6px}
#key-list,#mode-list{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:0;font-size:13px}
#key-list dt,#mode-list dt{font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}
#key-list dd,#mode-list dd{margin:0;color:var(--dim)}
#mode-list{grid-template-columns:1fr;gap:0}#mode-list dd{margin:0 0 6px}
#mode-list dt[data-playing=true]::after{content:" \2014 playing"}
.loop[data-chosen=true]::after{content:"";position:absolute;inset:0;z-index:1;pointer-events:none;
box-shadow:inset 0 0 0 3px #fff,inset 0 0 0 5px rgba(0,0,0,.6)}
.loop[data-muted=true]::before{content:"muted";position:absolute;left:8px;top:8px;z-index:1;pointer-events:none;
padding:2px 8px;border-radius:999px;background:rgba(0,0,0,.6);color:#fff;font-size:12px}
.loop-build{position:absolute;right:8px;bottom:8px;z-index:1;pointer-events:none;padding:2px 8px;border-radius:999px;
background:rgba(0,0,0,.75);color:#fff;font-size:12px;font-variant-numeric:tabular-nums}
#about:focus-visible,dialog:focus-visible{outline-offset:-2px}
#filter-settings{color:var(--fg);background:rgba(16,16,18,.97);border:1px solid var(--edge);
border-radius:18px;padding:18px;width:min(92vw,24rem);max-height:82vh;overflow:auto;
box-shadow:0 20px 60px rgba(0,0,0,.5)}
#filter-settings::backdrop{background:rgba(0,0,0,.35)}
#filter-settings header{display:flex;align-items:center;justify-content:space-between;gap:8px}
#filter-settings h2{font-size:18px;margin:0}#filter-settings p{font-size:13px;color:var(--dim);margin:4px 0 14px}
#filter-settings fieldset{border:0;border-top:1px solid var(--edge);margin:10px 0;padding:10px 0 0}
#filter-settings legend{font-weight:600;padding:0 6px 0 0}
.filter-control{display:grid;grid-template-columns:1fr auto;gap:4px 12px;margin:8px 0}
.filter-control output{font-variant-numeric:tabular-nums;color:var(--dim)}
.filter-control input{grid-column:1/-1;width:100%;min-height:44px;margin:0;accent-color:#fff}
#fx-curve{background:#222;color:var(--fg);border:1px solid var(--edge);border-radius:8px;
font:inherit;padding:7px;width:100%;min-height:44px;margin-top:4px}
#fx-reset{width:auto;padding:0 14px;border:1px solid var(--edge)}
#clocking-settings{color:var(--fg);background:rgba(16,16,18,.97);border:1px solid var(--edge);
border-radius:18px;padding:18px;width:min(92vw,24rem);max-height:82vh;overflow:auto;
box-shadow:0 20px 60px rgba(0,0,0,.5)}
#clocking-settings::backdrop{background:rgba(0,0,0,.35)}
#clocking-settings header{display:flex;align-items:center;justify-content:space-between;gap:8px}
#clocking-settings h2{font-size:18px;margin:0}#clocking-settings p{font-size:13px;color:var(--dim);margin:4px 0 12px}
#clk-status{min-height:1.4em;color:var(--fg)!important}
.clk-check{display:flex;align-items:center;gap:8px;margin:10px 0}
#cycles{position:fixed;z-index:2;left:calc(14px + env(safe-area-inset-left));bottom:calc(76px + env(safe-area-inset-bottom));
width:min(22rem,calc(100vw - 28px));padding:10px 12px;border-radius:14px;background:rgba(12,12,14,.82);
border:1px solid var(--edge);font-size:12px;pointer-events:none}
#cycles-head{margin:0 0 6px;color:var(--fg)}
#cycles-list{list-style:none;margin:0;padding:0;display:grid;gap:4px}
#cycles-list li{display:grid;grid-template-columns:1.4em 1fr auto;gap:8px;align-items:center;font-variant-numeric:tabular-nums}
.cyc-bar{height:6px;border-radius:3px;background:rgba(255,255,255,.14);overflow:hidden}
.cyc-fill{display:block;height:100%;background:#fff}
.cyc-text{color:var(--dim);white-space:nowrap}
#export-settings{color:var(--fg);background:rgba(16,16,18,.97);border:1px solid var(--edge);
border-radius:18px;padding:18px;width:min(92vw,24rem);max-height:82vh;overflow:auto;
box-shadow:0 20px 60px rgba(0,0,0,.5)}
#export-settings::backdrop{background:rgba(0,0,0,.35)}
#export-settings header{display:flex;align-items:center;justify-content:space-between;gap:8px}
#export-settings h2{font-size:18px;margin:0}#export-settings p{font-size:13px;color:var(--dim);margin:4px 0 12px}
.export-field{display:grid;gap:4px;margin:10px 0}
.export-field input,.export-field select{background:#222;color:var(--fg);border:1px solid var(--edge);border-radius:8px;
font:inherit;padding:7px;width:100%;min-height:40px}
#export-progress{width:100%;height:8px;accent-color:#fff}
#export-status{min-height:1.4em;color:var(--fg)!important}
.export-actions{display:flex;gap:8px}
.export-actions button{width:auto;padding:0 16px;border:1px solid var(--edge)}
#export-start{background:rgba(255,255,255,.17);color:#fff}
#export-save{display:block;margin-top:10px;padding:10px 14px;border-radius:12px;background:rgba(255,255,255,.17);
color:#fff;text-decoration:none;text-align:center;overflow-wrap:anywhere}
#first-screen{position:fixed;z-index:3;left:calc(14px + env(safe-area-inset-left));top:calc(14px + env(safe-area-inset-top));
width:min(24rem,calc(100vw - 28px));max-height:calc(100vh - 120px);overflow:auto;display:flex;flex-direction:column;gap:10px}
#welcome{position:relative;padding:16px 18px 14px;border-radius:18px;
background:rgba(12,12,14,.9);border:1px solid var(--edge);box-shadow:0 20px 60px rgba(0,0,0,.5);
-webkit-backdrop-filter:blur(22px);backdrop-filter:blur(22px)}
#welcome-line{margin:0 34px 12px 0;color:#fff;font-size:16px;line-height:1.4}
#welcome-keys{display:grid;grid-template-columns:1fr auto;gap:6px 14px;margin:0 0 14px;font-size:14px}
#welcome-keys dt{color:var(--fg)}
#welcome-keys dd{margin:0;text-align:right;white-space:nowrap}
kbd{font:600 12px/1 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#fff;padding:3px 6px;border-radius:6px;
border:1px solid rgba(255,255,255,.4);background:rgba(255,255,255,.08)}
.welcome-actions{display:flex;flex-wrap:wrap;gap:8px}
.welcome-actions button{width:auto;padding:0 16px;border:1px solid rgba(255,255,255,.5);font-weight:500;color:#fff}
#welcome-play{background:#fff;color:#0a0a0b;border-color:#fff}
#welcome-note{margin:10px 0 0;font-size:13px;color:rgba(255,255,255,.74)}
#welcome-close{position:absolute;top:6px;right:6px;font-size:22px;line-height:1}
@media (max-width:900px){#first-screen{left:50%;transform:translateX(-50%);top:calc(76px + env(safe-area-inset-top))}}
@media (max-height:760px) and (max-width:900px),(max-height:620px){.noticed #welcome-keys{display:none}}
@media (max-height:800px){.noticed #welcome-touch{display:none!important}}
@media (max-height:900px) and (max-width:600px){.noticed #welcome-note{display:none}}
@media (max-height:520px){#first-screen{left:calc(14px + env(safe-area-inset-left));transform:none;top:calc(76px + env(safe-area-inset-top));
width:min(48rem,calc(100vw - 28px));max-height:calc(100vh - 160px);flex-direction:row;align-items:flex-start}
#first-screen>*{flex:1 1 0;min-width:0}#welcome{padding:12px 14px}#welcome-keys,#welcome-note,#welcome-touch{display:none!important}
#welcome-line{font-size:14px;margin-bottom:10px}.welcome-actions button{padding:0 12px}#safety{font-size:12px}}
.snug #welcome{padding:12px 14px}.snug #welcome-line{font-size:14px;margin-bottom:10px}
.snug .welcome-actions button{padding:0 12px}.snug #safety{font-size:12px;padding:10px 12px}
.snug #welcome-touch{gap:4px 10px;margin-bottom:10px;font-size:13px}
.cramped #welcome-keys,.cramped #welcome-touch,.cramped #welcome-note{display:none!important}
#welcome-touch{display:none;grid-template-columns:auto 1fr;gap:6px 14px;margin:0 0 14px;font-size:14px}
#welcome-touch dt{color:#fff;font-weight:600}#welcome-touch dd{margin:0;color:var(--fg)}
#gesture-list{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:0;font-size:13px}
#gesture-list dt{font-weight:600}#gesture-list dd{margin:0;color:var(--dim)}
#compositions{color:var(--fg);background:rgba(16,16,18,.97);border:1px solid var(--edge);
border-radius:18px;padding:18px;width:min(92vw,26rem);max-height:82vh;overflow:auto;
box-shadow:0 20px 60px rgba(0,0,0,.5)}
#compositions::backdrop{background:rgba(0,0,0,.35)}
#compositions header{display:flex;align-items:center;justify-content:space-between;gap:8px}
#compositions h2{font-size:18px;margin:0}#compositions h3{font-size:14px;margin:14px 0 6px}
#compositions p{font-size:13px;color:var(--dim);margin:4px 0 10px}
#compositions label{display:block;font-weight:600;margin:10px 0 4px}
.cmp-row{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.cmp-row input{flex:1 1 10rem;min-width:0;min-height:44px;background:#222;color:var(--fg);
border:1px solid var(--edge);border-radius:8px;font:inherit;padding:7px}
.cmp-wide{width:auto;padding:0 14px;border:1px solid var(--edge)}
#cmp-saved{list-style:none;margin:0;padding:0}
#cmp-saved li{display:flex;align-items:center;gap:4px}
#cmp-saved .cmp-open{flex:1;width:auto;justify-content:flex-start;padding:0 12px;border-radius:10px;
overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#library{color:var(--fg);background:rgba(16,16,18,.97);border:1px solid var(--edge);
border-radius:18px;padding:18px;width:min(92vw,34rem);max-height:82vh;overflow:auto;
box-shadow:0 20px 60px rgba(0,0,0,.5)}
#library::backdrop{background:rgba(0,0,0,.35)}
#library header{display:flex;align-items:center;justify-content:space-between;gap:8px}
#library h2{font-size:18px;margin:0}
#library p{font-size:13px;color:var(--dim);margin:4px 0 10px}
#lib-clips{list-style:none;margin:8px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:10px}
#lib-clips li{min-width:0;font-size:12px;color:var(--dim)}
#lib-clips img,#lib-clips .lib-blank{display:block;width:100%;aspect-ratio:16/10;object-fit:cover;border-radius:6px;background:#222}
#lib-clips li[data-playing=true] img,#lib-clips li[data-playing=true] .lib-blank{outline:2px solid #fff;outline-offset:1px}
#lib-clips .lib-name{display:block;margin-top:4px;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#cmp-start{list-style:none;margin:0;padding:0}
.cmp-start-open{display:block;min-height:44px;padding:8px 12px;border-radius:10px;color:var(--fg);text-decoration:none}
.cmp-start-name{display:block;font-weight:600}
.cmp-start-about{display:block;font-size:13px;color:var(--dim)}
#drop{position:fixed;inset:12px;border:1.5px dashed rgba(255,255,255,.6);border-radius:22px;display:none;
align-items:center;justify-content:center;background:rgba(0,0,0,.35);pointer-events:none}
#drop svg{width:56px;height:56px;fill:none;stroke:#fff;stroke-width:1.2;stroke-linecap:round}
.dragging #drop{display:flex}
@media (max-width:480px){#bar{padding:4px;gap:0}.sep{margin:0 2px}
#corner{gap:0;padding:4px;right:calc(8px + env(safe-area-inset-right));max-width:calc(100vw - 16px);
overflow-x:auto;overscroll-behavior-x:contain;scrollbar-width:none}#corner::-webkit-scrollbar{display:none}
.lab-link{padding:10px 4px;font-size:11px}
#families button[aria-checked=false]{display:none}
#sound:focus-within #volume,#sound:focus-within #panel-volume{width:72px;opacity:1;margin:0 6px 0 0}}
#safety{margin:0;padding:12px 14px;border-radius:14px;background:rgba(16,16,18,.88);
border:1px solid var(--edge);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);font-size:13px}
#safety h2{font-size:14px;margin:0 0 4px}.safety-text{margin:0 0 10px}
.safety-row{display:flex;gap:6px;flex-wrap:wrap}
.safety-row button,#about-calm{width:auto;padding:0 14px;border:1px solid var(--edge)}
#calm[aria-pressed=true],#about-calm[aria-pressed=true]{background:rgba(255,255,255,.17);color:#fff}
.calm [data-sound=locked] #speaker::after,.calm #speaker::after{animation:none}
#loading{position:fixed;z-index:2;left:50%;bottom:calc(84px + env(safe-area-inset-bottom));transform:translateX(-50%);
max-width:min(92vw,26rem);padding:8px 14px;border-radius:999px;background:var(--glass);border:1px solid var(--edge);
-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);font-size:13px;font-variant-numeric:tabular-nums;
text-align:center;pointer-events:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#loading-bar{display:block;height:3px;margin-top:6px;border-radius:999px;background:rgba(255,255,255,.18);overflow:hidden}
#loading-fill{display:block;height:100%;width:0;background:#fff}
.loading-shown #toast{bottom:calc(136px + env(safe-area-inset-bottom))}
#own-wait{position:fixed;z-index:3;left:50%;top:calc(16px + env(safe-area-inset-top));transform:translateX(-50%);
width:min(88vw,26rem);margin:0;padding:14px 16px;border-radius:18px;background:rgba(16,16,18,.94);
border:1px solid var(--edge);box-shadow:0 20px 60px rgba(0,0,0,.5);font-size:14px}
#own-wait p{margin:0 0 10px}#own-wait button{width:auto;padding:0 16px;border:1px solid rgba(255,255,255,.5);color:#fff}
#trouble{position:fixed;z-index:5;left:50%;top:50%;transform:translate(-50%,-50%);width:min(88vw,26rem);margin:0;
padding:18px 20px;border-radius:18px;background:rgba(16,16,18,.94);border:1px solid var(--edge);
box-shadow:0 20px 60px rgba(0,0,0,.5);font-size:15px}
#trouble h2{font-size:16px;margin:0 0 8px;color:#fff}#trouble p{margin:0 0 12px}
#trouble button{width:auto;padding:0 16px;border:1px solid rgba(255,255,255,.5);color:#fff}
#noscript{position:fixed;z-index:4;left:50%;top:50%;transform:translate(-50%,-50%);width:min(88vw,26rem);margin:0;
padding:18px 20px;border-radius:18px;background:rgba(16,16,18,.94);border:1px solid var(--edge)}
[data-unsupported=true] #bar,[data-unsupported=true] #corner,[data-unsupported=true] #first-screen{display:none}
@media (hover:hover){button:hover{background:rgba(255,255,255,.1);color:#fff}
.lab-link:hover,.cmp-start-open:hover{background:rgba(255,255,255,.1);color:#fff}#welcome-play:hover{background:#e6e6e6;color:#0a0a0b}
#sound:hover #volume,#sound:hover #panel-volume{width:84px;opacity:1;margin:0 8px 0 2px}}
#frame{touch-action:none;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
button,a,input,select{touch-action:manipulation;-webkit-tap-highlight-color:transparent}
#about,#first-screen,#filter-settings,#compositions{overscroll-behavior:contain}
@supports (height:100dvh){#about{max-height:calc(100dvh - 32px)}#filter-settings,#compositions{max-height:82dvh}}
@media (hover:none) and (pointer:coarse){#welcome-keys{display:none}#welcome-touch{display:grid}
#volume,#panel-volume{width:84px;opacity:1;margin:0 6px 0 2px}}
@media (max-width:600px),(hover:none) and (pointer:coarse){
#bar,#corner{flex-wrap:wrap;justify-content:center;border-radius:24px;gap:0;padding:4px;
max-width:calc(100vw - 16px - env(safe-area-inset-left) - env(safe-area-inset-right))}
#bar .sep{display:none}.lab-link{padding:0 6px}
#bar{bottom:calc(8px + env(safe-area-inset-bottom))}
#corner{top:auto;right:auto;left:50%;transform:translateX(-50%);width:max-content;
bottom:calc(var(--bar,52px) + 14px + env(safe-area-inset-bottom))}
.idle #corner{transform:translate(-50%,10px)}
#toast{bottom:calc(var(--dock,120px) + 10px)}
#first-screen{top:calc(10px + env(safe-area-inset-top));
max-height:calc(100vh - var(--dock,120px) - 20px - env(safe-area-inset-top))}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important}}
'''
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
# Same-origin scripts, layouts.json, the icons and the optional library/ only; every loop plays from a blob: URL
# made on this device.
CONTENT_SECURITY_POLICY = ("default-src 'none'; script-src 'self'; connect-src 'self'; media-src blob:; "
                           f"img-src blob: 'self'; style-src 'sha256-{STYLE_HASH}'; manifest-src 'self'; base-uri 'none'; form-action 'none'")


def _icon(body: str) -> str:
    return f'<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">{body}</svg>'


PLAY_ICON = ('<path class="fill when-paused" d="M8 5.5v13l10.5-6.5z"/>'
             '<rect class="fill when-playing" x="7" y="5.5" width="3.6" height="13" rx="1"/>'
             '<rect class="fill when-playing" x="13.4" y="5.5" width="3.6" height="13" rx="1"/>')
ICONS = {
    'play': _icon(PLAY_ICON),
    'start': _icon('<path class="fill" d="M8 5.5v13l10.5-6.5z"/>'),
    'shuffle': _icon('<path d="M3 7h3.2c2.4 0 3.7 1.2 5 3.5l1.6 3c1.3 2.3 2.6 3.5 5 3.5H21"/>'
                     '<path d="M3 17h3.2c1.5 0 2.6-.5 3.5-1.4M14.3 8.4c.9-.9 2-1.4 3.5-1.4H21"/>'
                     '<path d="M18 4l3 3-3 3M18 14l3 3-3 3"/>'),
    'fewer': _icon('<path d="M6 12h12"/>'),
    'more': _icon('<path d="M12 6v12M6 12h12"/>'),
    'speaker': _icon('<path d="M4 9.5h3l5-4v13l-5-4H4z"/>'
                     '<path class="s-on" d="M15.5 9a4.2 4.2 0 0 1 0 6M18 6.5a7.8 7.8 0 0 1 0 11"/>'
                     '<path class="s-off" d="M16 9.5l5 5M21 9.5l-5 5"/>'
                     '<path class="s-lock" d="M16.5 12h.01M19.5 12h.01"/>'),
    'add': _icon('<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10.5l5-3v9l-5-3"/>'
                 '<path d="M9.5 9.5v5M7 12h5"/>'),
    'fullscreen': _icon('<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>'),
    'export': _icon('<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/>'),
    'drop': _icon('<path d="M12 5v14M5 12h14"/>'),
    'library': _icon('<path d="M3.5 7a1 1 0 0 1 1-1h4.3l2 2h8.7a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1z"/>'
                     '<path d="M10.5 11.5v4.5l3.8-2.25z"/>'),
    'compositions': _icon('<path d="M6.5 3.5h11a.5.5 0 0 1 .5.5v16.5l-6-4-6 4V4a.5.5 0 0 1 .5-.5z"/>'),
}

INDEX_HTML = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="''' + CONTENT_SECURITY_POLICY + '''">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#0a0a0b">
''' + share_meta('watch.html') + '''
''' + feed_links() + '''
''' + OFFLINE_HEAD_TAGS + '''
<title>''' + STUDIO_TITLE + '''</title>
<style>''' + STYLE + '''</style>
</head>
<body>
<main id="studio">
<h1 class="visually-hidden">SIMVLTANEA studio</h1>
<div id="frame">
<div id="stage" role="region" aria-label="Loops playing at once"></div>
<div id="preview" aria-hidden="true"></div>
<div id="ghost" aria-hidden="true"></div>
</div>
<div id="first-screen">
<section id="welcome" aria-labelledby="welcome-line">
<p id="welcome-line">''' + WELCOME_LINE + '''</p>
<dl id="welcome-keys" aria-label="Controls that matter">
<dt>Shuffle</dt><dd><kbd>R</kbd></dd>
<dt>Fewer or more panels</dt><dd><kbd>← →</kbd></dd>
<dt>Sound on or off</dt><dd><kbd>M</kbd></dd>
<dt>Every key</dt><dd><kbd>?</kbd></dd>
</dl>
<dl id="welcome-touch" aria-label="Touch"></dl>
<div class="welcome-actions">
<button id="welcome-play" type="button">Play with sound</button>
<button id="welcome-own" type="button" aria-describedby="welcome-note">Use your own videos</button>
</div>
<p id="welcome-note">Pick or drop video files. They never leave this device.</p>
<button id="welcome-close" type="button" aria-label="Close welcome">×</button>
</section>
<aside id="safety" aria-labelledby="safety-title">
<h2 id="safety-title">Flashing</h2>
<div class="safety-text">Several fast loops at once can flash. This page measures the picture and softens it to stay under three
flashes a second. Calm mode makes no automatic changes, crossfades slowly and allows at most one.</div>
<div class="safety-row"><button id="calm" type="button" aria-pressed="false" aria-keyshortcuts="C">Calm mode</button>
<button id="safety-ok" type="button">OK</button></div>
</aside>
</div>
<div id="corner" role="toolbar" aria-label="Page">
<a class="lab-link" href="./#compose" target="_top" aria-label="Open Composition Workspace">Compose</a>
<a class="lab-link" id="space-link" href="./space.html" target="_top" aria-label="Open the sessions space">Space</a>
<button id="activity" type="button" aria-label="Hold changes" aria-pressed="false" title="Hold changes" aria-keyshortcuts="H">∞</button>
<button id="effects" type="button" aria-label="Filters" aria-pressed="true" title="Filters on" aria-keyshortcuts="E">ƒx</button>
<button id="filter-tune" type="button" aria-label="Filter settings" aria-haspopup="dialog"
aria-controls="filter-settings" aria-expanded="false" title="Filter settings" aria-keyshortcuts="T">☷</button>
<button id="clocking-open" type="button" aria-label="Clocking" aria-haspopup="dialog" aria-controls="clocking-settings"
aria-expanded="false" title="Clocking: rates and phases" aria-keyshortcuts="G">◷</button>
<button id="loop-mode" type="button" aria-label="Play forward loops" title="Boomerang loops" aria-keyshortcuts="B" hidden>↔</button>
<button id="library-open" type="button" aria-label="Your library" aria-haspopup="dialog"
aria-controls="library" aria-expanded="false" title="Play a folder of your own clips" aria-keyshortcuts="O">''' + ICONS['library'] + '''</button>
<button id="compositions-open" type="button" aria-label="Compositions" aria-haspopup="dialog"
aria-controls="compositions" aria-expanded="false" title="Save, open or share" aria-keyshortcuts="S">''' + ICONS['compositions'] + '''</button>
<button id="export" type="button" aria-label="Export video" aria-haspopup="dialog" aria-controls="export-settings"
aria-expanded="false" title="Export video" aria-keyshortcuts="V">''' + ICONS['export'] + '''</button>
<button id="fullscreen" type="button" aria-label="Full screen" aria-keyshortcuts="F">''' + ICONS['fullscreen'] + '''</button>
<button id="help" type="button" aria-label="About this page" aria-expanded="false" aria-controls="about" aria-keyshortcuts="?">?</button>
</div>
<section id="own-wait" aria-label="This composition needs your videos" hidden>
<p id="own-wait-text"></p>
<button id="own-wait-pick" type="button">Choose the videos</button>
</section>
<section id="trouble" role="status" aria-live="polite" aria-labelledby="trouble-title" hidden>
<h2 id="trouble-title">The studio cannot start</h2>
<p id="trouble-text"></p>
<button id="trouble-retry" type="button" hidden>Try again</button>
</section>
<button id="start" type="button" aria-label="Play">''' + ICONS['start'] + '''</button>
<div id="bar" role="toolbar" aria-label="Controls">
<button id="play" type="button" aria-label="Pause" data-state="playing" aria-keyshortcuts="Space">''' + ICONS['play'] + '''</button>
<button id="shuffle" type="button" aria-label="Shuffle" aria-keyshortcuts="R">''' + ICONS['shuffle'] + '''</button>
<span class="sep" aria-hidden="true"></span>
<div role="group" aria-label="Panels">
<button id="fewer" type="button" aria-label="Fewer panels" aria-keyshortcuts="ArrowLeft ArrowDown -">''' + ICONS['fewer'] + '''</button>
<output id="panel-count" aria-live="off"></output>
<button id="more" type="button" aria-label="More panels" aria-keyshortcuts="ArrowRight ArrowUp +">''' + ICONS['more'] + '''</button>
</div>
<span class="sep" aria-hidden="true"></span>
<div id="families" role="radiogroup" aria-label="Layout"></div>
<span class="sep" aria-hidden="true"></span>
<div id="sound">
<button id="speaker" type="button" aria-label="Tap for sound" aria-keyshortcuts="M">''' + ICONS['speaker'] + '''</button>
<input id="volume" type="range" min="0" max="100" step="1" value="70" aria-label="Volume">
<input id="panel-volume" type="range" min="0" max="100" step="10" value="100" aria-label="Panel 1 volume"
title="Panel 1 volume" aria-keyshortcuts="J K">
</div>
<button id="add" type="button" aria-label="Add your own videos">''' + ICONS['add'] + '''</button>
<input id="files" class="visually-hidden" type="file" multiple tabindex="-1" aria-hidden="true"
accept="video/*,.mov,.mp4,.m4v,.webm,.json,application/json">
</div>
<dialog id="filter-settings" aria-labelledby="filter-title">
<header><h2 id="filter-title">Clip filters</h2><button id="fx-close" type="button" aria-label="Close filter settings">×</button></header>
<p>Each clip rises and recedes on its own. Set any effect to zero to bypass it.</p>
<fieldset><legend>Timing</legend>
<div class="filter-control"><label for="fx-attack">Rise</label><output id="fx-attack-value" for="fx-attack">1.2 s</output>
<input id="fx-attack" type="range" min="0.1" max="5" step="0.1" value="1.2"></div>
<label for="fx-curve">Curve</label><select id="fx-curve"><option value="linear">Linear</option><option value="smooth">Smooth</option></select>
<div class="filter-control"><label for="fx-tail">Waiting presence</label><output id="fx-tail-value" for="fx-tail">12%</output>
<input id="fx-tail" type="range" min="5" max="50" step="1" value="12"></div>
</fieldset>
<fieldset><legend>Sound</legend>
<div class="filter-control"><label for="fx-gain">Volume swell</label><output id="fx-gain-value" for="fx-gain">100%</output>
<input id="fx-gain" type="range" min="0" max="100" step="1" value="100"></div>
<div class="filter-control"><label for="fx-lowpass">Low-pass filter</label><output id="fx-lowpass-value" for="fx-lowpass">100%</output>
<input id="fx-lowpass" type="range" min="0" max="100" step="1" value="100"></div>
</fieldset>
<fieldset><legend>Image</legend>
<div class="filter-control"><label for="fx-brightness">Brightness swell</label><output id="fx-brightness-value" for="fx-brightness">100%</output>
<input id="fx-brightness" type="range" min="0" max="100" step="1" value="100"></div>
<div class="filter-control"><label for="fx-saturation">Color swell</label><output id="fx-saturation-value" for="fx-saturation">100%</output>
<input id="fx-saturation" type="range" min="0" max="100" step="1" value="100"></div>
<div class="filter-control"><label for="fx-blur">Blur</label><output id="fx-blur-value" for="fx-blur">2 px</output>
<input id="fx-blur" type="range" min="0" max="2" step="0.1" value="2"></div>
</fieldset>
<fieldset><legend>Panels together</legend>
<div class="filter-control"><label for="mix-listen">Listen to each other</label><output id="mix-listen-value" for="mix-listen">Off</output>
<input id="mix-listen" type="range" min="0" max="100" step="5" value="0" aria-describedby="mix-listen-about"></div>
<p id="mix-listen-about">A panel yields when another peaks. Off by default; saved with the composition.</p>
</fieldset>
<button id="fx-reset" type="button">Reset filters</button>
</dialog>
<dialog id="clocking-settings" aria-labelledby="clocking-title">
<header><h2 id="clocking-title">Clocking</h2><button id="clk-close" type="button" aria-label="Close clocking">×</button></header>
<p>Each panel's rate as a ratio of a master clock, and where in its cycle it starts. Sync locks the ratios exactly;
free lets a small drift slide the loops apart. Saved with the composition.</p>
<div class="export-field"><label for="clk-mode">Mode</label>
<select id="clk-mode"><option value="off">Off: each loop at its own length</option><option value="sync">Sync</option>
<option value="free">Free</option></select></div>
<div class="export-field"><label for="clk-master">Master rate</label>
<input id="clk-master" type="text" inputmode="decimal" autocomplete="off" spellcheck="false" aria-describedby="clk-master-about">
<small id="clk-master-about">1 is real time; 1/16 to 8.</small></div>
<div class="export-field"><label for="clk-cycle">Master cycle in seconds</label>
<input id="clk-cycle" type="text" inputmode="decimal" autocomplete="off" spellcheck="false"></div>
<div class="export-field"><label for="clk-ratios">Ratios, panel by panel</label>
<input id="clk-ratios" type="text" autocomplete="off" spellcheck="false" aria-describedby="clk-ratios-about">
<small id="clk-ratios-about">Cycles per master cycle, like 1, 3/2, 2. The list repeats over the panels.</small></div>
<div class="export-field"><label for="clk-phases">Phases, panel by panel</label>
<input id="clk-phases" type="text" autocomplete="off" spellcheck="false" aria-describedby="clk-phases-about">
<small id="clk-phases-about">Where each starts in its cycle, from 0 up to 1, like 0, 1/4; or even.</small></div>
<label class="clk-check"><input id="clk-phases-seeded" type="checkbox"> Seeded phases: drawn from the composition's seed</label>
<div class="export-field" id="clk-drift-row" hidden><label for="clk-drift">Drift, panel by panel</label>
<input id="clk-drift" type="text" autocomplete="off" spellcheck="false" aria-describedby="clk-drift-about">
<small id="clk-drift-about">A small change of rate, from -1/50 to 1/50, like 0, 1/200.</small></div>
<label class="clk-check" id="clk-drift-seeded-row" hidden><input id="clk-drift-seeded" type="checkbox"> Seeded drift: drawn from the composition's seed</label>
<div class="export-field" id="clk-dmax-row" hidden><label for="clk-dmax">Largest seeded drift</label>
<input id="clk-dmax" type="text" autocomplete="off" spellcheck="false" aria-describedby="clk-dmax-about">
<small id="clk-dmax-about">Each panel's drift lies between minus and plus this, from 1/1000 to 1/50, like 1/200.</small></div>
<label class="clk-check"><input id="clk-show" type="checkbox" aria-keyshortcuts="D"> Show where each loop is in its cycle</label>
<p id="clk-status" role="status" aria-live="polite"></p>
<div class="export-actions"><button id="clk-apply" type="button">Apply</button>
<button id="clk-off" type="button">Turn off</button></div>
</dialog>
<section id="cycles" aria-label="Where each loop is in its cycle" hidden>
<p id="cycles-head"></p>
<ol id="cycles-list"></ol>
</section>
<dialog id="export-settings" aria-labelledby="export-title">
<header><h2 id="export-title">Export video</h2><button id="export-close" type="button" aria-label="Close export">×</button></header>
<p>Renders the panels on screen, with their sound, into one video file on this device: MP4 where this browser can write it, else WebM. Nothing is uploaded.</p>
<div class="export-field"><label for="export-seconds">Length in seconds</label>
<input id="export-seconds" type="number" min="1" max="300" step="1" value="30" inputmode="numeric"></div>
<div class="export-field"><label for="export-shape">Shape</label>
<select id="export-shape"><option value="landscape">Landscape</option><option value="portrait">Portrait</option></select></div>
<div class="export-field"><label for="export-size">Size</label><select id="export-size"></select></div>
<p id="export-seed"></p>
<p id="export-format"></p>
<progress id="export-progress" max="1" value="0" aria-label="Export progress" hidden></progress>
<p id="export-status" role="status" aria-live="polite"></p>
<p id="export-flashes" aria-live="polite" hidden></p>
<div class="export-actions"><button id="export-start" type="button">Export</button>
<button id="export-cancel" type="button" hidden>Cancel</button></div>
<a id="export-save" href="#" download hidden></a>
</dialog>
<dialog id="compositions" aria-labelledby="compositions-title">
<header><h2 id="compositions-title">Compositions</h2><button id="cmp-close" type="button" aria-label="Close compositions">×</button></header>
<p>Which loops play in which panels, the seed, the play mode, filters and levels. The link and the file carry everything; nothing is stored anywhere else.</p>
<p id="cmp-unavailable" hidden>Layout files stay on this device, so a composition that uses one cannot be saved or shared.</p>
<p id="cmp-own" hidden>These clips are your own. Save, the link and the file name each clip only by a fingerprint of its bytes, never by its name, so the composition opens only where the same clips are present: choose or drop the same videos, or the folder that holds them, when it opens.</p>
<label for="cmp-name">Name</label>
<div class="cmp-row"><input id="cmp-name" type="text" maxlength="80" autocomplete="off" spellcheck="false">
<button id="cmp-save" class="cmp-wide" type="button">Save</button></div>
<label for="cmp-link">Link</label>
<div class="cmp-row"><input id="cmp-link" type="text" readonly>
<button id="cmp-copy" class="cmp-wide" type="button">Copy link</button></div>
<div class="cmp-row"><button id="cmp-download" class="cmp-wide" type="button">Download file</button>
<button id="cmp-open-file" class="cmp-wide" type="button">Open file</button>
<input id="cmp-file" class="visually-hidden" type="file" tabindex="-1" aria-hidden="true" accept=".json,application/json"></div>
<p id="cmp-status" role="status" aria-live="polite"></p>
<h3 id="cmp-start-title">Starting points</h3>
<p>Eleven compositions of the public library, each a different relationship between its loops.</p>
<p id="cmp-start-note" role="status" aria-live="polite" hidden></p>
<ul id="cmp-start" aria-labelledby="cmp-start-title"></ul>
<h3 id="cmp-saved-title">Saved in this browser</h3>
<ul id="cmp-saved" aria-labelledby="cmp-saved-title"></ul>
<p id="cmp-empty">Nothing saved yet.</p>
</dialog>
<dialog id="library" aria-labelledby="library-title">
<header><h2 id="library-title">Your library</h2><button id="lib-close" type="button" aria-label="Close your library">×</button></header>
<p>Play a folder of your own clips. They are read here, in this browser, and never uploaded.</p>
<div class="cmp-row"><button id="lib-folder" class="cmp-wide" type="button">Choose folder</button>
<button id="lib-files" class="cmp-wide" type="button">Choose files</button></div>
<input id="lib-folder-input" class="visually-hidden" type="file" multiple webkitdirectory tabindex="-1" aria-hidden="true">
<input id="lib-files-input" class="visually-hidden" type="file" multiple tabindex="-1" aria-hidden="true"
accept="video/*,.mov,.mp4,.m4v,.webm,.mkv">
<div id="lib-remembered" hidden><p id="lib-remembered-text"></p>
<div class="cmp-row"><button id="lib-reopen" class="cmp-wide" type="button">Reopen</button>
<button id="lib-forget" class="cmp-wide" type="button">Forget</button></div></div>
<p id="lib-memory"></p>
<p id="lib-status" role="status" aria-live="polite"></p>
<ul id="lib-clips" aria-label="Clips in your library"></ul>
</dialog>
<div id="about" role="dialog" aria-label="About" tabindex="-1" hidden>
<p>Loops on their own clocks, rising and receding in sound and image. ƒx toggles filters; ☷ adjusts them; ∞ holds changes; ↔ switches loop direction.
Flashing is held under three flashes a second; calm mode (C) makes no automatic changes and allows at most one.
<button id="about-calm" type="button" aria-pressed="false">Calm mode</button></p>
<p>Your videos never leave this device. Nothing is uploaded.
<a id="about-check" href="check.html" target="_top">Check this device</a>: one minute of four panels, with a receipt.</p>
<p><a id="about-site" href="about/" target="_top">About SIMVLTANEA</a>: what it does, its versions, process and guides.</p>
<h2 id="touch-title">Touch</h2>
<dl id="gesture-list" aria-labelledby="touch-title"></dl>
<h2 id="keys-title">Keys</h2>
<dl id="key-list" aria-labelledby="keys-title"></dl>
<h2 id="modes-title">Play modes: add <code>?mode=</code> and a name to the address</h2>
<dl id="mode-list" aria-labelledby="modes-title"></dl>
<p>Press ? for these keys at any time; Esc closes. <span id="studio-version">Version ''' + html.escape(STUDIO_VERSION) + '''</span></p>
</div>
<div id="toast" role="status" aria-live="polite"></div>
<div id="loading" role="status" aria-live="polite" hidden><span id="loading-text"></span>
<span id="loading-bar" aria-hidden="true"><span id="loading-fill"></span></span></div>
<noscript><p id="noscript">The studio needs JavaScript. Turn it on for this page, or open it in a current Chrome, Edge, Firefox or Safari.</p></noscript>
<div id="announcer" class="visually-hidden" role="status" aria-live="polite"></div>
<p id="runtime-note" hidden></p>
<div id="drop" aria-hidden="true">''' + ICONS['drop'] + '''</div>
</main>
<script src="support.js" defer></script>
<script src="compiler.js" defer></script>
<script src="runtime.js" defer></script>
<script src="studio.js" defer></script>
</body>
</html>
'''


from simvltanea.browser.browser_shell import (
    ENGINEERED_ITERATIONS_JSON, ITERATIONS_HTML, ITERATIONS_JSON, PROCESS_HTML, SHELL_HTML, SHELL_JS,
)

from simvltanea.browser.process_print import with_process_print


class StudioStagingError(ValueError):
    """The output directory cannot safely receive the studio."""


def studio_files() -> dict[str, bytes]:
    """Return the exact bytes of every staged file, keyed by its flat name."""
    layouts = json.dumps(layout_bundle_v2(), indent=2, ensure_ascii=False) + '\n'
    files = {
        'index.html': SHELL_HTML.encode(),
        'watch.html': INDEX_HTML.encode(),
        'shell.js': SHELL_JS.encode(),
        'iterations.html': ITERATIONS_HTML.encode(),
        'process.html': with_process_print(PROCESS_HTML).encode(),
        PROCESS_PNG_PATH: process_png(),
        'engineered-iterations.json': ENGINEERED_ITERATIONS_JSON.encode(),
        'iterations.json': ITERATIONS_JSON.encode(),
        'runtime.js': b'\n'.join((HERE / name).read_bytes() for name in
                                ('browser.audio.js', 'browser.mix.js', 'browser.clocking.js', 'browser.presence.js', 'browser.ecosystem.js',
                                 'browser.safety.js', 'browser.touch.js', 'browser.live.js')),
        'support.js': (HERE / 'browser.support.js').read_bytes(),
        'compiler.js': (HERE / 'browser.compiler.js').read_bytes(),
        # The export engine (globalThis.SimvltaneaExport), the boomerang builder (SimvltaneaBoomerang, which
        # reuses its encoders) and the play modes (SimvltaneaPlay, #285) run first, so the studio controller finds them.
        'studio.js': b'\n'.join((HERE / name).read_bytes() for name in
                                ('browser.export.js', 'browser.boomerang.js', 'browser.play.js', 'browser.studio.js')),
        'layouts.json': layouts.encode(),
        'starting-points.json': starting_points_gallery(),
        **{diagram_path(item['slug']): configuration_svg(item['configuration']) for item in ENGINEERED_ITERATIONS if item.get('configuration')},
        **{diagram_path(item['slug'], 'png'): configuration_png(item['configuration']) for item in ENGINEERED_ITERATIONS if item.get('configuration')},
        **lab_files(),
        **check_files(),
        **space_files(),
    }
    # The manifest, icons and offline worker come last: the worker lists every other file's digest.
    return {**files, **offline_files(files)}


def stage_studio(output: Path) -> None:
    """Write the flat studio into ``output``, creating it when absent.

    Only the declared Studio and Composition Workspace files are ever written. A directory holding anything
    else (including hidden files, subdirectories or symlinks) is refused before
    any byte is written, so staging cannot clobber or mix with foreign content.
    """
    output = Path(output)
    if output.is_symlink():
        raise StudioStagingError(f'studio output must not be a symlink: {output}')
    if output.exists() and not output.is_dir():
        raise StudioStagingError(f'studio output is not a directory: {output}')
    files = studio_files()
    if output.exists():
        foreign = sorted(entry.name for entry in output.iterdir()
                         if entry.name not in files or entry.is_symlink() or not entry.is_file())
        if foreign:
            raise StudioStagingError(
                f'studio output {output} contains entries stage_studio does not own: {", ".join(foreign)}; '
                'choose an empty directory or one holding only a previous studio')
    output.mkdir(parents=True, exist_ok=True)
    for name in STUDIO_FILES:
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != files[name]:
            target.write_bytes(files[name])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--output', type=Path, required=True, help='directory to receive the flat studio')
    args = parser.parse_args(argv)
    stage_studio(args.output)
    print(f'studio staged: {", ".join(STUDIO_FILES)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
