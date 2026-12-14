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
below it. On screens up to 900 pixels wide the column is centred below the top
controls. On touch screens, and on screens up to 600 pixels wide, it sits at
the top, above the bottom dock. When both
show on a short narrow screen, the card drops its key list. When both show on
a screen up to 600 pixels wide and 900 tall, it also drops its privacy note,
which the **?** overlay keeps. On short landscape screens the two sit side by
side and the card drops that note too. Where the two still do not fit the room
the docked controls leave (a wrapped control bar, a wider system font), the
page measures them and takes the least step that fits: first both tighten their
type and spacing and keep everything they say, and only if they still do not
fit does the card drop its key or gesture list. Neither overlaps the control bar or the top
controls, and the page never scrolls. Its text
keeps at least 4.5:1 contrast over a white or a black picture. The control
bar's icons keep at least 3:1. The card has no motion, so reduced motion
changes nothing about it.

## Controls

A small floating bar sits at the bottom of the screen, with full screen and
**?** in the top corner. Both fade after about three seconds without pointer
movement, never while the first-visit card is up, and come back on movement, a touch, or keyboard focus. Every icon has
an accessible name and a visible focus ring, and every target is at least 44
pixels square at every screen size. On phones, tablets and any screen 600
pixels wide or less, both rows move into one dock at the bottom; see
[Touch and small screens](#touch-and-small-screens).

| Control | Key | Effect |
| --- | --- | --- |
| Play / pause | Space | Pauses or resumes every loop together |
| Shuffle | R | Rolls a new composition with a short crossfade |
| Fewer / more panels | ← → (also ↓ ↑, − +) | Removes the last loop, or adds an unused one |
| Strips / authored | L | Switches family; the nearest count it offers is kept. Inside the layout group, arrows move between families |
| Speaker | M | Three states: tap for sound, sound on, muted by you |
| Volume | none | Master level; appears when the speaker is hovered or focused, and always shows on a touch screen |
| Add yours | none | Opens the file picker for your own videos |
| Your library | O; Esc closes | Plays a folder or files of your own clips, read in this browser; see [Your own library](#your-own-library) |
| ∞ Hold changes | H | Holds the current loops, or lets the field evolve again |
| ↔ Loop direction | B | Boomerang or forward loops; shown for a library with boomerang variants, and for your own library where the browser has WebCodecs (see [Boomerang loops of your own clips](#boomerang-loops-of-your-own-clips)) |
| ƒx Filters | E | Links each clip's audible and visible rise and fall; toggles the effect without restarting playback |
| ☷ Filter settings | T; Esc closes | Adjusts rise, curve, waiting presence, and separate sound and image effect strengths |
| ◷ Clocking | G; Esc closes | Sets each panel's rate as a ratio of a master clock and where in its cycle it starts; see [Clocking](#clocking) |
| Cycle display | D | Shows or hides where each panel's loop is in its cycle |
| Compositions | S; Esc closes | Saves, opens and shares the composition by name, link or file, and opens the [starting points](STARTING_POINTS.md); see [Studio compositions](STUDIO_COMPOSITIONS.md) |
| ⤓ Export video | V; Esc closes | Renders the composition on screen, with its sound, into one MP4 or WebM file (see [Export a video](#export-a-video)) |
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

## Touch and small screens

The Studio composes with a finger on a phone or a tablet. The gestures are read
by `browser.touch.js`, which ships inside `runtime.js`. Only a finger or a pen
goes through it; a mouse keeps its clicks.

| Gesture | Effect |
| --- | --- |
| Tap a panel | A new clip in that panel |
| Swipe a panel left or right | Swaps its clip: left for the next clip, right back to the previous one (the N and P keys) |
| Hold a panel (about half a second) | Mutes or unmutes that panel (the X key); the "muted" label marks it |
| Swipe up or down, anywhere on the field | Changes mode: the next or previous layout (the L key) |
| Tap the speaker | All sound on or off |

A press that stays within 10 pixels is a tap, or a hold once 550 ms have
passed. The hold acts while the finger is still down. A swipe travels at
least 40 pixels within 800 ms, along an axis that is 1.5 times the other.
Anything else, including a diagonal, a slow drag or a second finger, does
nothing. The same touches always give the same gesture. The welcome card on a
touch screen lists the gestures instead of keys. The **?** overlay lists them
above the keys.

- **Reflow.** On a touch screen, or a screen 600 pixels wide or less, the
  control bar and the top controls stack into one dock at the bottom. Each row
  wraps, so every control stays on screen within reach of a thumb. The welcome
  card and the flashing notice move to the top and stop above the dock.
- **Targets.** Every button, link, slider and field, including those in the
  filter and composition dialogs, is at least 44 by 44 pixels.
- **No hover.** Hover styles apply only where a pointer can hover. The volume
  sliders always show on a touch screen. When controls have faded, the first
  tap only brings them back; it does not change a clip.
- **Sound.** A finger grants the page permission to play sound as it lifts,
  not as it lands, so the first touch turns the sound on at the lift. Like the
  first click, it changes nothing else.
- **Turning the device.** The runtime switches to the other orientation's
  layout and keeps every loop, its clip and its sound. A press in progress is
  dropped, its trailing tap is ignored, and the dock is measured again.

`test_browser_studio_touch.py` proves this in headless Chromium as a touch
device at three sizes: a phone (390 by 844), the same phone turned (844 by
390) and a tablet (820 by 1180). It also runs the gesture classifier in Node.

Messages appear as one short toast that dismisses itself, for example
"Authored: 7 panels." or a file refusal. Apart from the first-visit card,
nothing stays on screen as text.

## Keyboard and screen readers

Every control has an accessible name and, where it toggles, a state: the
layout radios are checked or not, hold, filters and calm mode are pressed or
not, and the buttons that open a dialog say whether it is open. Tab follows
the screen: the first-visit card, then the page toolbar at the top, then the
control bar below, each toolbar left to right. Every stop shows a white focus
ring, and the faded controls come back when one of them takes focus.

Each change a visitor makes is announced politely, without interrupting: play
or pause, shuffle, the panel count, the layout, hold, filters, sound, loop
direction, calm mode, the cycle display turned on or off, and a panel's new clip
after a tap or N and P. A change that shows a toast is spoken once, by the toast;
the others are spoken by a status that is not seen. Clips the field swaps on its
own are not announced, so the field can evolve without a running commentary. The
cycle display (**D**) is a named region, not a live one: it redraws many times a
second, so a screen reader reads it when asked rather than speaking every change.
Working offline adds no notice of its own: a clip left out offline is said by
the same polite toast as any other missing clip.

When nothing can play (the layouts cannot load), the trouble panel takes focus
on **Try again** and every control around it is set aside (made inert), so Tab
and a screen reader find only the panel, at any size.

Nothing traps focus. The dialogs (keys, filter settings, your library,
compositions, export and clocking) take focus when they open from the keyboard and return it to the
button that opened them when Esc closes them. Text keeps at least 4.5:1
contrast and icons 3:1, measured over a white and a black picture wherever
the picture shows through the controls.

`python3 -m tools.verification.verify_studio_accessibility` checks all of this
in headless Chromium, reading the browser's own accessibility tree, at
1280 × 720 and on a 390 × 844 phone. It visits the first visit, the field, every
dialog, the cycle display of a clocked composition, the trouble panel (with the
layouts request made to fail), and the two other pages the site serves: the
device check (`check.html`, whose framed Studio counts as one tab stop) and the
page for a missing path (`404.html`). It is part of the test suite
(`tools/verification/test_verify_studio_accessibility.py`), which also feeds
it pages with one fault each, and the real Studio with each of those surfaces
broken on purpose, so every check is shown to fail when it should.
`--json` prints the report; the same Studio gives the same bytes.

## URL parameters

| Parameter | Effect |
| --- | --- |
| `?seed=<n>` | Repeats a roll exactly; `n` is a whole number up to 4294967295. The page writes the current seed into the address after every roll, so the address is shareable |
| `&mix=s3.7.1` | Written after hand edits (panel taps, count, family): the family's initial and the built-in loops by number. Together with the seed it reproduces the edited composition |
| `?seconds=<n>` | Length of one pass of the piece, in seconds (default 120). At the end it starts again |
| `?gen=1` | Plays the built-in loops even when a library is deployed, without requesting it |
| `&fx=0` / `&fx=1` | Bypasses / enables clip presence filters; reduced motion keeps them disabled |
| `&loop=forward` | Forward loops instead of boomerang loops, for a library with boomerang variants. Your own library starts with forward loops and writes `&loop=forward` |
| `&evolve=0` | Holds the loops instead of letting the field evolve |
| `&vol=<0-100>` | Master level (default 70); written when the volume changes |
| `&mute=1.3` | Panels muted on their own, numbered from 1; written when a panel is muted or unmuted |
| `&listen=<1-100>` | How strongly the panels listen to each other; written when it is set |
| `&clock=sync` / `&clock=free` | Clocking on; with `cr`, `cycle`, `ratios`, `phases` and `drift` (see [Clocking](#clocking)), each left out at its default |
| `&name=<text>` | The composition's name; written when it is named in the Compositions dialog |
| `&own=<fingerprints>` | A composition of clips from your own library: each clip's SHA-256, joined by `.`, beside a `&mix=` that numbers the panels from 0. The page waits for the folder that holds them; see [Your own clips](STUDIO_COMPOSITIONS.md#your-own-clips) |
| `&mode=<name>` | A play mode chooses the public library's clips instead of the roll; see [Play modes](#play-modes). A name that is not a play mode is ignored, with a notice |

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
`cycle`, `ratios`, `phases`, `drift`, `dmax`). The export plays each panel from its phase
at its rate.

Phases and drift can also be **seeded** (#287): tick *Seeded phases* or, in free
mode, *Seeded drift* (with *Largest seeded drift*, 1/1000 to 1/50, 1/200 by
default). Each panel's phase is then drawn from the composition's seed in steps
of 1/1000, and its drift between minus and plus the bound in steps of a
thousandth of it, exactly as `play_clock` draws them for a play state with the
same seed (the panel's loop is `loop-1`, `loop-2`, and so on). The composition
and its link keep the word `seeded`, not the drawn values
([composition format version 5](../COMPOSITION_FORMAT.md#seeded-clocking)), so
the same seed brings back the same clocks, and a shuffle, which draws a new seed,
draws new phases and drifts. The cycle display and the export use the drawn
values. A seeded drift is checked at both bounds, so its rates stay between 1/16
and 8 whatever the seed.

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
screen, with its mixed sound, into one video file on this device. Nothing is
uploaded and the page keeps playing while it works.

| Setting | Choices |
| --- | --- |
| Length | 1 to 300 whole seconds (default 30) |
| Shape | Landscape or portrait; the dialog opens on the screen's shape |
| Size | 360p, 720p or 1080p at 16:9 (640 × 360 to 1920 × 1080, or the portrait sizes) |

A progress bar and a line of status follow the render: the sound first, then
"Frame n of total (p%)", then the file. Cancel stops it. When it finishes, a
**Save** link offers `simvltanea-<seed>-<width>x<height>-<seconds>s.mp4` (or
`.webm`, see below) and its size. Closing the dialog does not stop an export;
reopening it shows the progress again.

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
  encoded with WebCodecs as H.264 for an MP4 file, or VP8 (VP9 where VP8 is
  missing) for a WebM file, with a key frame every two seconds.
- **Sound.** Each panel's own audio plays for exactly the plan's spans in an
  `OfflineAudioContext`, at about 1/√N per loop, panned by panel position in
  landscape and centred in portrait. Built-in loops schedule their generated
  voices instead. The sound is rendered from a short lead-in before the start
  and that lead-in is cut, so a voice that began before a loop's starting phase
  is already sounding in the first second. A panel muted with X stays silent, and each panel keeps its
  own level (J, K) and its clip's loudness match. The mix passes through the
  same master bus as live playback, at the volume slider's level. The result is
  encoded as 48 kHz stereo AAC for an MP4 file, or Opus for a WebM file.
- **File.** Both streams are written by `browser.export.js` itself, with no
  library: an MP4 with its index (`moov`) before the media, so the file starts
  playing before it has all arrived, and an edit list that trims the AAC
  encoder's priming; or a WebM with cues for seeking. Neither holds a clock (an
  MP4's creation and modification times are zero), random identifier or library
  version.

### Which file a browser writes

When the dialog opens, and whenever the size changes, the export asks the
browser's encoders (`VideoEncoder.isConfigSupported` and
`AudioEncoder.isConfigSupported`) whether they take H.264 at the chosen size
(Baseline profile, at the smallest level that holds it) and AAC-LC sound
(`mp4a.40.2`). When both are taken it writes **MP4 (H.264 + AAC)**, which
opens in QuickTime Player, Photos and iMovie on a Mac and in Photos on an
iPhone. Otherwise it writes **WebM (VP8 or VP9 + Opus)**, which plays in
Chrome, Edge, Firefox and VLC but not in QuickTime or Photos. Above the
Export button, the dialog says which file it will write and, for WebM, which
encoder is missing. The file name ends in `.mp4` or `.webm` to match.

| Browser | Writes | Why |
| --- | --- | --- |
| Chrome or Edge on macOS or Windows | MP4 | They encode H.264 and AAC with the system's encoders. Expected; this repository's CI does not run them. |
| Chrome or Chromium on Linux | WebM | It encodes H.264 but has no AAC encoder. Measured here with Chromium 158. |
| Firefox, Safari, other browsers | Whatever their encoders report | The dialog names the file and, for WebM, the missing encoder. |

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
`AudioData`, `OfflineAudioContext`, or, when MP4 cannot be written, a VP8 or
VP9 encoder for the chosen size or an Opus encoder. Current Chrome, Edge and Firefox can export. Loops so short
that the plan would need more than 1,024 spans per panel are refused with a
request for a shorter length. `SimvltaneaStudio.exportComposition({seconds,
width, height})` runs the same export from script and resolves to the blob,
its name, its container (`mp4` or `webm`) and its SHA-256.

`src/simvltanea/browser/test_browser_export.py` checks the pure helpers under
Node (limits, seeded phases, plan sampling, cell framing with the live bleed
and corners, panning, voices sounding at the starting phase, the summing ladder,
the WebM writer's structure, and which container the encoders' answers choose).
The MP4 writer's output from synthetic chunks is read back box by box: the
index before the media, sample counts, durations and sizes, key frames, the
interleaved chunks, the edit lists for priming and late starts, and the `avcC`
and `esds` contents; its bytes are pinned by a digest.

In headless Chromium, the WebM tests stub the probe to report no H.264 and no
AAC, so they check the fallback wherever they run. A dropped layout file with
rounded, bleeding cells also exports. They export at 160 × 90, 90 × 160 and
640 × 360, for one to three seconds. FFmpeg must read VP8 and Opus at the
requested size, length and frame count, with audible sound. The same seed must
give the same bytes in the same page and after a reload. The dialog must show
progress, say it writes WebM and offer the file, Cancel must stop an export,
and a browser without WebCodecs must be told so.

The MP4 tests export the built-in loops and three of your own videos, and use
the dialog. FFmpeg must read exactly one H.264 and one AAC stream of the
requested size, frame count and length from the MP4, with audible sound, and
decode it without errors (`ffmpeg -v error -i out.mp4 -f null -`). The same
seed must give the same bytes. Chromium on Linux has no AAC encoder, so there
the tests stand in one with the same WebCodecs surface, backed by FFmpeg; with
a browser that has its own AAC encoder, they use it.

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
validates, its clips replace the built-in loops. When it is absent (HTTP 404),
the built-in loops play as before and nothing is said. When it is unreachable,
unreadable, or invalid, the built-in loops play and one notice says why; see
[When things go wrong](#when-things-go-wrong). `?gen=1` forces the built-in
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

A clip that fails is left out and its panel gets another, with one short
notice. At most about 24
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

### Play modes

`watch.html?mode=<name>` lets one of the
[play modes](../architecture/PLAY_MODES.md) choose the library's clips, for
example `?mode=magnetic` (tight clusters of related clips) or `?mode=round_tags`
(every panel on the same shot size). The help overlay (`?`) lists every mode with
what it does. Without `mode`, nothing changes: every roll is exactly what it was.

With a mode, the roll still draws the family, the panel count and the strips
framing from the seed, but only from the counts a play mode plays (the authored
family at 2 to 7 panels, strips at 2 to 12). The clips are then the ones the
mode's schedule opens with for that seed, family, panel count and piece length
(`?seconds`), panel by panel, instead of the tag-guided choice above. The
schedule is computed in the page by [`browser.play.js`](../../src/simvltanea/browser/browser.play.js),
a port of Python's play engine held to it byte for byte (see
[Play modes in the browser](../architecture/PLAY_MODES.md#play-modes-in-the-browser)),
over the library's clips as play records: their published tags and
orientation, read by the mode and never shown. The same address shows the same
clips on any device, and `play_library.library_schedule` gives them in Python.

A shuffle draws a new seed and the mode chooses again. Hand edits (a panel tap,
the panel count, the family) work as without a mode and write `&mix=`, which
then names the clips; a shuffle after a panel-count change keeps the count and
takes the mode's clips for it. A clip that fails to load is left out of the
mode's pool, as of the roll's.

What a mode does not do here:

- The Studio plays the opening clips of the mode's schedule. Its later changes
  (holds, cooldowns, swaps) are not played: the panels keep their clips until a
  shuffle, as with the roll.
- `polyrhythm` and `phasing` choose clips as `sticky` does; their clocks are not
  set. [Clocking](#clocking) sets the panels' clocks.
- A manifest carries no capture times and no measured features, so the modes
  ordered by them (`chronological`, `reverse_chronological`,
  `oldest_meets_newest`, `newest_meets_oldest`, `round_clips`,
  `calm_to_intense`, `dark_to_light`, `rainbow`) cannot play the public library.
  The page then says so once and the roll chooses the clips; nothing is
  substituted for the missing data. The same happens for any field a mode
  refuses (for example `round_tags` when too few clips share a shot size).
- Your own library and the built-in loops roll as before; a notice says that a
  play mode needs the public library.

The address and a saved composition carry the mode
([composition format, version 4](../COMPOSITION_FORMAT.md#play-mode)). No
default mode is chosen and no menu offers one: the default preset is the
owner's decision (#71).

## When things go wrong

Every failure a visitor can meet is said plainly and the page recovers. No
panel is left black without a word.

| What goes wrong | What the visitor sees |
| --- | --- |
| A library clip will not load (HTTP error, network failure) | It is skipped and another clip plays in its panel. A notice says so: "A clip could not be loaded (HTTP 404) and was skipped. Another plays in its place." |
| A library clip arrives damaged (size or digest differs from the manifest) | The same, with "arrived damaged" and the reason |
| This browser cannot play a library clip's codec | The clip is skipped. The notice names the codec and the fix, for example Safari or Chrome on a Mac for HEVC. When no library clip can play, the built-in loops play and the notice says why |
| No clip can replace a skipped one | The composition plays with fewer panels and the notice says so |
| A slow network | After 0.4 s of waiting, a line above the controls counts the panel clips that are ready and the megabytes received. After 2.5 s, the first composition starts with the clips that have arrived (the largest count its family offers, else strips), and the rest join when they arrive. The address keeps naming the whole roll. A shuffle or edit meanwhile wins |
| The library is unreachable or its manifest is invalid | The built-in loops play, with one notice giving the reason. A library that is absent (404) stays silent |
| One of your own videos uses a codec this browser cannot play | It is refused by name. The refusal names the codec and the fix: HEVC needs Safari or Chrome on a Mac, and anything else converts to an 8-bit H.264 MP4 (HandBrake, or `ffmpeg -c:v libx264 -pix_fmt yuv420p`) |
| An insecure address (plain HTTP, not localhost) | The built-in loops play. One notice says the library and your own videos need HTTPS or localhost |
| The layouts cannot load | Nothing can play, so a panel explains why and offers **Try again**, which reloads the page; the controls around it are set aside |
| A browser without what the page needs | One plain explanation names what is missing and suggests a current Chrome, Edge, Firefox or Safari. Nothing starts behind it. JavaScript turned off shows the same kind of message |

The browser check is `support.js`. It is written in plain ES5 and loads
before every other script, so even a browser too old to read the rest of
the page runs it. It needs a current JavaScript engine (`structuredClone`),
`fetch` with `AbortController`, video playback, and `ResizeObserver` with
`MutationObserver`. Sound, recording, and a secure context are optional. The
page explains them where they matter.

`src/simvltanea/browser/test_browser_studio_failures.py` simulates each
failure against the staged Studio and its synthetic library in headless
Chromium. It holds back clip requests to make a slow network, answers 404 or
damaged bytes for a clip, refuses H.264 in `canPlayType`, fails or corrupts
the manifest and the layouts, removes `structuredClone`, and marks the
context insecure. It also checks the notices, the loading line, the early
start, and the feature check as pure functions in Node.

## Install and offline

The Studio installs to a phone's home screen and keeps working without a
network. On an iPhone, open it in Safari, tap Share, then **Add to Home
Screen**; on Android or desktop Chrome, choose **Install**. It opens
full screen (`display: standalone`) on the Studio's own background, with the
mark drawn in `browser_offline.py` (three upright bars, three loops side by
side) as its icon.

`stage_studio` writes six files for this beside the Studio:

| File | Role |
| --- | --- |
| `manifest.webmanifest` | Name, short name, start URL `./`, standalone display, theme `#0a0a0b`, icons |
| `apple-touch-icon.png` | The 180-pixel icon Safari uses for the home screen |
| `icon-192.png`, `icon-512.png` | Manifest icons; the 512-pixel one is also maskable |
| `offline.js` | Registers the worker for the Studio's folder once the page has loaded |
| `sw.js` | The offline worker, with every Studio file's SHA-256 and its cache name written in |

`index.html`, `iterations.html` and `watch.html` link the manifest and carry
the tags Safari reads for a home-screen launch (`apple-mobile-web-app-capable`,
title and status-bar style, `apple-touch-icon`).

What works offline, once the Studio has been opened online once:

- **The Studio itself.** Every Studio file (HTML, scripts, layouts, starting
  points, icons) is kept in one cache. The built-in loops are drawn and
  recorded on the device, so they always play.
- **Clips that have played here.** A library clip is kept only after it has
  played on a panel, never prefetched: at most 400 clips and 150 MiB, least
  recently used first out. Offline, the library offers only the clips kept on
  this device; with none, the built-in loops play.
- **Everything else is a missing clip.** A clip that is not kept (a shuffle
  that needs one while offline) is left out like any clip that cannot load, and
  the Studio says so in one line: *Offline: a clip not saved on this device was
  left out.* (or *Offline: 3 clips not saved on this device were left out.*).
  Offline with no library kept, the built-in loops play without a notice.

Your own videos and folders are read from the device as always; they are not
copied into any cache.

A deploy never leaves a stale build. Online, the worker fetches every Studio
file from the network first and uses its cache only when the network fails.
The cache name is a digest of the Studio files' contents
(`simvltanea-studio-<16 hex>`), so any change to a file names a new cache: the
next visit installs the new worker, which checks every file it caches against
its listed SHA-256 (a half-deployed build fails the install and the old one
stays), and on activation deletes every older Studio cache. Library clips are
named by their content, so their cache outlives deploys.

`tests/test_studio_offline.py` proves this in headless Chromium: offline, a
reload opens the Studio and the built-in loops play, and the home-screen start
page opens; after a rebuild with a changed file, one online visit serves the new
page and the old cache is deleted; only clips that played are kept, an offline
shuffle leaves an unkept clip out with the one line, and an offline reload plays
only kept clips. `test_browser_offline.py` checks the manifest's required
fields, that every icon exists at its stated size, and that `check_offline_site`
refuses a worker whose cache name or digests do not match its files.

## Privacy

**Your videos never leave this device. Nothing is uploaded.** The page reads,
checks, hashes, and plays dropped or picked files inside the browser. Its
content security policy permits only its own scripts, `layouts.json`, and the
optional `library/` from its own origin. Built-in loops, library clips, and your
own videos play from local `blob:` URLs. The page uses no analytics, fonts,
CDNs, or other network requests. Its one typeface is the system UI stack.
The offline worker only ever requests the page's own files and library clips
from the same origin.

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
   dialog says how many and why. A folder is read at most 16 folders deep
   and to its first 20,000 files; files past either limit are counted and
   named in the same message, never dropped without a word.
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
per-panel mutes all work as with the public library. Your clips start as
forward loops; loop direction (↔) builds their boomerang loops on this device,
as described next.

### Boomerang loops of your own clips

A published library carries boomerang variants prepared by
`tools.media.build_boomerangs`. Your own clips have none, so the page builds
them itself when you choose ↔ (or press B), in `browser.boomerang.js`:

- **Only when a panel needs one, one at a time.** Each panel's clip is built in
  turn, and the panel shows **Boomerang** with a percentage while its clip is
  built. Meanwhile every panel keeps playing its forward loop, and each switches
  to its boomerang loop as soon as all of the panels' variants are ready. Spare
  clips held for the next shuffle are not built in advance.
- **The same rule as the published variants.** The clip's whole frames at 24
  fps play forward, then back from the frame before the last to the frame after
  the first, so neither turnaround frame is shown twice and the loop never
  freezes: a clip of M frames gives 2M − 2 frames. The sound plays forward
  through the forward pass, then forward again from one frame in for the way
  back, as the published variants' default sound does; a clip without sound gets
  silence. The sound is scaled to a peak of at most 0.85 of full scale and
  fades over 64 samples at both ends. (The published variants also crossfade two
  frames at the far end; a variant built here does not.)
- **How it is made.** Each frame is read by seeking the clip in a muted video
  (the browser's own decoder), converted to limited-range BT.601 so it plays at
  the forward clip's levels, and encoded as VP8 (VP9 where VP8 is missing) with
  WebCodecs. The sound is decoded with Web Audio and encoded as 48 kHz stereo
  Opus. Both are written into a WebM file with the export's own encoders and
  writer. The same clip gives the same bytes in the same browser.
- **Kept for the visit.** A built variant stays in the page, so turning ↔ off
  and on again, or a clip coming back after a shuffle, plays it at once. Up to
  512 MiB of variants are kept; past that, those of clips not on screen are let
  go first and built again if a panel needs them.
- **Caps.** A clip longer than 20 seconds, or a file larger than 256 MiB, is
  not built: the page says so in one line, for example “long.mov lasts 25 s;
  boomerang loops are built for clips up to 20 s, so it keeps playing
  forward.”, and that clip keeps playing forward. The picture is encoded at the
  clip's own size, scaled down to at most 1920 pixels on its longest side. A
  build that fails is said in one line too, and that clip keeps playing forward.
- **Turning it off** returns every panel to its forward loop. A panel whose clip
  stayed forward (over a cap) is not restarted.
- **Where WebCodecs is missing** the ↔ button stays hidden and your clips play
  forward. That is any browser without `VideoEncoder`, `VideoFrame`,
  `AudioEncoder`, `AudioData` or `OfflineAudioContext`: older Safari and
  Firefox releases, which shipped WebCodecs late or in part (Safari had the
  video encoder well before the audio one), and every browser on a page that is
  not HTTPS or localhost. Current Chrome, Edge and Firefox can build them, as
  they can export. A browser that has these but no VP8, VP9 or Opus encoder for
  the clip's size is told so in one line when ↔ is chosen.
- **Nothing leaves the device.** The clip is read from its file in this
  browser and the variant is a blob in this page; nothing is requested or
  uploaded. Dropped videos (rather than a folder or files chosen through Your
  library) play forward. A composition of dropped videos saves and reopens by
  their fingerprints ([Your own clips](STUDIO_COMPOSITIONS.md#your-own-clips)).

`src/simvltanea/browser/test_browser_boomerang.py` checks the frame order, the
length, the sound rule, the colour conversion and the caps under Node. In
headless Chromium it builds the variant of a clip whose frames carry their own
number as a grey level and reads it back with FFmpeg: forward then reverse with
no repeated turnaround frame, exact frame count and duration, sound as long as
the picture, the same bytes twice, and the forward clip's levels. It then plays
a folder of three short clips and one 21-second clip: ↔ builds the three
variants one at a time with their progress on the panels, the panels play them,
the long clip is refused in one line and keeps playing forward, nothing is
requested, and turning ↔ off returns to forward loops without restarting that
panel. Without `VideoEncoder` the button stays hidden.

The clips stay on this device, and the address carries no `&mix=` while they
play. A composition of them can still be saved, named, reopened and shared as a
link or a file. It names each clip only by the SHA-256 of its bytes, never by
its name, path, size or date, so it opens only where the same clips are
present. See [Your own clips](STUDIO_COMPOSITIONS.md#your-own-clips).

### Remembering the choice

What the page can remember depends on the browser:

| Browser | What is remembered | Next visit |
| --- | --- | --- |
| Chrome, Edge | The folder or files themselves, plus each clip's thumbnail and duration | The library reopens by itself when the browser still allows reading it (for example after **Allow on every visit**). Otherwise **Reopen** asks once |
| Safari, Firefox | Which folder was chosen and how many clips it held, plus each clip's thumbnail and duration | These browsers do not let a page reopen a folder. The dialog says so: choose the same folder again, and it opens without probing the clips again |
| A private window, or site data blocked | Nothing | The dialog says the folder must be chosen again |

An address that names a composition (`?seed=`, `&mix=`, `?gen=1`) keeps that
composition. A remembered library is then only offered, never opened by
itself. The exception is a composition of your own clips (`&own=`): it needs a
folder, so a remembered folder the browser still lets the page read opens by
itself, and its clips are found by fingerprint.

Once a clip has been read for a panel, its fingerprint is remembered beside its
thumbnail and duration. Reopening a composition of your own clips then finds
them without reading them again. **Forget** deletes the remembered choice and
every remembered thumbnail, duration and fingerprint. Everything is kept in this site's IndexedDB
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

`stage_studio(output)` writes flat files with relative URLs, among them
`index.html`, `support.js`, `runtime.js`, `compiler.js`, `studio.js`, `layouts.json`,
`lab.html`, `lab_model.js`, `lab_engine.js`, `lab_ui.js`, `lab_audio.js`,
`lab_compiler.js`, and `lab_layouts.js`. It
It also writes the six install and offline files described under
[Install and offline](#install-and-offline). It
refuses a directory that holds anything else, and staging twice yields
identical bytes. `studio.js` is `browser.export.js`, then
`browser.boomerang.js`, then `browser.studio.js`, so the export engine and the
boomerang builder are present before the studio starts.

`check.html` and `check.js` are staged with the Studio too: the device check
page that plays four panels on a phone for a minute and ends with a receipt.
See [WebKit verification](WEBKIT_VERIFICATION.md#physical-iphone-the-device-check-page).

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
- refusals (ProRes, over the cap, a duplicate) show a toast, and a codec
  refusal says how to convert the file;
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

### Entering Watch from Compose

`test_studio_panes_draw_together_when_entered_from_compose` times every pane's first presented frame after a
switch from Compose, in headless Chromium with the clips served locally. Measured on a 4-core Linux container
(issue 711):

- **Returning to a Watch that has already played** (leave for Compose, return, press Play): every pane presents a
  new frame within about 13 ms. The test holds this to 200 ms.
- **First entry** (Watch is mounted by the switch): the clips arrive within about 40 ms, but the preparation
  gate primes one panel at a time (one standby at a time, a decoder budget for phones), so the four panes
  draw about 0.4, 0.5, 0.6 and 0.7 s after the switch. A pane is black until its turn. The test holds every
  pane to 1.5 s. Showing the panes together needs either a poster frame per clip (the library has none) or
  priming empty panels concurrently, which the single-standby budget tests forbid today; that is the owner's call.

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
