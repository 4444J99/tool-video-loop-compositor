# Browser studio

The SIMVLTANEA studio is a static, client-only web page that is already playing
when it opens. It fills the screen with built-in generative loops, each on its
own clock, in a composition chosen by chance: accidents waiting to happen. The
first touch, click, or key press turns the sound on. Visitors may drop their own
videos onto the page, but they never have to. Nothing needs installing, and no
Python or FFmpeg is required.

## What happens on load

Each load rolls one composition:

- a family, **strips** or **authored**;
- a panel count that family offers (strips 1 to 12, authored 2 to 7);
- which loops play, distinct and in a random order;
- for strips, a zoom and a lateral jitter within the strips preset's ranges.

Every panel plays a real, distinct loop. The compiler's rule holds: nothing is
padded, repeated, or duplicated to fill a count.

With `prefers-reduced-motion: reduce`, the page starts in calm mode: it shows
the first frame of the composition, paused, behind a single large play button,
and makes no automatic changes once playing.

The first screen carries a plain warning that fast loops can flash, with the
calm mode switch beside it. Flashing is measured and held under three flashes a
second; see [Viewer safety](VIEWER_SAFETY.md).

With the public library deployed, a first load without `?seed=` or `&mix=`
looks for the nearest reproducible roll of four strips, so the library is
already playing in four panels.

## First visit

Over the playing field, a small card says what this is in one sentence, the
README's own description: "Reusable software for independently clocked
simultaneous audiovisual compositions." A test holds the card's sentence and
the README's first sentence equal. Below it are the four controls that matter,
with their keys: shuffle (R), fewer or more panels (← →), sound (M) and every
key (?). Two buttons follow:

- **Play with sound** turns the sound on and ensures the field plays. With
  reduced motion it starts the held field; while the card is up, it replaces
  the central play button, which the card would otherwise cover.
- **Use your own videos** opens the file picker. A note says the files never
  leave the device.

The card is the first tab stop. While it is up, the controls do not fade. Its
buttons,
its close button, Esc, a press anywhere else, a control key or adding files
dismiss it. Tab, Shift and ? leave it up. Focus moves to the play button,
or to **Add yours** after the picker, when it was inside the card. The
dismissal is stored on this device as `simvltanea.welcome` in `localStorage`.
`?welcome=1` shows the card again. Where storage is blocked, the card shows on
every visit and still dismisses.

The card shares one top-left column with the flashing notice, which sits
below it. On narrow screens the column sits below the top controls. When both
show on a short narrow screen, the card drops its key list. On short landscape
screens the two sit side by side and the card also drops its privacy note,
which the **?** overlay keeps. Neither overlaps the control bar or the top
controls, and the page never scrolls. Its text
keeps at least 4.5:1 contrast over a white or a black picture. The control
bar's icons keep at least 3:1. The card has no motion, so reduced motion
changes nothing about it.

## Controls

A small floating bar sits at the bottom of the screen, with full screen and
**?** in the top corner. Both fade after about three seconds without pointer
movement, never while the first-visit card is up, and come back on movement, a touch, or keyboard focus. Every icon has
an accessible name and a visible focus ring, and every target is at least 40
pixels (44 on wider screens).

| Control | Key | Effect |
| --- | --- | --- |
| Play / pause | Space | Pauses or resumes every loop together |
| Shuffle | R | Rolls a new composition with a short crossfade |
| Fewer / more panels | ← → (also ↓ ↑, − +) | Removes the last loop, or adds an unused one |
| Strips / authored | L | Switches family; the nearest count it offers is kept. Inside the layout group, arrows move between families |
| Speaker | M | Three states: tap for sound, sound on, muted by you |
| Volume | none | Master level; appears when the speaker is hovered or focused |
| Add yours | none | Opens the file picker for your own videos |
| Your library | O; Esc closes | Plays a folder or files of your own clips, read in this browser; see [Your own library](#your-own-library) |
| ∞ Hold changes | H | Holds the current loops, or lets the field evolve again |
| ↔ Loop direction | B | Boomerang or forward loops; shown only for a library with boomerang variants |
| ƒx Filters | E | Links each clip's audible and visible rise and fall; toggles the effect without restarting playback |
| ☷ Filter settings | T; Esc closes | Adjusts rise, curve, waiting presence, and separate sound and image effect strengths |
| ◷ Clocking | G; Esc closes | Sets each panel's rate as a ratio of a master clock and where in its cycle it starts; see [Clocking](#clocking) |
| Cycle display | D | Shows or hides where each panel's loop is in its cycle |
| Compositions | S; Esc closes | Saves, opens and shares the composition by name, link or file, and opens the [starting points](STARTING_POINTS.md); see [Studio compositions](STUDIO_COMPOSITIONS.md) |
| ⤓ Export video | V; Esc closes | Renders the composition on screen, with its sound, into one WebM file (see [Export a video](#export-a-video)) |
| Full screen | F | Enters or leaves full screen where the browser allows it |
| Calm mode | C | No automatic changes, no filters, slow crossfades, at most one flash a second; see [Viewer safety](VIEWER_SAFETY.md) |
| ? | ?; Esc closes | What this is, privacy, and the full list of keys; focus returns to where it was |
| A panel | N or . | Swaps that panel's loop for one not on screen |

### Panel keys

The panel keys act on one chosen panel. **1** to **9** choose panels one to
nine, **0** chooses the tenth, and **[** and **]** step to the previous or next
panel, so all twelve are reachable. A tapped panel also becomes the chosen one.

| Key | Effect |
| --- | --- |
| N or . | Next clip in the chosen panel: one it showed before and you stepped back from, else an unused clip |
| P or , | Previous clip in the chosen panel; a clip now on screen elsewhere is skipped, never duplicated |
| X | Mutes or unmutes only the chosen panel; a small "muted" label marks it |

The chosen panel is outlined only after a panel key has been used, and the
outline disappears at the next pointer press, so mouse and touch visitors see
no change. Per-panel mutes stay with their panel through clip changes and are
dropped when that panel is removed.

Messages appear as one short toast that dismisses itself, for example
"Authored: 7 panels." or a file refusal. Apart from the first-visit card,
nothing stays on screen as text.

## URL parameters

| Parameter | Effect |
| --- | --- |
| `?seed=<n>` | Repeats a roll exactly; `n` is a whole number up to 4294967295. The page writes the current seed into the address after every roll, so the address is shareable |
| `&mix=s3.7.1` | Written after hand edits (panel taps, count, family): the family's initial and the built-in loops by number. Together with the seed it reproduces the edited composition |
| `?seconds=<n>` | Length of one pass of the piece, in seconds (default 120). At the end it starts again |
| `?gen=1` | Plays the built-in loops even when a library is deployed, without requesting it |
| `&fx=0` / `&fx=1` | Bypasses / enables clip presence filters; reduced motion keeps them disabled |
| `&loop=forward` | Forward loops instead of boomerang loops, for a library with boomerang variants |
| `&evolve=0` | Holds the loops instead of letting the field evolve |
| `&vol=<0-100>` | Master level (default 70); written when the volume changes |
| `&mute=1.3` | Panels muted on their own, numbered from 1; written when a panel is muted or unmuted |
| `&listen=<1-100>` | How strongly the panels listen to each other; written when it is set |
| `&clock=sync` / `&clock=free` | Clocking on; with `cr`, `cycle`, `ratios`, `phases` and `drift` (see [Clocking](#clocking)), each left out at its default |
| `&name=<text>` | The composition's name; written when it is named in the Compositions dialog |

The address is always a composition: [Studio compositions](STUDIO_COMPOSITIONS.md)
describes its canonical form, the matching file and links from older versions.

See [continuous Studio playback](STUDIO_PLAYBACK.md#clip-presence-filters) for
the current resident lifecycle, filter envelope, and device verification boundaries.

## Clocking

Every loop keeps its own clock. Clocking (#238, **◷** or **G**) makes the
relationship between those clocks a control, with the same model as play states'
[clocking](../architecture/PLAY_MODES.md#clocking-tempo-relationships-between-loops):

| Setting | Meaning | Range | Default |
| --- | --- | --- | --- |
| Mode | Off: every loop plays at its own length, as without clocking. Sync: each panel plays at exactly master rate × ratio. Free: master rate × ratio × (1 + drift), so loops slide apart | off, sync, free | off |
| Master rate | The rate of a panel whose ratio is 1 | 1/16 to 8 | 1 |
| Master cycle | One master cycle, in seconds | 1/4 to 3600 | 4 |
| Ratios | Cycles each panel completes per master cycle, panel by panel, like `1, 3/2, 2` | 1/16 to 8 each | 1 |
| Phases | Where each panel starts in its cycle, like `0, 1/4`, or `even` (panel k of n at k/n) | 0 up to 1 each | 0 |
| Drift | Free only: a small change of each panel's rate, like `0, 1/200` | -1/50 to 1/50 each | 0 |

Lists repeat over the panels when they are shorter. Values are exact rationals with
a denominator of at most 1000. A panel's cycle is master cycle × master rate seconds
of its own clock, and its phase starts it that fraction of a cycle in. **Apply**
checks everything the way a composition file is checked and says what is wrong,
including a panel whose rate would leave 1/16 to 8, the range a browser plays.

When the clocking is applied, and when a composition opens with one, every panel
starts its clock at the same moment, once every panel shows a frame: each plays at
its rate from its phase. A clip that comes into a panel later (a shuffle, a panel
key, evolve) joins that panel's clock where it stands, at the panel's rate. A
panel's clock wraps at the end of its clip, as its loop does. Sound plays at the
same rate, with its pitch kept.

**D** (or the switch in the dialog) shows the cycle display: one row per panel with
a bar of where its clock is in its cycle, its ratio and the cycles completed, and in
sync mode how long until every panel is back at its starting phase (play_clock's
realignment interval). The display follows the clocks, computed exactly as
`tools.media.clock_display` computes them for a play state; it does not read the
video.

The clocking is saved with the composition and carried by its link (`clock`, `cr`,
`cycle`, `ratios`, `phases`, `drift`). The export plays each panel from its phase
at its rate. The Studio does not offer play states' `seeded` phases and drift;
every value is written out.

## Sound

Browsers refuse sound before a gesture, so the page starts with the silent
field: every video is muted and inline, which every browser lets autoplay. The
first click, tap, or key press on the page turns the sound on with no dialog.
The page then plays the same composition with the runtime's `spatial_loops`
mix: each loop's own audio, at about 1/√N each so twelve loops are no louder
than one, panned by panel position in landscape. M, or the speaker, mutes and
unmutes. A video element is unmuted only after that first gesture and only
while the speaker is on. The mix passes through a gentle limiter, so its peaks
stay well below clipping.

The built-in loops have generated voices in D major pentatonic. Each voice has
its own register and figure: soft pads, filtered-noise swells, plucks, bells,
and quiet granular ticks. Each voice is scheduled on its loop's clock, so it
repeats with the picture. Web Audio produces the voices, which feed the
runtime's per-loop pan and gain.

## Export a video

The ⤓ button, or V, opens the export dialog. It renders the composition on
screen, with its mixed sound, into one WebM file on this device. Nothing is
uploaded and the page keeps playing while it works.

| Setting | Choices |
| --- | --- |
| Length | 1 to 300 whole seconds (default 30) |
| Shape | Landscape or portrait; the dialog opens on the screen's shape |
| Size | 360p, 720p or 1080p at 16:9 (640 × 360 to 1920 × 1080, or the portrait sizes) |

A progress bar and a line of status follow the render: the sound first, then
"Frame n of total (p%)", then the file. Cancel stops it. When it finishes, a
**Save** link offers `simvltanea-<seed>-<width>x<height>-<seconds>s.webm` and
its size. Closing the dialog does not stop an export; reopening it shows the
progress again.

The export renders the composition rather than recording the screen:

- The studio compiles a plan for the chosen length with `compiler.js`, from the
  panels on screen, their layout family and the composition's seed. The seed
  sets each loop's starting phase (a whole frame within the loop) and the
  strips' slice windows.
- **Picture.** For every frame at 24 fps, each panel's video is seeked to the
  plan's time and drawn into its cell with the cell's fit, focal point, slice
  window and lateral jitter. Cells are painted in layout order with the same
  bleed and rounded corners as live playback (`rasterLayout`), so a layout
  file's presentation carries into the file. Built-in loops are drawn directly from their
  drawings at that time; the in-page recordings are not used. Frames are
  encoded as VP8 (VP9 where VP8 is missing) with WebCodecs, with a key frame
  every two seconds.
- **Sound.** Each panel's own audio plays for exactly the plan's spans in an
  `OfflineAudioContext`, at about 1/√N per loop, panned by panel position in
  landscape and centred in portrait. Built-in loops schedule their generated
  voices instead. The sound is rendered from a short lead-in before the start
  and that lead-in is cut, so a voice that began before a loop's starting phase
  is already sounding in the first second. A panel muted with X stays silent, and each panel keeps its
  own level (J, K) and its clip's loudness match. The mix passes through the
  same master bus as live playback, at the volume slider's level. The result is
  encoded as 48 kHz stereo Opus.
- **File.** Both streams are written into a WebM file by `browser.export.js`,
  with cues for seeking and no clock, random identifier or library version.

The same composition and seed give the same file, byte for byte, in the same
browser: nothing in the chain reads the clock or a random source, and every
mixing node in the offline sound sums at most two inputs, whose floating-point
sum does not depend on order. A different browser or version may encode
different bytes. The clip presence filters (ƒx) and the evolving field are
live behaviour and are not part of the export: each panel keeps its clip for
the whole length. Calm mode and the flash guard also act only on live playback
(see [Viewer safety](VIEWER_SAFETY.md)).

A browser that lacks a piece is told which, in one sentence, and the Export
button stays disabled: `VideoEncoder`, `VideoFrame`, `AudioEncoder`,
`AudioData`, `OfflineAudioContext`, a VP8 or VP9 encoder for the chosen size,
or an Opus encoder. Current Chrome, Edge and Firefox can export. Loops so short
that the plan would need more than 1,024 spans per panel are refused with a
request for a shorter length. `SimvltaneaStudio.exportComposition({seconds,
width, height})` runs the same export from script and resolves to the blob,
its name and its SHA-256.

`src/simvltanea/browser/test_browser_export.py` checks the pure helpers under
Node (limits, seeded phases, plan sampling, cell framing with the live bleed
and corners, panning, voices sounding at the starting phase, the summing ladder
and the WebM writer's structure). A dropped layout file with rounded, bleeding
cells also exports. It then exports headless at 160 × 90,
90 × 160 and 640 × 360, for one to three seconds. FFmpeg must read VP8 and Opus
at the requested size, length and frame count, with audible sound. The same
seed must give the same bytes in the same page and after a reload. The dialog
must show progress and offer the file, Cancel must stop an export, and a
browser without WebCodecs must be told so.

## Built-in loops

Twelve canvas drawings (drift, bands, sweep, grain, tide, lattice, orbit, bloom,
moire, aurora, weave, pulse) move in whole cycles of their own periods, from
2.5 to 5.25 seconds, so the last frame meets the first. At load the page draws
them live as the panels at once. Meanwhile `MediaRecorder` records each one,
once, from `canvas.captureStream()` into a local WebM or MP4 blob. The
recordings then fade in and play through `compiler.js` and `runtime.js` like
any other video loop.

Recording in the page keeps the studio to five small static files with no media
to stage, but it costs a few seconds of drawing after load and depends on
`MediaRecorder`. Where `MediaRecorder` or `captureStream` is missing, or every
recording fails, the live canvases stay as the panels and their voices play
through the page's own audio context instead of the runtime.

## Library mode

A deployment can put a public clip library beside the page:
`library/manifest.json` (schema `simvltanea.public-demo/1`, written by
`tools/media/build_public_demo.py`, see `PUBLIC_DEMO.md`) and
`library/clips/<id>.mp4`. On load the page requests the manifest once. When it
validates, its clips replace the built-in loops. When it is absent, unreadable,
or invalid, the built-in loops play as before. `?gen=1` forces the built-in
loops without the request.

The manifest validates only if every one of these holds:

- the schema string matches;
- `clips` is a non-empty array;
- every `file` is exactly `clips/<id>.mp4`, where the id is 12 lowercase hex
  digits, and no id repeats;
- widths, heights, and byte sizes are positive whole numbers within bounds;
- the orientation agrees with the width and height;
- the duration lies between a quarter of a second and ten minutes.

Clips are fetched only for the roll on screen, never the whole library. Each
clip then goes through the same checks as a dropped file:

1. Its byte count must equal the manifest's.
2. Its SHA-256 must begin with its id.
3. Its codec, a decoded frame, and its whole-frame duration are checked as
   for your own videos.

A clip that fails is left out and its panel gets another. At most about 24
checked clips stay in memory, so rerolls are quick. While the page is idle,
it fetches the next shuffle's clips, unless the browser asks to save data. A
reroll cancels fetches it no longer needs.

Fetches are ordered by need, two at a time. A clip a panel is waiting for
always starts first, in panel order. A prefetch for the next shuffle starts
only while no panel clip is waiting or loading, and a queued prefetch that a
panel comes to need moves ahead of the others. See
[your own library](OWN_LIBRARY.md).

A roll picks a family, a panel count, and then clips by their tags. It avoids
two clips with the same palette and shot when others exist, mixes portrait and
landscape clips, and prefers moods not yet on screen. The same seed with the
same manifest always picks the same clips, on any screen. After hand edits,
`&mix=` numbers the clips in id order. The tags only guide
the choice: they are never shown, logged, or written into the page.

The clips carry their own sound. After the first gesture each clip's audio
plays in the same spatial mix as your own videos, at about 1/√N per loop. The
generated voices are not used in library mode. Shuffle, panel taps, the
panel-count keys, the speaker, and reduced motion behave as with the built-in
loops.

`stage_studio` still writes only its five files. The library joins them at
deploy time:

```bash
PYTHONPATH=src python3 -m simvltanea.browser.browser_studio --output var/site/studio
python3 -m tools.publishing.stage_library_site --studio-out var/site/studio \
    --library /path/to/public-demo --site var/site/deploy

# Public playback can also be staged on the Lab player (continuous A/B slots):
python3 -m tools.publishing.stage_library_site --playback lab \
    --lab-out src/simvltanea/lab/app --library /path/to/public-demo --site var/site/deploy
```

`stage_library_site` copies both into an absent or empty `--site`. It checks
everything before it writes, and it refuses each of these:

- a studio output that is not exactly the five files;
- a library without a valid manifest;
- a file in `clips/` that the manifest does not name;
- a listed clip that is missing, or whose size or digest differs;
- any other file in the library, including hidden files and symlinks.

## Privacy

**Your videos never leave this device. Nothing is uploaded.** The page reads,
checks, hashes, and plays dropped or picked files inside the browser. Its
content security policy permits only its own scripts, `layouts.json`, and the
optional `library/` from its own origin. Built-in loops, library clips, and your
own videos play from local `blob:` URLs. The page uses no analytics, fonts,
CDNs, or other network requests. Its one typeface is the system UI stack.

## Your own library

**Your library** (the folder icon in the top corner, or O) plays a folder of
your own clips with nothing installed and nothing uploaded. Choose a folder,
choose files, or drop a folder anywhere on the page. Subfolders are included.
The clips then replace the built-in loops or the public library and play
exactly as library clips do.

When you choose, the page:

1. Lists the video files (`.mp4`, `.m4v`, `.mov`, `.qt`, `.webm`, `.mkv`),
   sorted by their path inside the folder. Hidden files and folders, such as
   `.DS_Store`, `._clip.mov` and `__MACOSX`, are skipped. Empty files, files
   over 1024 MiB, and files beyond the first 5,000 are left out, and the
   dialog says how many and why.
2. Names each clip by the first 12 hex digits of a SHA-256 over its relative
   path, size and modification time. Naming reads none of the media, so the
   same file has the same name on every visit.
3. Loads each clip once into a muted video, without reading the whole file.
   This records its picture size and duration and draws a small thumbnail
   from early in the clip. A clip this browser cannot decode is refused by
   name.
4. Builds the library's manifest (`simvltanea.local-library/1`). Durations are
   floored to whole frames at 24 fps. A clip shorter than a quarter of a
   second or longer than six hours is refused. The same files give the same
   manifest bytes, whatever order the browser lists them in.

The dialog lists every clip with its thumbnail, path and duration. The clips
on screen are outlined.

A clip is read in full only when a panel first needs it. It is then hashed
once and checked like a dropped video: container, codec and a decoded frame. A
clip with the same bytes as another one already playing is left out, and its
panel gets a different clip. Shuffle, the panel keys, the panel count, the
layouts, hold and evolve, the filters and their settings, sound and the
per-panel mutes all work as with the public library. Loop direction (↔) needs
prepared boomerang variants, which only a published library has, so your own
clips play forward and the button stays hidden.

The clips stay on this device, so a composition of them cannot be saved or
shared, and the address carries no `&mix=`.

### Remembering the choice

What the page can remember depends on the browser:

| Browser | What is remembered | Next visit |
| --- | --- | --- |
| Chrome, Edge | The folder or files themselves, plus each clip's thumbnail and duration | The library reopens by itself when the browser still allows reading it (for example after **Allow on every visit**). Otherwise **Reopen** asks once |
| Safari, Firefox | Which folder was chosen and how many clips it held, plus each clip's thumbnail and duration | These browsers do not let a page reopen a folder. The dialog says so: choose the same folder again, and it opens without probing the clips again |
| A private window, or site data blocked | Nothing | The dialog says the folder must be chosen again |

An address that names a composition (`?seed=`, `&mix=`, `?gen=1`) keeps that
composition. A remembered library is then only offered, never opened by
itself. **Forget** deletes the remembered choice and every remembered
thumbnail and duration. Everything is kept in this site's IndexedDB
(`simvltanea-local-library`) and is never sent anywhere.

## Your own videos

Drop video files anywhere on the page, or use the add-yours icon. They replace
the built-in loops: all of them play at once, up to twelve, and later drops add
to them. Shuffle then rolls among your loops. A dropped
`simvltanea.layout-preset/1` or `simvltanea.layout-pair/1` JSON file becomes a
third layout family.

Each file passes four checks before it becomes a loop:

1. **Size cap.** Your files may total 512 MiB; the browser holds about twice
   that in memory. A file over the cap is refused by name.
2. **Playability.** The page reads the container and the first video track's
   codec (for example `avc1.64001E` or `hvc1.1.6.L93.B0`). It asks
   `video.canPlayType()` about that codec, then loads the file for real. The
   file is accepted only after a frame decodes.
3. **Duration.** The duration is floored to whole frames at 24 fps and declared
   as the exact fraction, so a loop never seeks past its end. Loops must last at
   least a quarter of a second.
4. **Digest.** Each file is hashed once with `crypto.subtle`, and the runtime's
   integrity check reuses that digest. Two files with the same bytes are refused.

## Supported media

| Property | Support |
| --- | --- |
| Containers | QuickTime `.mov`, MP4 `.mp4`/`.m4v`; WebM where the browser plays it |
| Video | H.264 everywhere; HEVC where the browser decodes it (Safari, Chrome on macOS) |
| Pixel formats | 8-bit `yuv420p` and full-range `yuvj420p` |
| Rotation | Display-matrix rotation tags; the browser reports the rotated size |
| Frame rate | Constant or variable; durations never assume an integer frame rate |
| Audio | Played after the first gesture, each loop's own track in the spatial mix; AAC is declared to the runtime, and other tracks play where the browser decodes them |
| Count | 1 to 12 loops with strips, 2 to 7 with authored, or your layout file's counts |
| Total size | 512 MiB |

## Runtime hook

`browser.runtime.js` reads optional fields from `window.compositionIO`. These
apply only when media arrives through the hook. Staged previews keep their
MP4-only, 256 MiB rules.

| Field | Effect |
| --- | --- |
| `type(source)` | The Blob MIME type for a video source; the runtime falls back to the path suffix, then `video/mp4` |
| `maxMediaBytes` | Raises the memory guard, capped at 512 MiB |

The studio compiles the silent v1 plan with `compiler.js`. After the first
gesture it presents that same plan as plan v2 `spatial_loops`, with
`master_volume`, `spatial_panning`, per-loop `gain` and `mute_on_hold`, and an
`audio_stream` on every source.

## Run it locally

`stage_studio(output)` writes twelve flat files with relative URLs:
`index.html`, `runtime.js`, `compiler.js`, `studio.js`, `layouts.json`,
`lab.html`, `lab_model.js`, `lab_engine.js`, `lab_ui.js`, `lab_audio.js`,
`lab_compiler.js`, and `lab_layouts.js`. It
refuses a directory that holds anything else, and staging twice yields
identical bytes. `studio.js` is `browser.export.js` followed by
`browser.studio.js`, so the export engine is present before the studio starts.

The **Effects Lab** link opens an editing workspace for spatial panels with
overlapping visual layers, swept comb and pass filters, and independently evolving sound
and picture clocks. See [Effects Lab](EFFECTS_LAB.md) for its controls and limits.

```bash
PYTHONPATH=src python3 -m simvltanea.browser.browser_studio --output var/site/studio
python3 -m http.server --directory var/site 8000
# Open http://localhost:8000/studio/
```

The page needs a secure context for `crypto.subtle` and the recordings. Use
`localhost` or HTTPS.

`src/simvltanea/browser/test_browser_studio.py` serves the staged studio under a
subpath in headless Chrome. It proves the following:

- the page plays with no interaction;
- a seed reproduces a roll, and shuffle changes it;
- the first click turns sound on and M mutes;
- a panel tap rerolls only that panel;
- the picker and a drop replace the loops;
- refusals (ProRes, over the cap, a duplicate) show a toast;
- a chosen folder becomes your library, with thumbnails and durations, and
  plays with every play-mode control
  (`test_browser_studio_own_library.py`, which also covers remembering with and
  without folder handles, a dropped folder, chosen files, and the reading and
  manifest helpers under Node);
- reduced motion starts paused;
- the control bar fits from 360 pixels to 1440;
- nothing is requested beyond the staged files and the library manifest.

Its library tests serve a synthetic library of 30 FFmpeg test clips with a tone,
assembled by `stage_library_site`. They prove the following:

- library mode is used;
- only the roll's clips and the prefetched next roll are requested;
- the roll's clips are requested first, and a shuffle's panel clips never wait
  behind a prefetch (`test_browser_library_fetch_order`);
- a seed reproduces the same clips;
- a shuffle plays the prefetched roll;
- the clips' own audio plays after the first click;
- an invalid manifest falls back to the built-in loops;
- `?gen=1` forces the built-in loops.

### End-to-end journey

`tests/test_studio_e2e.py` proves the launched site as a visitor meets it. It
builds the Pages tree the way the deploy does: synthetic FFmpeg clips with a
tone, verified boomerang variants from `tools.media.build_boomerangs`, the staged
Studio, and `stage_library_site`. A second build from nothing must give the
same bytes. It serves that tree locally and drives `watch.html` in headless
Chromium through one journey:

- the manifest is fetched once and four library panels play before any gesture;
- the first click turns sound on and every panel decodes audio;
- M mutes and unmutes all sound, X mutes and unmutes one chosen panel;
- every play mode switches and back: play and pause (every clock stops and
  resumes together), hold, presence filters, loop direction, layout family
  and shuffle;
- the clocking relationships change: each panel keeps its own period, the loop
  direction changes every period and so the ratios between them, and swapping
  one panel's clip leaves the other panels' clocks running unrestarted;
- the address saves the session, and a fresh browser that opens it gets the
  same family, panels, clips and play modes.

Any console error, page error, failed request, HTTP error or request outside
the staged site fails it. The build and the journey together must finish within
`BUDGET_SECONDS` (240 s; about 15 s on a four-core Linux container), so it runs
in the ordinary `python3 -m unittest discover -s tests` gate.
