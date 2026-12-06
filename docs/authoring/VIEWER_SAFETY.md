# Viewer safety

Several fast loops playing at once can flash. The Studio measures what it
shows, holds flashing under the general flash and red flash thresholds (no
more than three flashes, and no more than three red flashes, in any one second
over a large area), honours the system
reduced-motion setting with a calmer default, and says so on the first screen.

The code is [`browser.safety.js`](../../src/simvltanea/browser/browser.safety.js);
its tests are [`test_browser_safety.py`](../../src/simvltanea/browser/test_browser_safety.py).

## What is measured

About thirty times a second the page draws what the panels show into a small
canvas (72 by 54 pixels): each clip where it sits on screen, cropped to its
panel, at its own opacity and filter, onto black. That picture is reduced to a
24 by 18 grid of equal-area cells, each the mean
[relative luminance](https://www.w3.org/TR/WCAG22/#dfn-relative-luminance) of
its pixels and the mean linear red, green and blue light it gives off.

| Term | Rule |
| --- | --- |
| Cell transition | The cell's luminance moves at least 0.1 (a tenth of the maximum) away from its last extreme, in the opposite direction, and the darker of the two states is below 0.8 |
| Region | Any block a third of the frame wide and a third high, about a 10 degree field at ordinary viewing distance; every position is checked |
| Region transition | At least a quarter of the region's area made a cell transition the same way within 250 ms, counting only cell transitions newer than the region's previous transition, and that previous transition went the other way |
| Flash | A pair of opposing region transitions, so three flashes are six transitions |
| Saturated red | A cell state whose linear R / (R + G + B) is at least 0.8, with R, G and B the linear values of the relative luminance definition |
| Red cell transition | The cell's colour changes to or from a saturated red state, the two states more than 0.2 apart in the CIE 1976 UCS (u', v') chromaticity diagram. It is measured from the reddest state since the cell's last red transition (turning away from red) or the least red one (turning towards it), and turns alternate, so no earlier colour can hide a later flash. A state with no light has no chromaticity and is taken as the white point |
| Red flash | A pair of opposing region transitions made of red cell transitions, under the same region, area and timing rules; counted apart from luminance flashes |

Only bright-only changes (both states at 0.8 or above), changes smaller than a
tenth, and changes over less than a quarter of every region are left
uncounted, as the threshold allows. For red, changes between colours that are
not saturated red, and changes of 0.2 or less in chromaticity, are left
uncounted.

The red rule is WCAG 2.2's: the
[general flash and red flash thresholds](https://www.w3.org/TR/WCAG22/#dfn-general-flash-and-red-flash-thresholds)
define a red flash as "any pair of opposing transitions involving a saturated
red", and the note in
[Understanding Success Criterion 2.3.1](https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html)
gives the working definition used here (from ISO 9241-391): one state has
R / (R + G + B) of 0.8 or more and the two states differ by more than 0.2 in
(u', v'), with u' = 4X / (X + 15Y + 3Z), v' = 9Y / (X + 15Y + 3Z) and X, Y, Z
from linear R, G, B by the matrix that note gives. A red and a grey of the same
luminance can flash red without any change in luminance, so the luminance rule
alone would miss it.

## How it is held under the threshold

The limiter counts what reaches the screen: it models the CSS `contrast()` it
has applied to the picture when it measures.

1. When any region has made five transitions of either kind (luminance or
   red) in the trailing second, the next frame is drawn at `contrast(0)`, an
   even grey.
2. Every cell is then constant, and an even grey is not red, so all cell
   transitions after that happen on that one frame and can make at most one
   more region transition of each kind. No region can exceed six transitions,
   three flashes, of either kind in any second.
3. Once a whole second has passed without a transition, contrast returns
   gradually (half the range a second), and only up to a ceiling of 80% of the
   level that last flashed. The ceiling itself recovers slowly (5% a second),
   so a clip that keeps flashing settles below the level where it flashes.
4. Cuts between clips are softened: while any region has made two transitions
   of either kind in the last second, or the picture is not at full contrast, a cut becomes a
   crossfade of at least one second.

Still pictures, slow fades and occasional cuts are never touched. If the page
cannot read its own picture, measuring stops and every cut is softened instead.

### How a video is sampled, and why Safari needs it

Reading a playing video back out of its `<video>` element (drawing the element
into a canvas, then reading that canvas) is a synchronous copy out of the media
pipeline in Safari (macOS WebKit). Reading several different videos that way
starved playback, whether every video every sample, two a sample or one a
sample in turn, while reading none or always the same one did not (the bisect
on #281, issue #284). Taking a WebCodecs `VideoFrame` from `<video>` via
`requestVideoFrameCallback` also starved macOS WebKit playback (issues #284
and #368). So the guard separates live `<video>` readback (`liveReads`, defaulting
to `!isWebKit()`, i.e. `false` when `navigator.vendor === 'Apple Computer, Inc.'`)
from its sampling paths. With `liveReads` on, it samples videos one of three ways:

- **On the GPU**, in Safari and every other WebKit browser where `liveReads` is
  turned on explicitly (`navigator.vendor` is `Apple Computer, Inc.`, which
  covers every browser on iPhone and iPad) with
  WebGL 2. No `<video>` is drawn into a 2D canvas and no `VideoFrame` is taken.
  Each sample uploads every video on show whose time has moved into one WebGL
  texture (`texImage2D`, a copy that stays on the GPU), builds its mipmaps, and
  draws the part `object-fit: cover` shows into that video's rows of a small
  atlas, so each pixel is the mean of the area of the frame it covers. One
  `readPixels` of the atlas into a pixel buffer brings back every video's small
  picture (72 by 54 pixels at most). The page does not wait for it: the read is
  fenced, and the sample is composed and measured on the first animation frame
  after the GPU has finished (usually the next one), with the small pictures
  drawn exactly as on the element path below. The next read begins on that
  same frame once the interval has passed, so sampling keeps pace with
  animation frames at 30 Hz as well as at 60 Hz. A video's transparency is
  kept, as the 2D canvas keeps it. If the GPU has not finished after
  100 ms (`GPU_WAIT_MS`), the guard waits for it, so measuring never stops.
  Every video is measured in every sample, as it was when
  the sample began; a paused video whose time has not moved is not uploaded
  again. The first PR run of this path (run 46815012641, before the read was
  made asynchronous) cut the stalls from 65 episodes to between 4 and 14. The
  WebGL context is let go when the guard stops. If WebGL 2 is missing or its
  context is lost, the guard takes the next path that the browser offers.
- **From presented frames**, in any non-WebKit browser with `requestVideoFrameCallback`
  and WebCodecs `VideoFrame` (current Chrome and Edge). The guard never
  draws a `<video>` element. Each video on show calls back when it presents a
  new frame, and the guard takes that frame as a `VideoFrame`, a handle on the
  decoded picture that copies no pixels, and closes the one it held before.
  Each sample draws the latest frame of every video into the measuring picture,
  so the 30 ms sample still sees every video as it is on screen. A frame is
  taken at most once per three quarters of the sample interval (22.5 ms): every
  frame of a 30 fps or slower clip, every other one at 60 fps. A video seen
  before it has called back, or a paused one whose time has moved (a seek), is
  taken once on the spot; a paused video whose time has not moved is not taken
  again. A video no longer on show, and every frame when the guard stops, is
  let go.

With `liveReads` off (the default on Apple WebKit) none of these runs:

- The guard never reads `<video>`
  elements or takes `VideoFrame` handles from them. Non-video layers
  (`<canvas>`, `<img>`) are still drawn and measured. While any unread `<video>`
  is on show, `fullyMeasured` is `false` and every cut is softened (`cutSeconds`
  is at least 1 s in standard mode and 2 s in calm mode), the same conservative
  behaviour as when the picture cannot be read.
  If the browser refuses to take a frame of a video that has one to show, the
  guard switches to the path below for good, so no video is left unmeasured.
- **From the element, on a budget** (`liveReads: true`), in a browser without
  them. Each sample reads at most two videos (`videoBudget`), the ones read
  longest ago, and draws the others from the small picture read for them last,
  so every video is still measured several times a second; a paused video is not
  read again while its time has not moved.

Either way the picture measured, the grid, the thresholds, the 30 ms interval
and the limiter are the same, and a video from another origin that cannot be
read stops measuring and softens every cut, as above. `guard.state()` says
which way videos are sampled (`videoSource`: `gl`, `frames` or `elements`), whether
live `<video>` reads are enabled (`liveReads`), and whether every visible source
was measured (`fullyMeasured`).

### Apple WebKit policy decision

Pending owner sign-off on #424: this release preserves
continuous playback on Safari and every iOS browser over live
pixel readback known to starve WebKit's decoder. The trade-off is open until the owner confirms it on #424. It is a bounded compromise,
not a claim that video on those browsers meets the flash threshold. Softened
cuts only reduce transitions between clips; they cannot detect or limit light/dark
alternation inside one clip. The first-screen flash warning and calm mode remain
the viewer controls, and precomputed per-clip flash traces are tracked in #351 as
the path to restore protection without reading playing WebKit video.

On WebKit an unread video makes the picture not fully measured from guard
construction, before the first animation sample, and throughout zero-size or
failed samples. Cuts therefore receive the one-second standard or two-second
calm minimum throughout that interval rather than briefly using an unsoftened
requested duration.

## Calm mode

Calm mode is on when the system asks for reduced motion
(`prefers-reduced-motion: reduce`). The visitor's own choice, kept in this
browser, overrides the system setting, and `?calm=1` or `?calm=0` in the
address overrides both. It is not part of a saved or shared composition.

| In calm mode | Effect |
| --- | --- |
| Start | Held on the first frame behind one play button |
| Changes | No automatic replacement, rest or moving territory; the visitor's own changes still apply |
| Filters | Bypassed |
| Cuts | Every cut is a crossfade of at least two seconds |
| Flashing | Greyed at two transitions of either kind in a second, so never more than one flash or red flash; contrast returns half as fast |

## On the page

The first screen shows a short warning that fast loops can flash, with the
**Calm mode** switch beside it and **OK** to dismiss it. Dismissing it is
remembered in this browser. A press anywhere else puts it away for this visit
only, so it never covers a panel. The same switch is in the **?** panel, and **C**
turns calm mode on or off at any time.

### Flash traces

Library clips are measured from precomputed flash traces, not by reading their
videos back. Reading a playing `<video>` into a canvas starved playback on macOS
WebKit, whether through a 2D canvas, `VideoFrame` or WebGL. A trace holds every
frame of one clip at the clip's own cadence (its source rate rounded up, at
least 30 and at most 120 frames a second, so a 60 fps clip keeps every frame),
area-averaged to a picture 72 pixels on its long side, the size the flash meter
itself measures. `tools/media/flash_traces.py` makes it with FFmpeg. Each trace is
keyed by the SHA-256 of the clip's bytes and listed, versioned, in
`library/flash-traces.json` beside the manifest. The pinned manifest itself is
unchanged.

`build_studio_site` writes the traces when it stages a site. With
`--flash-traces auto` (the default), it builds without them if FFmpeg is missing
or a clip cannot be traced: FFmpeg fails on it, it would exceed the 24 MiB trace limit, or a manifest path
leaves the library folder or cannot be read. FFmpeg is limited to local files, and its output is read in bounded
chunks, so an oversized trace is refused before it is held in memory. A clip with a variable frame rate is traced
at a constant rate (its average rate, rounded up); a frame shown for less than one trace step may not appear in it.
`required` refuses the build instead, and the macOS
WebKit proof uses `required`. `off` skips them.
`python3 -m tools.media.flash_traces <library folder>` traces a copy of a
library folder.

On the page, a clip's trace is fetched once the clip has passed its own digest
check. It is used only if its own digest matches the index. For each video on
show, the guard draws the trace frame at that video's current playback time where
the video sits: its cover crop, panel clip, opacity and CSS filter. It then
measures the composed picture with the same meter and limiter, so thresholds and
behaviour are unchanged. A clip without a trace, such as your own clips, is read
live where reading is safe. On WebKit it is left unread, and every cut is
softened while it is on show, as when a picture cannot be measured.

## In exported videos

A shared file is held to the same limit as the screen. The export
([`browser.export.js`](../../src/simvltanea/browser/browser.export.js)) uses
the same measurement and limiter, not a copy of them:

1. Every frame it writes is drawn into the same 72 by 54 measuring picture and
   measured on the same grid, regions and transition rules, at the frame's own
   time in the file (frame number over 24 frames a second), never the clock,
   so the same composition and seed give the same file.
2. The limiter's contrast is written into the frame itself: greyed at five
   transitions of either kind (luminance or red) in a second, returning slowly
   under a ceiling, exactly as on the screen. The limiter measures the frame
   as written, with the contrast applied and rounded to whole channel values,
   not a model of it, so what it counts is what the file holds. No region of
   the file exceeds six transitions of either kind in any second.
3. A cut between clips becomes a crossfade whenever the screen would soften
   it: the last frame before the cut dissolves into the incoming clip.
4. With calm mode on, the export uses calm mode's limits: greyed at two
   transitions, never more than one flash a second, and every cut a two-second
   crossfade.

After an export the dialog says what the limiter did, for example
"Flashing check: the picture was greyed 3 times to stay under 3 flashes a
second." or "Flashing check: nothing flashed past 3 flashes a second; the
picture is as composed." A composition that does not flash is written exactly
as it would be without the check. If the export cannot read its own frames,
it writes nothing and says so in one line; a file is never written unchecked.

The tests are
[`test_browser_export_safety.py`](../../src/simvltanea/browser/test_browser_export_safety.py).

## What the tests prove

On synthetic frames in Node, with a separate meter re-measuring every frame as
drawn:

- relative luminance matches the WCAG formula, and cells are equal-area means
  that model the applied contrast;
- full-screen flicker at 1, 3, 5 and 10 Hz counts two transitions a cycle;
  flicker over 23% of every region, bright-only flicker, changes under a tenth,
  still pictures, slow fades and single cuts count no flash;
- flicker at 5 to 25 Hz, half-screen flicker, an 8 Hz checkerboard, cuts every
  140 ms and 12 Hz noise are greyed within the first second and never exceed
  three flashes a second (one in calm mode);
- still, split, slowly fading, occasionally cut and 1 Hz pictures are never
  dimmed;
- contrast returns, without stepping back, once flashing stops;
- cuts are softened near flashing and in calm mode;
- red light: u'v' chromaticity and R / (R + G + B) follow the WCAG formulas,
  and the limiter's state reports red transitions, red flashes and the peak
  beside the luminance ones;
- a red and equal-luminance grey alternation at 4 and 10 Hz counts two red
  transitions a cycle and no luminance transition, and the limiter without the
  red rule never acts on it; red and black, and red and dark green over half
  the frame, count as red flashing;
- a red and grey flash that starts after a pink, orange or green lead-in is
  counted and limited all the same;
- a pink below the 0.8 ratio, two reds less than 0.2 apart, a steady red and a
  slow fade up to red count no red flash and are never dimmed;
- red flashing at 4 to 10 Hz is greyed within the first second and never
  exceeds three red flashes a second (one in calm mode);
- the same frames give the same bytes.

In headless Chrome on the staged Studio: the warning and switch are on the first
screen without covering the controls on phone and desktop widths; OK is
remembered; reduced motion turns calm mode on and `?calm=0` turns it off; the
choice is kept; **C** turns calm mode on and off, bypassing filters and
lengthening cuts; a canvas flashing at 10 Hz on the page is greyed within a
second; and a canvas flashing saturated red and an equal-luminance grey at
10 Hz is greyed within a second and, re-measured as it reaches the screen,
never exceeds three red flashes in any second.
Four videos flashing at 10 Hz are greyed on the frame path without a single
`<video>` element drawn into a canvas: one frame held per video, at most one
taken per 22.5 ms per video, and every frame taken closed by the time the guard
stops. The same four videos on the budgeted path are greyed with at most two
element reads a sample, and so are they in a browser that refuses to take
frames of a video. A paused video is taken once, not again while its time
stands, and again once it is seeked.

For exports, in headless Chromium on the staged Studio: three synthetic clips
flashing at 6 Hz are exported, decoded from the file with FFmpeg and measured
again by the same rule. No region exceeds six transitions in any second (three
in calm mode), while the same export with the limiter switched off, a switch
only the tests use, does exceed it, so the proof can fail. A composition that
does not flash gives the same bytes with and without the limiter; a cut stays
a cut in standard mode and becomes a crossfade in calm mode; the dialog
reports what the limiter did; and a page whose frames cannot be read refuses
to export. Under Node, the export's guard holds a saturated red and
equal-luminance grey flicker at 6 Hz, which makes no luminance transition, to
six red transitions a second (three in calm mode), while the same frames with
the limiter switched off exceed it. Colour pairs that flash right at a red or
luminance bound once contrast is reduced, where rounding to whole channel
values decides which side of the bound a frame falls, are held to the same
limit over twenty seconds of greying and recovery.

## Limits

The 10 degree field is taken as a third of the frame, which suits a laptop or a
monitor at arm's length; a very large screen viewed close is not modelled. The
red rule has no luminance floor, as the definition gives none, so a very dark
saturated red counts as red. The
model of CSS `contrast()` assumes the browser applies it per sRGB channel, as
Chrome does.
