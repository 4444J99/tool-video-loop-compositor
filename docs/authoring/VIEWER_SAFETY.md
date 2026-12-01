# Viewer safety

Several fast loops playing at once can flash. The Studio measures what it
shows, holds flashing under the general flash threshold (no more than three
flashes in any one second over a large area), honours the system
reduced-motion setting with a calmer default, and says so on the first screen.

The code is [`browser.safety.js`](../../src/simvltanea/browser/browser.safety.js);
its tests are [`test_browser_safety.py`](../../src/simvltanea/browser/test_browser_safety.py).

## What is measured

About thirty times a second the page draws what the panels show into a small
canvas (72 by 54 pixels): each clip where it sits on screen, cropped to its
panel, at its own opacity and filter, onto black. That picture is reduced to a
24 by 18 grid of equal-area cells, each the mean
[relative luminance](https://www.w3.org/TR/WCAG22/#dfn-relative-luminance) of
its pixels.

| Term | Rule |
| --- | --- |
| Cell transition | The cell's luminance moves at least 0.1 (a tenth of the maximum) away from its last extreme, in the opposite direction, and the darker of the two states is below 0.8 |
| Region | Any block a third of the frame wide and a third high, about a 10 degree field at ordinary viewing distance; every position is checked |
| Region transition | At least a quarter of the region's area made a cell transition the same way within 250 ms, counting only cell transitions newer than the region's previous transition, and that previous transition went the other way |
| Flash | A pair of opposing region transitions, so three flashes are six transitions |

Only bright-only changes (both states at 0.8 or above), changes smaller than a
tenth, and changes over less than a quarter of every region are left
uncounted, as the threshold allows.

## How it is held under the threshold

The limiter counts what reaches the screen: it models the CSS `contrast()` it
has applied to the picture when it measures.

1. When any region has made five transitions in the trailing second, the next
   frame is drawn at `contrast(0)`, an even grey.
2. Every cell is then constant, so all cell transitions after that happen on
   that one frame and can make at most one more region transition. No region
   can exceed six transitions, three flashes, in any second.
3. Once a whole second has passed without a transition, contrast returns
   gradually (half the range a second), and only up to a ceiling of 80% of the
   level that last flashed. The ceiling itself recovers slowly (5% a second),
   so a clip that keeps flashing settles below the level where it flashes.
4. Cuts between clips are softened: while any region has made two transitions
   in the last second, or the picture is not at full contrast, a cut becomes a
   crossfade of at least one second.

Still pictures, slow fades and occasional cuts are never touched. If the page
cannot read its own picture, measuring stops and every cut is softened instead.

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
| Flashing | Greyed at two transitions in a second, so never more than one flash; contrast returns half as fast |

## On the page

The first screen shows a short warning that fast loops can flash, with the
**Calm mode** switch beside it and **OK** to dismiss it. Dismissing it is
remembered in this browser. A press anywhere else puts it away for this visit
only, so it never covers a panel. The same switch is in the **?** panel, and **C**
turns calm mode on or off at any time.

## In exported videos

A shared file is held to the same limit as the screen. The export
([`browser.export.js`](../../src/simvltanea/browser/browser.export.js)) uses
the same measurement and limiter, not a copy of them:

1. Every frame it writes is drawn into the same 72 by 54 measuring picture and
   measured on the same grid, regions and transition rules, at the frame's own
   time in the file (frame number over 24 frames a second), never the clock,
   so the same composition and seed give the same file.
2. The limiter's contrast is written into the frame itself: greyed at five
   transitions in a second, returning slowly under a ceiling, exactly as on
   the screen. No region of the file exceeds six transitions in any second.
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
- the same frames give the same bytes.

In headless Chrome on the staged Studio: the warning and switch are on the first
screen without covering the controls on phone and desktop widths; OK is
remembered; reduced motion turns calm mode on and `?calm=0` turns it off; the
choice is kept; **C** turns calm mode on and off, bypassing filters and
lengthening cuts; and a canvas flashing at 10 Hz on the page is greyed within a
second.

For exports, in headless Chromium on the staged Studio: three synthetic clips
flashing at 6 Hz are exported, decoded from the file with FFmpeg and measured
again by the same rule. No region exceeds six transitions in any second (three
in calm mode), while the same export with the limiter switched off, a switch
only the tests use, does exceed it, so the proof can fail. A composition that
does not flash gives the same bytes with and without the limiter; a cut stays
a cut in standard mode and becomes a crossfade in calm mode; the dialog
reports what the limiter did; and a page whose frames cannot be read refuses
to export.

## Limits

The 10 degree field is taken as a third of the frame, which suits a laptop or a
monitor at arm's length; a very large screen viewed close is not modelled. The
red flash threshold (saturated red transitions) is not measured separately. The
model of CSS `contrast()` assumes the browser applies it per sRGB channel, as
Chrome does.
