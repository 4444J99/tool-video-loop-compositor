# Studio deployment

The existing Cloudflare Pages project is `loop-compositor-studio`, connected to
`4444J99/tool-video-loop-compositor`. Its production branch is `main`.

Use these Git build settings:

| Setting | Value |
| --- | --- |
| Root directory | Repository root (empty) |
| Build command | `python3 -m tools.publishing.build_studio_site` |
| Build output directory | `var/site/deploy` |

The command uses Python's standard library and needs no package installation.
It stages the Studio files from the checked-out source and downloads only
the existing public library's manifest and listed clips. It never publishes the
repository root, archives, source material, tests, or build scratch files.
It also writes `build.json`, which holds only the commit the site was built from:
the checkout's `HEAD`, or `CF_PAGES_COMMIT_SHA` or `GITHUB_SHA` where the build
has no usable `.git`. The device check page (`check.html`) puts that commit in its
receipt; see [WebKit verification](WEBKIT_VERIFICATION.md#physical-iphone-the-device-check-page).

## Deterministic build and the site manifest

Package Verification independently builds the wheel, source distribution and
public-site zip twice from clean `git archive` exports outside the checkout. It
sets `SOURCE_DATE_EPOCH=946684800` (2000-01-01 00:00:00 UTC), uses no network,
and compares both the outer SHA-256 and every ordered archive member's bytes and
metadata. On a mismatch it reports the first member and field that changed. The
command emits a compact receipt bound to `HEAD`; CI keeps that receipt only in
its temporary directory and deletes both build trees rather than uploading
duplicate release archives:

```bash
python3 -m tools.verification.reproducible_release --receipt /tmp/reproducible-release.json
# Or also prove a built sdist matches the receipt's sdist SHA-256:
python3 -m tools.verification.reproducible_release --receipt /tmp/reproducible-release.json --check-sdist dist/*.tar.gz
```

Setuptools writes its transient staging mtime into the sdist, so the raw sdist is not reproducible. In `.github/workflows/package.yml`, `python -m tools.publishing.deterministic_sdist` stamps the uploaded sdist (`$PACKAGE_DIR/sdist/*.tar.gz`, build epoch 2000-01-01 UTC), rewriting timestamps only; `tools/verification/reproducible_release.py` calls the same `stamp_sdist` helper on its two clean builds and compares them unchanged. Package Verification then passes `--check-sdist "$PACKAGE_DIR"/sdist/*.tar.gz` to `tools.verification.reproducible_release`, verifying that the uploaded sdist is byte-identical to the `sdist` SHA-256 recorded in the receipt. Removing `stamp_sdist` from `tools/verification/reproducible_release.py` makes the two clean builds diverge, and removing `deterministic_sdist` from `.github/workflows/package.yml` makes the uploaded sdist diverge from the receipt build; in either case, the check fails with the differing member and field.

The build is deterministic: files are staged in a fixed order, nothing in the
output carries a build timestamp or an absolute path, and the only version stamp
is the source commit recorded in `build.json`. Building the same commit twice
into separate directories gives byte-identical sites, so a rebuild proves it
changed nothing it did not mean to.

Every build writes `manifest.json` at the site root: the commit plus, for every
published file except the manifest itself, its path, byte size and SHA-256.
Entries are sorted by path. It lists only files the site already publishes, and
no personal data.

Check any built or downloaded copy with:

```bash
python3 -m tools.verification.verify_site_manifest [DIR]
```

`DIR` defaults to `var/site/deploy`. The check recomputes every hash and fails
on a missing file, an extra file the manifest does not list, or a changed byte.
To verify a downloaded copy, unpack it and point the check at its root:

```bash
python3 -m tools.verification.verify_site_manifest ~/Downloads/site-copy
```

`verify_public_site` runs the same check as part of the public-site gate, so a
deploy cannot ship a site whose files no longer match its manifest.

The library is pinned to the immutable deployment
`https://158c6ce9.loop-compositor-studio.pages.dev/library/` and manifest SHA-256
`1f609598f0d7e6d84fe3ee53f9cbef1e17723aa4f833240ad4135905afdf6f89`:
580 logical clips with their original forward files and 580 prepared boomerang
variants, totaling 1,160 media files and 396,651,492 bytes, plus 580 Watch
posters (one JPEG still per clip, 2,504,138 bytes). The media files are
byte-for-byte those of the earlier `75cafe28` publication; the original forward
files remain intact at 70,480,365 bytes. Keep the pinned deployment
available because builds retrieve its public assets. The build verifies the
manifest digest, schema, clip sizes and content hashes, poster content hashes,
and the Pages 25 MiB per-file limit before assembling the output. Missing or
changed media fails the build.

For a local build, run the same command from the repository root. The output
must be absent or empty. To preserve a previous build, choose another directory:

```bash
python3 -m tools.publishing.build_studio_site --output var/site/release-check
```

After building, the read-only page check follows every internal link from the
site root, including every entry in the Iterations/version catalog and the
Process page. It requires a 200 response with the right content type, a title on
each HTML page, and a real target for every fragment. Each historical replay is
also loaded in silent headless Chromium; a console error or request to another
host fails the check. The command prints the URL, status, and byte count for
every response. It never deploys or uploads anything.

For the gate and CI, build into `site/` and run the offline form, which starts a
temporary loopback-only static server:

```bash
python3 -m tools.publishing.build_studio_site --output site
python3 -m tools.verification.verify_live_site --pages
```

Immediately after a deploy, run the same checks against the production origin:

```bash
python3 -m tools.verification.verify_live_site --pages --live
```

Use `--site-dir PATH` when an offline build is somewhere other than `site/`.

An intentional future library replacement requires a reviewed immutable source
URL and its manifest digest. The `--library-url` and `--manifest-sha256` options
allow checking that replacement before updating the pinned defaults.

Cloudflare's Git integration performs the asset upload within its build system.
This build does not require a direct-upload token or a client call to the Pages
asset-preflight API.

## Launch files

The build writes more files into the deploy directory, all derived from what
it has just staged (`tools/publishing/launch_files.py`), so they cannot drift
from the pages they describe. A file of the same name already in the staging
tree stops the build.

| File | What it does |
| --- | --- |
| `_headers` | Cloudflare Pages response headers, described below. |
| `404.html` | The page Pages serves, with status 404, for any path that does not exist. It uses the Studio's colours, carries its own Content-Security-Policy and links back to the Studio at `/`. |
| `robots.txt` | Allows every crawler and names the sitemap. Link-preview fetchers read the pages and `share-preview.png`. |
| `feed.xml` | An Atom 1.0 feed, newest first, with one entry per version in the Iterations catalog and one per dated section of `docs/PROCESS.md` (stable id from the slug, title, date, the text already on the site, absolute link). It is generated from that data, never from a second list, so a new version or process entry appears on the next build. Every page's `<head>` links it. |
| `versions.json` | A schema-versioned JSON export of the whole Iterations catalog for reuse in a README, a talk or another site: for every version, edition and milestone its `slug`, `kind`, `date`, `title`, `description`, `changed_from_previous`, `permalink`, `replay_url` and `still` (`url` and `alt`). Absolute URLs on the public origin only; `null` where a record has none (a milestone has no replay, and the preserved external websites have no still). Generated from the same catalog as `feed.xml` by `tools/publishing/versions_json.py`, byte-stable across rebuilds. |
| `sitemap.xml` | Every public page of the build (a page that says `noindex`, and `404.html`, are left out). `python3 -m tools.verification.verify_public_site` fails when a sitemap URL maps to no built file. The generator is `tools/publishing/site_feeds.py`. |
| `share-preview.png` | The 1200 x 630 image a shared link shows. |
| `previews/<page>.png` | The title card of every other public page, described under [Preview tags](#preview-tags). |

<a id="preview-tags"></a>

## Preview tags

The Studio pages (`index.html`, `watch.html`, `lab.html`, `workspace.html`,
`check.html`) write their own link-preview tags and share `share-preview.png`.
Every *other* public page of the build, the Iterations catalog, each version's
replay page, and any page added later (the versions, process and about pages),
gets its own, from `tools/publishing/page_previews.py`. The build finds those
pages by walking the staged tree, never from a list, so a new page is covered
without a change here. Pages kept byte for byte from the revision they preserve
(anything under an `original/` folder), `404.html` and any page marked
`noindex` are left alone.

Each page's `<head>` carries:

- `<meta name="description">`: the page's own, else its first paragraph of
  prose, else the project's one-line description;
- `<link rel="canonical">` and `og:url`, the page's absolute address on
  `https://loop-compositor-studio.pages.dev/` (a folder page is its folder);
- `og:type`, `og:site_name`, `og:title` (the page's `<title>`), `og:description`
  and the matching `twitter:title` and `twitter:description`;
- `og:image` and `twitter:image`, the absolute address of
  `previews/<page>.png`, with `og:image:type`, `og:image:width`,
  `og:image:height` and `og:image:alt`, and `twitter:card` set to
  `summary_large_image`.

The card is a plain 1200 x 630 PNG drawn at build time from the page's own
heading: the project name, then the heading, in a built-in bitmap font on the
Studio's background. It has no photograph, no clip and no text, time or location
chunk, and the same page always gives the same bytes. A page that already
carries a tag keeps it: the build adds only what is missing. The Iterations
catalog writes its tags in its own source, because the offline worker names the
cache by the content of that file.

`python3 -m tools.verification.verify_public_site` reads a Pages build back the
way a crawler does and fails a page with a missing tag, a relative URL, an
`og:url` that differs from the canonical link, or an image that is not a plain
1200 x 630 PNG. `python3 -m tools.verification.verify_studio_accessibility`
also audits these pages: see [Accessibility](#accessibility-of-the-public-pages).

<a id="accessibility-of-the-public-pages"></a>

## Accessibility of the public pages

The same command audits every public page outside the Studio in headless
Chromium, found by walking the built `site/` directory (pass `--site DIR` to
audit a build you already have; otherwise it builds one from a small fixture
library). Each page is opened at 1280 x 720 and 390 x 844, in a light and a dark
colour scheme, with every folded-away part open, and must pass: accessible names
and states, one `h1` and a `main` landmark, headings that start at `h1` and never
skip a level, every image with alt text (empty only for decoration), all text
inside a landmark, links whose words say where they go (and two links with the
same words go to the same place), Tab order that matches the document and its
reverse, a visible focus ring, and 4.5:1 text contrast (3:1 for large text and
icons). Under `prefers-reduced-motion: reduce` nothing may move: no running
animation or transition, no autoplaying media, no smooth scrolling. Any violation
fails the command. A site with no public page to audit fails too.

`_headers` sends to every path `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer` and a `Permissions-Policy` that denies the
accelerometer, camera, geolocation, gyroscope, magnetometer, microphone, payment
and USB features. No page uses them. Fullscreen and the clipboard stay at the
browser default because the Studio's fullscreen button and share-link copy use
them.

Every page that declares a Content-Security-Policy in a meta tag is sent the
same policy as a header, under both its file path and its Pages pretty URL
(`/watch` and `/watch.html`, `/` and `/index.html`). A browser enforces both
copies, so the header is never looser than the page. Preserved historical pages
that declare no policy are not given one they were never written against. A
page with two meta policies stops the build.

Content-addressed clips under `/library/clips/` (named by the SHA-256 prefix of
their bytes) are cached for a year as `immutable`. HTML pages, the historical
iterations and `library/manifest.json` are revalidated on every load
(`public, max-age=0, must-revalidate`). Other files keep the Pages default.
Pages joins a header repeated by two matching rules with a comma. The build
checks that no staged file receives the same header from two rules, and it
refuses more than the 100 rules Pages reads.

`watch.html` and `index.html` carry the link-preview tags: `description`, Open
Graph (`og:title`, `og:description`, `og:url`, `og:image` and its size and
alternative text) and a Twitter `summary_large_image` card. The description is
README.md's own one-line description, word for word. The image is drawn at build
time from the public library's manifest: four panels side by side, each a
vertical blend of one clip's palette tags, taking the first tagged clips in id
order. The Pages build has no FFmpeg, so the still is drawn from the manifest,
not decoded from video. Its PNG holds only image data, with no text, time, EXIF
or location chunk.

`tools/verification/test_launch_files.py` stages a site through this build and
checks each file, each header value, the policy comparison and that two builds
give the same bytes. `tests/test_launch_site_headers.py` serves the staged site
with its `_headers` applied and checks in headless Chromium that the Studio
plays four panels with no policy violation.

## Process timeline graphic

The Process page opens with one drawn timeline from TripTicks (2017) to the newest version, written by
`src/simvltanea/browser/process_graphic.py` as plain inline SVG (no script, font or image; the same bytes for the
same data). Its events come from `config/process-timeline.json` and its marks from the playable records of the
catalog; there is no second list. Events are numbered ticks above a time axis and link to their Process entries,
playable versions are marks below it, stacked by date, each linking to its catalog card. The axis is drawn to true
scale from the first 2026 event; the 2017 to 2026 gap is shown as a break marked "not to scale". The same geometry
is painted into `process-timeline.png` (1200 pixels wide, built by `render_png` in the same module and staged with the Studio files) for posting.
The graphic rides in the page's first load, so it counts toward the `catalog` budget of `iterations.html`.

## Offline worker and cache headers

Every build carries the Studio's offline worker (`sw.js`), its web app
manifest and icons (see [Install and offline](BROWSER_STUDIO.md#install-and-offline)).
`sw.js` lists the SHA-256 of every Studio file and a cache name derived from
them. Before publishing, the build checks that the staged files match the
worker exactly and refuses the build otherwise
(`offline worker does not match this build`), so a deploy cannot ship a worker
that keeps a stale build. `tools.verification.verify_public_site` runs the same
check (`check_offline_site`) on any site that carries `sw.js`.

The worker needs one header: `sw.js`, `offline.js`, `manifest.webmanifest`
and every HTML page must be revalidated on each request, never cached for a
fixed time. `_headers` (see [Launch files](#launch-files)) sends
`Cache-Control: public, max-age=0, must-revalidate` to all of them:

```text
/sw.js
  Cache-Control: public, max-age=0, must-revalidate
```

A longer `max-age` on `sw.js` would delay the next visit's update check. The
page also registers the worker with `updateViaCache: 'none'`, so the browser
bypasses its HTTP cache for the worker script either way.

## Direct-upload authentication

Pages asset endpoints require the project upload JWT, not an account API token.
Obtain it from
`GET /accounts/{account_id}/pages/projects/loop-compositor-studio/upload-token`,
then use that JWT as the Bearer credential on `/pages/assets/check-missing`,
`/pages/assets/upload`, and `/pages/assets/upsert-hashes`. Keep the JWT out of
logs, source files, and shell history.

During the November 2026 repair, the connector request path returned HTTP 403
even with a fresh project JWT. Sending the same JWT directly from the execution
environment to the asset-preflight endpoint returned HTTP 200. A connector
403 therefore did not establish that the project token itself was invalid.
The Git build path above avoids that client authentication exchange entirely.

The public library source also rejects the default `Python-urllib` User-Agent
with Cloudflare error 1010. The build identifies its requests with
`simvltanea-pages-build/1`; it retains TLS verification and inherited proxy
settings.

## Page weight and host budget

Visitors arrive from posts, on phones, over slow networks, so every built page is
held to a first-load budget and to the site's own host. After the build, run:

```bash
python3 -m tools.verification.verify_site_budget            # checks SITE_DIR
python3 -m tools.verification.verify_site_budget --site-dir var/site/release-check --measure
```

It prints every HTML page with its first-load bytes, the budget of its kind and the
number of files, heaviest first, then one line for each finding. The first-load
weight is the page plus everything it loads before interaction, followed through
stylesheets (`@import`, `url()`) and scripts (quoted names of site files that a
script can fetch). Clip media that only a script names is streamed after the visitor
acts and is not counted; links are not loads; contents of an inert `<template>` are
not loads; an explicit `fetch(...)`, `import(...)` or `.src =` names a load whatever
its extension; the offline worker is counted but the cache list inside it is not
followed, and only a script that another script registers with
`serviceWorker.register('...')` counts as the worker, whatever order the page lists
the two files in. The same command runs in CI
(`macOS WebKit playback` workflow) right after the site build.

A reference to any host other than the site's own (`loop-compositor-studio.pages.dev`
and its deployment subdomains) fails: web fonts, CDNs, analytics, embeds, an
`@import` or a protocol-relative `//host/...` URL. A host that is only named, never
loaded at first load (an XML namespace, an attribution link) is listed under
`hosts.allowed` with the reason. That
allowance is for names and links only: a `<script>`, stylesheet, image, frame,
media element, SVG image, CSS `url()`, or a literal handed to `fetch`, `import`,
`Worker` or `.src =` (including static `import ... from` and `export ... from`
specifiers) that loads from an allowed host fails too, even when it would run only
after a button press: the gate cannot tell when a script runs. A request built at run
time (a template literal such as `fetch(`data/${name}.json`)`) names no file the gate
can see, so it is not counted; keep such data out of the first load or name the file.
HTML character references are decoded before hosts are read, and a site with no HTML
page fails instead of passing.

### What the budget gate does not see

The gate reads the built HTML, CSS and scripts as text; it never runs a page. So it
cannot count or check:

- `srcset` candidates beyond the one a browser is assumed to download (the largest
  `w` or `x` descriptor); a display density may fetch another. Hosts in every
  candidate are still checked.
- `srcdoc` documents beyond the inline frame's own static references.
- media sources chosen at run time, and anything a script adds to the page after it
  loads (elements, `<base href>` changes, requests built from variables or template
  literals).

Those are covered by the rendered-page check, which runs every built page in headless
Chromium (offline worker blocked, no interaction) and records every request it makes:

```sh
python3 -m tools.verification.verify_rendered_budget            # checks SITE_DIR
python3 -m tools.verification.verify_rendered_budget --site-dir var/site/release-check --page watch.html
```

It sums the response bytes of the page and everything it loads, frames included, and fails above the
page kind's budget in `config/site-budget.json` (a kind may set `rendered_max_bytes` with a
`rendered_reason` when its pages load more than the static scan can see; the device check does,
because `check.js` mounts the Studio in an iframe). Any request to a host other than the site's own
origin fails, even for a host in `hosts.allowed`, and is aborted (WebSockets included) so nothing leaves the machine; a
failed request to the site's own origin fails too. Clip media is listed in its own column and is not
counted, as in the static gate, and the local server has no range support, so those byte counts are
whole files. The static scan remains the cheap first gate; the rendered check is the one that proves
what a page loads. It needs an installed Chromium (`PORTVS_BROWSER_EXECUTABLE` or Playwright's) and
exits 2 when none can be started. `preflight` runs it after the static budget.

Edge cases of the static scan that the rendered check now covers are not patched in the scan;
record any further ones on issue #465.

### Changing a budget on purpose

Budgets live in `config/site-budget.json`, one entry per kind of page, each with
`match` globs (the first kind that matches a page wins, and the last is a catch-all),
`max_bytes` and a `reason`. A kind may also list `also_loads`: documents its pages mount
on load through script (the front page frames `watch.html`), counted with everything
they load. The Iterations catalog also has a non-configurable 150 KiB (153,600-byte)
product ceiling in the verifier, so raising its JSON budget is itself a gate failure;
new per-version detail and media must remain deferred until requested. Do not raise a
budget to make a build pass: shrink the
asset (resize or recompress the image, drop the font, split the script) or, when the
extra weight is the point, say why.

1. Run `python3 -m tools.verification.verify_site_budget --measure` on the new build.
   It prints the budget each kind would get with 25% headroom, rounded up to 1 KiB.
2. Edit that kind's `max_bytes` and rewrite its `reason` so it names the change and
   the date, for example `"... Raised from 400 KiB to 512 KiB on 2027-01-10 for the
   new compare panel (about 90 KiB of script)."`. A new kind of page goes above the
   catch-all with its own entry. A new outside host goes under `hosts.allowed` with a
   reason that says why it is safe and when it loads.
3. Say in the pull request what grew and why it could not be smaller. The budget
   file and its reasons are reviewed like code.

## Prepared boomerang library

Build variants from the already admitted public library. The source manifest,
forward clip bytes, logical IDs, and public tags remain unchanged. Personal
uploads remain local to the browser and are not discovered by this command.
FFmpeg and ffprobe are required for preparation and verification; ordinary
Pages builds still use Python's standard library without those executables.

```bash
python3 -m tools.media.build_boomerangs \
    --library var/site/deploy/library \
    --out var/site/ecosystem-library --jobs 4
python3 -m tools.media.verify_boomerangs \
    --library var/site/ecosystem-library \
    --receipt var/proofs/boomerang-library.json --jobs 4
python3 -m tools.publishing.build_studio_site \
    --library var/site/ecosystem-library \
    --output var/site/ecosystem-preview
```

The preparation destination must not exist and must be outside its source.
A successful build atomically publishes the new directory after validating all
assets. The builder uses bounded encoder concurrency, strips copied container
metadata, and enforces the Pages 25 MiB asset limit. No repository archive or
unlisted file enters the deploy directory.

The default soundtrack runs forward on both visual legs. Use `--audio-mode
reverse` to reverse sound on the return leg. The default two-frame visual/audio
overlap uses quarter-sine audio curves with measured input headroom. Set
`--fade-frames 0` for the exact visual sequence `0..M-1,M-2..1`; no endpoint frame
is repeated. The normalized source has `M` frames at 30 fps, so an overlap of `K`
frames yields `2*M-2-K` output frames and exactly 1600 audio samples per output
frame before AAC encoding. Short or missing audio is padded without truncating
the video.

The manifest keeps schema `simvltanea.public-demo/1`. Each forward entry may add
`variants.boomerang`, containing its own content-addressed `id`, `file`, `bytes`,
dimensions, orientation, and `duration_seconds`, plus `fps`, `frame_count`, and
`seam_offset_seconds`. The original top-level ID remains the logical identity
used to avoid showing both variants as separate clips.

Forward and variant entries can carry `has_audio`, `lufs_integrated`,
`peak_dbfs`, `envelope_hz: 10`, and `rms_envelope`. RMS values are linear native
channel amplitude, taking the largest channel RMS in each 100 ms interval and
saturating at 1. Peak is measured decoded **sample peak**, not true peak. Silence
has zero envelopes and null peak/loudness; a clip too short for integrated LUFS
also has null loudness. Failed measurements reject the build instead of
inventing values. Neither silence nor codec padding becomes an active voice.

Verification checks content hashes, exact decoded frame timestamps/counts,
30/1 frame rates, and less than 1 ms difference between MP4 audio and video
presentation durations. AAC may still decode padded codec frames beyond the
container's edit duration. These checks do not establish gapless Safari looping;
continuous playback and audible seams require the browser/device proof too.

After uploading and verifying `ecosystem-preview`, pin its **immutable**
deployment library URL and manifest SHA-256 in `build_studio_site.py`. That makes
subsequent Git deployments fetch the same verified forward and boomerang assets.
Keep the pinned deployment available. Until that explicit pin change, the
default Git build continues using the earlier forward-only library.

## Rollback archive

When launching a canonical release candidate, make its already-built public-site
zip the rollback archive directly:

```sh
python3 -m tools.publishing.package_deployment --candidate var/packages/release-candidates/CANDIDATE
```

The command verifies the complete candidate, safely inspects the site zip, and
copies those exact zip bytes; it never rebuilds the site. The receipt binds the
candidate manifest digest, candidate source commit, and candidate public-site
digest. Verification of this pair must name the same candidate with
`--candidate CANDIDATE`, preventing a receipt from another candidate from being
substituted.

The earlier staged-directory workflow remains available after a site build
passes `python3 -m tools.verification.verify_site_manifest`:

```sh
python3 -m tools.publishing.package_deployment
```

This reads `var/site/deploy`, refuses a site whose manifest does not verify, a
dirty working tree, or a site built from a commit other than the checked-out
one, and writes into `var/packages/`:

- `simvltanea-site-<version>-<commit12>.zip`: public built assets only, sorted,
  with fixed timestamps and modes, so the same site gives the same bytes.
- `simvltanea-site-<version>-<commit12>.rollback.json`: schema
  `simvltanea.deployment-package/1` with the source commit, version, site
  manifest SHA-256, file count, archive size and archive SHA-256.

It re-extracts and verifies the archive before reporting success. It never
deploys or uploads anything. Keep both files together (outside the repository
history) for every launch.

### Restore and live check (manual; the tool performs no deployment)

1. Verify the pair and restore into a new, empty directory (include
   `--candidate CANDIDATE` for a candidate-bound receipt):
   `python3 -m tools.verification.verify_deployment_package ARCHIVE.zip ARCHIVE.rollback.json --candidate CANDIDATE --restore var/site/restore`.
   Verification rejects a changed archive, traversal or absolute paths, links,
   duplicate or extra files, and a site manifest that differs from the rollback
   manifest.
2. Confirm the restored tree: `python3 -m tools.verification.verify_site_manifest var/site/restore`.
3. Publish `var/site/restore` through the same Cloudflare Pages route you use
   for a launch, by hand.
4. Run the live check against the deployed address:
   `python3 -m tools.verification.verify_live_site --url URL --mirror var/site/live-check`, and confirm
   `/manifest.json` there carries the rollback manifest's `source_commit`.
