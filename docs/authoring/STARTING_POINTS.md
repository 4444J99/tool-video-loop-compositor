# Studio starting points

The Studio ships eleven starting compositions. Each plays clips from the public
library and shows a different relationship between its loops: unison, cross
rhythms, a slow drift, opposites and so on. The names describe the
relationship plainly. They are not titles.

## Open one

Press **S**, or the bookmark icon, to open **Compositions**. Under **Starting
points**, one click opens a composition. It loads at that composition's address,
the same way a shared link does. Each link below does the same.

| Name | Relationship | Link | File |
| --- | --- | --- | --- |
| Four loops of the same length, in unison | Unison | [open](https://loop-compositor-studio.pages.dev/?seed=1&rv=2&mix=s59.92.105.139&seconds=134&evolve=0&name=Four+loops+of+the+same+length%2C+in+unison#watch) | [unison.simvltanea.json](../../examples/starting-points/unison.simvltanea.json) |
| Two loops, two against three | Two against three | [open](https://loop-compositor-studio.pages.dev/?seed=2&rv=2&mix=s148.70&seconds=117&evolve=0&name=Two+loops%2C+two+against+three#watch) | [two-against-three.simvltanea.json](../../examples/starting-points/two-against-three.simvltanea.json) |
| Two loops, three against four | Three against four | [open](https://loop-compositor-studio.pages.dev/?seed=3&rv=2&mix=s239.10&evolve=0&name=Two+loops%2C+three+against+four#watch) | [three-against-four.simvltanea.json](../../examples/starting-points/three-against-four.simvltanea.json) |
| One loop twice as long as the other | One against two | [open](https://loop-compositor-studio.pages.dev/?seed=4&rv=2&mix=s1.16&seconds=105&evolve=0&name=One+loop+twice+as+long+as+the+other#watch) | [double-length.simvltanea.json](../../examples/starting-points/double-length.simvltanea.json) |
| Two loops one frame apart, drifting out of step and back | Slow drift | [open](https://loop-compositor-studio.pages.dev/?seed=5&rv=2&mix=s309.102&seconds=219&evolve=0&name=Two+loops+one+frame+apart%2C+drifting+out+of+step+and+back#watch) | [slow-drift.simvltanea.json](../../examples/starting-points/slow-drift.simvltanea.json) |
| The shortest loop in the library beside the longest | Shortest meets longest | [open](https://loop-compositor-studio.pages.dev/?seed=6&rv=2&mix=s287.268&evolve=0&name=The+shortest+loop+in+the+library+beside+the+longest#watch) | [shortest-and-longest.simvltanea.json](../../examples/starting-points/shortest-and-longest.simvltanea.json) |
| Four loops of unrelated lengths | No common beat | [open](https://loop-compositor-studio.pages.dev/?seed=7&rv=2&mix=s19.39.111.37&evolve=0&name=Four+loops+of+unrelated+lengths#watch) | [unrelated-lengths.simvltanea.json](../../examples/starting-points/unrelated-lengths.simvltanea.json) |
| Three loops with no mood, colour or shot size in common | Opposites | [open](https://loop-compositor-studio.pages.dev/?seed=8&rv=2&mix=s24.80.384&evolve=0&name=Three+loops+with+no+mood%2C+colour+or+shot+size+in+common#watch) | [opposites.simvltanea.json](../../examples/starting-points/opposites.simvltanea.json) |
| Close-ups beside wide shots | Near against far | [open](https://loop-compositor-studio.pages.dev/?seed=9&rv=2&mix=s4.3.8.10&evolve=0&name=Close-ups+beside+wide+shots#watch) | [close-ups-and-wide-shots.simvltanea.json](../../examples/starting-points/close-ups-and-wide-shots.simvltanea.json) |
| Four green, serene loops together | Kindred | [open](https://loop-compositor-studio.pages.dev/?seed=10&rv=2&mix=s20.50.65.94&evolve=0&name=Four+green%2C+serene+loops+together#watch) | [green-and-serene.simvltanea.json](../../examples/starting-points/green-and-serene.simvltanea.json) |
| Four loops of one length in canon, each a quarter turn behind | Canon | [open](https://loop-compositor-studio.pages.dev/?seed=11&rv=2&mix=s59.92.105.139&seconds=134&evolve=0&clock=sync&cycle=67%2F12&phases=even&name=Four+loops+of+one+length+in+canon%2C+each+a+quarter+turn+behind#watch) | [canon.simvltanea.json](../../examples/starting-points/canon.simvltanea.json) |

Each file is an ordinary `simvltanea.composition/2` file, so **Open file**, a
drop or the add-yours picker opens it too. See
[Studio compositions](STUDIO_COMPOSITIONS.md) for the format.

## What each one shows

A loop's length is its boomerang clip's duration, floored to whole frames at
24 fps. This is the clock the Studio runs the loop on. Every point holds its
loops (`evolve=0`), so the relationship stays on screen until you change it.
Every point uses at most four panels, the most a phone plays, so it plays the
same everywhere.

| Relationship | The loops |
| --- | --- |
| Unison | Four loops of 134 frames each. They turn around together every 5.6 s. |
| Two against three | 72 and 108 frames (3 s and 4.5 s). They meet every 9 s. |
| Three against four | 72 and 96 frames (3 s and 4 s). They meet every 12 s. |
| One against two | 70 and 140 frames. The short loop turns twice for each long turn. |
| Slow drift | 72 and 73 frames. They slip one frame further apart each turn and meet again after 219 s, the length of the piece. |
| Shortest meets longest | The shortest boomerang clip in the library (20 frames) beside the longest (169 frames). |
| No common beat | 89, 97, 113 and 131 frames, all prime. No two loops turn around together again within the piece. |
| Opposites | A close-up, a medium shot and a wide shot. No two share a palette colour or a mood. |
| Near against far | Panels alternate a close-up and a wide shot. |
| Kindred | Four loops, each with green in its palette and a serene mood. |
| Canon | The four unison loops of 134 frames, clocked in sync with a master cycle of 134 frames (67/12 s) and even phases: each starts a quarter of a turn after the one before, so one turn passes from panel to panel. |

Where the lengths share a cycle that fits, the piece length is a whole number
of those cycles. Each pass then ends on a shared downbeat.

The canon uses the Studio's [clocking](BROWSER_STUDIO.md#clocking) (#238). Play
modes' round plays the very same clips on every loop, which the Studio never does
(no clip plays twice at once), so the Studio's canon is four distinct loops of one
length, each a phase behind the last.

One relationship from [play modes](../architecture/PLAY_MODES.md) is not here,
because the Studio cannot show it honestly yet:

- **Oldest meets newest** needs capture times. The public manifest leaves them
  out on purpose, so the public library cannot order clips by date.

## When the library changes

A composition names its clips by their number in the Studio's pool. That pool is
the library's clips in id order. Each starting point therefore also records the
public id of every clip it plays. The Studio lists a point only when those
numbers still name those clips in the library on the page. If the library
changes, the point is hidden. It never plays other clips. With the built-in
loops (`gen=1`) or your own videos, the dialog says the starting points need the
public library.

`fixtures/public-library-pin.json` pins the public manifest: every id and loop
length in pool order, and the tags of the clips the points use. The tests check
every point against it. To check the live library, or to refresh the pin after
the library is republished:

```bash
python3 -m tools.verification.verify_starting_points           # against the pin
python3 -m tools.verification.verify_starting_points --live    # against the live public manifest
python3 -m tools.verification.verify_starting_points --live --write-pin
```

The check exits 1 and names the point and the clip id when a point no longer
resolves or its clips no longer keep its relationship (for example, lengths no
longer in the ratio 2 : 3). It downloads the manifest only, never a clip.

## Where it lives

| Piece | Location |
| --- | --- |
| The ten points, their composition records and the gallery | `src/simvltanea/browser/browser_starting_points.py` |
| Gallery staged beside the Studio | `starting-points.json` (written by `stage_studio`) |
| Resolving a gallery against the library on the page | `startingPoints` in `src/simvltanea/browser/browser.studio.js` |
| Composition files | `examples/starting-points/` (rewrite with `python -m simvltanea.browser.browser_starting_points --write examples/starting-points`) |
| Pinned public manifest | `fixtures/public-library-pin.json` |
| Checker | `tools/verification/verify_starting_points.py` |
| Tests | `src/simvltanea/browser/test_browser_starting_points.py`, `tools/verification/test_verify_starting_points.py` |
