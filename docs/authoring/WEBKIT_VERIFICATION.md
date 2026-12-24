# macOS WebKit verification

The `macOS WebKit playback` workflow runs on pull requests and pushes to `main`.
It uses `macos-15`, Node 22, and an isolated `playwright@1.65.0` installation with
its own WebKit browser. Missing public media, native audio support, or an
indeterminate probe fails the job. A positively unavailable native video backend
is recorded by the separate capability probe below; an unmeasured backend still
fails. There is no Linux, Chromium, synthetic-media, or mathematical fallback.

## Hosted-runner playback availability

Beginning 2026-12-03 at 12:10 UTC, every `main` run through
`e3ea6c24ffbc3a8bb0e9d9b7dc54583c3bf07155` failed with WebKit playback stalls
and readiness timeouts on the hosted `macos-15` Playwright WebKit runner. The cause is
recorded in the incident section below (`StageGuard` readback starving the decoder);
a standalone staged MP4 can still play on those runners, as the probe's `available`
result in run `47465555210` shows. The receipts do not distinguish a missing codec
from an unavailable GPU, so this document does not claim which runner component is
absent when the probe does report `unavailable`.

The verifier now performs a separate capability probe before it opens the
Studio. A muted, standalone `<video>` loads the first hash-verified staged MP4
directly, outside the application runtime, in a bare same-origin page that has no
Content-Security-Policy and does not load the Studio shell. The file is first
fetched in Node and must answer HTTP 200 as `video/mp4`, start with an ISO media
header and match the manifest's byte count, or the run fails instead of reporting
`UNAVAILABLE`. Two callbacks and advancing native
media time prove that the runner can play video. From that point onward the
ordinary sustained sessions run unchanged, and every real playback stall keeps
the existing assertion. An explicit codec rejection, or ten seconds with no
decoded callback and no media-clock movement, records `outcome: UNAVAILABLE`,
writes every probe observation to `playback-capability.json`, prints an
`UNAVAILABLE` message, runs the native-audio proof, and does not misreport the
environment as a Studio failure. A missing manifest, malformed media response, probe exception, or
ambiguous result still fails closed.

An `UNAVAILABLE` result is an infrastructure classification, **not** proof
of Safari/WebKit playback and not permission to mark a launch checklist item as
proven. It stays red: `receipt.pass` is `false`, the job fails, and the independent
native-audio render still runs and is recorded. Only a receipt whose capability status is `available` and whose seeded,
fresh, controls, native-audio, and requested diagnostic verdicts pass constitutes
playback evidence. The workflow file was intentionally not changed: the issue's
token does not authorize workflow edits.

The ordinary `build_studio_site` command stages the checked-out Studio and its
pinned public library, validating the manifest and media hashes. The proof
records the Git commit, macOS/browser versions, device descriptor, and hashes of
the staged files. Generated media and receipts remain below `var/`.

## 2026-12-03 hosted-runner incident

Two related failure modes were observed on `macos-15` in `2026-12-03`–`2026-12-04`:

- On `main` commit `5d874f3` (run `47247905195`) and PR #383 heads `20606bb` / `b18eed3`
  (run `47299798190`), the `seeded` session suffered 51–69 stall episodes up to 20.2 s
  (`Incoming clip did not present a frame in time`), while `fresh`, `held-sources`,
  and both `seek-cohort` arms timed out waiting for `compositionRuntime.ready` or
  failed in setup (`SETUP_OR_CAPTURE_FAILED` in the wrap diagnostic).
- On PR #383 head `f19b00c` (run `47231951084`), all five sessions timed out
  waiting for `compositionRuntime.ready`, retained zero sustained samples, and
  reported failed `blob:` requests.

**Cause:** On macOS WebKit (`macos-15`), `StageGuard` (`src/simvltanea/browser/browser.safety.js`)
read playing `<video>` frames back via `VideoFrame` / 2D canvas `drawImage`, which
starved WebKit's media decoder pipeline. Independently, `diagnose_webkit_wrap_plateau.js`
still assembled its candidate runtime from only 4 files instead of the 8-file
staged `runtime.js`.

**Fix:** `StageGuard` now disables live `<video>` readback on Apple WebKit
(`liveReads = !isWebKit()`, matching `navigator.vendor === 'Apple Computer, Inc.'`),
leaving `<video>` elements unread and softening cuts (`cutSeconds` at least 1 s in
standard mode and 2 s in calm mode) while continuing to measure non-video layers
(`<canvas>`, `<img>`) and keeping live `<video>` reads unchanged on non-WebKit
browsers. `diagnose_webkit_wrap_plateau.js` uses the shared 8-file `RUNTIME_PARTS`
list matching `studio_files()['runtime.js']`.

When the readiness wait fails, `collectInitializationSnapshot` records every
attempted resident across committed `active` nodes, in-flight `promoting` nodes,
and retired decks (`proofRetired`), including `nativeError: null` for any admitted
or promoting resident. Missing samples are reported as `UNKNOWN`. `UNAVAILABLE` is
reported only when every attempted resident across active, promoting, and retired
decks has `MEDIA_ERR_SRC_NOT_SUPPORTED` (`code === 4`) in both baseline sessions,
with no admitted or promoting resident, no `ready` state, and no page, runtime,
or HTTP failure. A codec query by itself is not sufficient. Even when
`UNAVAILABLE` holds, the independent native audio render still runs,
video-dependent checks are recorded as not applicable, and `receipt.pass`
remains `false` so a run with zero decoded video never passes the macOS playback
gate. Any admitted or promoting resident, mixed native result, or unrelated
initialization failure also remains red, and normal playback retains every stall,
controls, held-source, and seek-cohort assertion below.

### Follow-up evidence and diagnostic accountability

The recovery was not accepted from a single green run. The complete
`sustained-playback` job passed independently in runs `47463010965` and
`47463596466`: the first on #422's branch at `22d02f1`, the second on #383
(closed) at `27c5b34`, which is not a #422 head. The job then passed again on
`main` in runs `47480008858`
(the WebKit readback change) and `47480177776` (the pre-sample cut fix). These
are four complete hosted macOS/WebKit executions across four commits after
the red incident; they are evidence for the tested revisions, not a guarantee
against a future WebKit or runner regression.

In run `47463596466` the candidate wrap arm reported `NOT_REPRODUCED`, while its
diagnostic-only control arm reported `DIAGNOSTIC_ERROR`. The historical receipt
keeps the underlying raw errors, but its classifier exposed only the generic
outcome, so the precise cause cannot be responsibly reconstructed from the
public run summary. The classifier now emits `diagnosticReasons` with each page,
source, final native-media, or media-failure reason next to that outcome. A clean
arm emits an empty list. This does not turn either arm into an acceptance gate;
it makes any future control-arm error attributable instead of silently generic.

## Sustained playback

Two separate browser sessions run for 180 seconds each: seed `528316659` and a
fresh composition whose resulting seed/URL is retained. Both enable sound by
clicking the speaker. They read native current time and decoded media time every
137 ms, with application snapshots each second. Samples also retain the audio
clock, gain values and targets, each existing deck's source URL and native
duration, and explicit numeric playback-quality counters. In `?proof=1`, the
existing native frame callback also maintains distinct-media-time counters,
source epochs, and a monotonic maximum foreground gap. A preallocated 128-point
ring retains distinct callback changes; up to 16 retired sources retain their
final bounded trace and native error. Traces are read once per second, while
counters and maximum gaps are read on every poll. No additional frame observer
or playback action is installed. No init script, prototype
patch, analyser, canvas read, or retained-video registry is installed during
these baselines. Screenshots are omitted: Playwright's WebKit screenshot helper
injects a stylesheet even with caret hiding and animation changes disabled,
which produces an unrelated CSP error under the application's strict policy.

The gate checks joint clock/frame holds and decoded-frame holds independently;
either reaching two seconds fails. Increasing callback counts alone do not
prove progress. Two polling samples can contain the same decoded time after
one or more complete loops. Distinct native media-time changes and the retained
maximum gap resolve that ambiguity, including stalls that begin and recover
entirely between polls. Source retirement and replacement cannot erase a prior
maximum. Measurements include incoming visible decks and outgoing residents
throughout their transition.

Current receipts declare `progressSchema: 1`. Every sample must include supported,
consistent source identities, monotonic counters and maxima, and matching active
node/deck observations. Missing or malformed coverage fails the gate. Historical
receipts without this telemetry cannot prove continuity across a polling gap of
two seconds or more: reanalysis reports `INCONCLUSIVE` with `pass: false`, rather
than inventing a continuous freeze from matching endpoint phases. A dense,
observed hold still reports `FAIL`; no threshold has been relaxed. Both verdicts
block a successful verification receipt.

REST remains visible playback and never resets progress. REST intervals also
have separate hold and pause measurements. Only explicit global pause time is
excluded from the tracker; active no-progress time on either side is retained.
The sustained run itself never pauses, so a monotonic session suspension counter
also rejects a pause/resume hidden between host samples.

Receipts also require four persistent foreground slots, native wraps, a successor
in every initial slot, and no native media, runtime, page, HTTP, or unexplained
resource errors. Console errors retain their message and source location;
failed requests retain the URL and native failure details. Error timestamps
record when the runner received the event, with both epoch and monotonic clocks.
The document's `performance.timeOrigin` aligns those receipt times with media
samples and the application's proof-only resource-retirement events. They are
not exact browser emission timestamps. Navigation, sustained playback, controls
and browser-closing phases remain distinguishable. Every raw error is retained.

Births and natural succession follow logical residents, independently of physical
deck ownership. A verified same-clip decoder repair preserves that identity and
cannot satisfy the succession requirement. Its outgoing and incoming frame
histories still contribute independently to the original continuity limits.

Five narrowly evidenced resource outcomes are reported separately:

- A Blob error-1 message or cancelled Blob request follows verified retirement
  of that exact URL. The retirement must record a paused element at readyState
  0. Every subsequent sample through the end of capture is checked for reuse:
  the URL must never be a populated source or the current source of an active,
  populated deck. A stale `currentSrc` on a cleared inactive deck is permitted.
  Asynchronous delivery can lag disposal by seconds; the receipt records that
  delay without imposing an unrelated timing limit on confirmed disposal.
- A plain cancelled Blob request is followed within 1,000 ms by two distinct
  decoded times and increasing sequences on the same deck, source epoch and
  native source URL, with no native media error. Either sampled frames or the
  bounded native callback trace can supply that evidence. A later host poll may
  deliver the trace, but both callback timestamps must fall inside the original
  1,000 ms receipt window. Malformed, ambiguous or cross-epoch traces cannot
  qualify. This proves that the cancelled read did not terminate that source;
  callback counts alone are insufficient.
- A plain cancelled HTTP fetch follows an explicit application abort of that
  exact outstanding asset request by at most 1,000 ms.
- A cancelled hidden preparation read has the same owned deck, URL and epoch
  through priming, parking, fresh-frame verification and successful promotion.
  Its outgoing resident must continue progressing while the standby is parked.
  Only an independently proven retirement console record is excluded from its
  error association; another error for the same URL still rejects admission.
- A cancelled read of a loading hidden standby whose preparation then yields to a
  native-loop rescue. The same deck and source epoch must own the URL, never
  visible and without a native, console, HTTP or page error, in every sample up
  to its retirement; reach readyState 4 within 1,000 ms of the last sample before
  the cancel and keep it; and be retired as the next event the page records for
  that slot after the yield, within 1,000 ms of it. A standby that never loads,
  or is retired without that yield, still fails.

Each classification retains its raw-record reference and timing or frame
evidence. Unknown URLs, future retirements/aborts, other error types, and
unproven recovery fail. Independent two-second playback gates still reject
freezes, even when a resource cancellation has been explained.
Only the exact request-failure dialects `cancelled` and `net::ERR_ABORTED` qualify
as cancellations; each requires the same positive disposal, recovery, or explicit
fetch-abort evidence. The recovery and fetch-abort windows remain 1,000 ms.

All three pacing regimes must appear across the two runs combined; each run
reports its own coverage. A missing regime is a coverage failure, not proof of
a playback defect. They enforce at
most four foreground slots, five populated/playing session decks, and one
preparation lease. Sampled software counts do not measure hardware decoders or
every moment between samples.

## Separate interaction and audio checks

After both baselines, a new browser checks isolated tapping, shuffle,
forward/boomerang selection, portrait/landscape layout, Filters bypass/restoration
with its URL state and persistent media identities, global pause/resume,
the mobile population limit, and sound mute/unmute. All three sessions retain
the proof-only resource-retirement log. The interaction session reads existing
decks at the same 137 ms cadence and attaches a post-master meter, requiring
nonzero digital output and
silence when muted. These intentional actions never enter the continuity
measurements.

A separate native `OfflineAudioContext` renders four correlated 440 Hz sources
at gain `0.425` through the production `SimvltaneaLiveAudio` master chain. The
rendered sample peak must exceed `0.1` and remain at or below `0.891251`.
This checks sample peaks, not reconstructed true peaks, physical speaker output,
or human listening quality.

## Controlled held-source diagnostic

The workflow additionally passes `--held-source-diagnostic`. This adds a separate
180-second session; it does not replace either default baseline or change the
two-second hold threshold. The step allows 22 minutes and the job 35 minutes so
the additional work does not consume the original baselines' time allowance.

The source set comes from failed Apple run `42431559354` at PR #92 head
`5dc225a87684012a529bad97770e10a8883d3585`. Its original artifact `13597902240`
has SHA-256 `da5959ad179bf7bb4a942605edac0f859df70cf6fd0dfd76097d8d572a88d193`.
Seventeen dense observations recorded all four decoded positions and callback
counts unchanged for 2,648 ms. That failure remains unresolved.

The diagnostic copies the five complete original manifest entries for held
residents `107936da1aae`, `2f00e7f10d19`, `443fbc2c885a`, `c1d21417eede` and
predecessor `37b398494e0d`. Both the full and subset manifests must pass Studio's
existing schema gate. The pinned full-manifest digest and every selected forward
and boomerang file's full digest and byte length are checked. Only a separate
diagnostic server returns the subset manifest; file paths and bytes remain
unchanged. No asset is re-encoded and neither the staged site nor full library is
modified. The fixture, original URLs, full hashes, source run and helper digest
are retained in the artifact.

A public composition URL starts the predecessor alongside the three held
siblings with evolution off. Read-only observations must prove active decoded
progress and a decoded-time wrap for each. A public tap on panel 1 then chooses
the sole spare, `107936da1aae`. The resulting quartet and unchanged sibling
identities are checked. After the arriving source has decoded and wrapped,
the activity control enables evolution for the full 180-second measurement.
Sampling continues throughout the tap and handoff.

The receipt requires all five sources' exact hashes, active admission, multiple
advancing decoded observations, and a decoded-time wrap within one unchanged
slot/deck/birth/source epoch. The four held sources must also satisfy that
coverage during the sustained phase. Media-clock movement, passive prefetch,
missing samples or a requested seed cannot supply this proof. Brief native
`HAVE_METADATA` at a loop seam does not invalidate subsequent decoded callback
evidence. A brief `HAVE_NOTHING` media-backend reset that begins on every
resident deck at once (a host-wide stall) is
treated as a non-positive stall sample. The deck that reset (same slot, clip,
asset hash, deck, birth, source URL and epoch) must itself decode again. Proof
is two populated samples of that deck. Each must hold a frame decoded since its
last `HAVE_NOTHING` sample, shown by a rise in both the source-change and the
callback counters and a different decoded time. The second must also advance both
counters over the first, at a later decoded time, less than two seconds after it
and less than four seconds after the first reset sample. A frame still frozen
from before the reset does not count, and a drop in decoded time (a loop seam)
starts the pair again. A stall sample can count for this but never for a wrap,
and frames from a replacement owner of the same clip do not count.
Two seconds of native gap starts stall accounting, and a reset counts as a stall.
Up to two stall episodes are tolerated per tracked owner; a third fails, as does
a native gap maximum or a reset reaching four seconds. Unsupported telemetry
still fails.
Raw prelude samples stream to the bounded journal, including on failure.

This controlled four-active composition uses a manual mix, which suppresses
sparse resting. It reproduces the selected assets and one predecessor-to-successor
handoff, not the original wall timing, deck ages or complete ecological history.
The two default baselines retain ordinary population and rest coverage. A passing
diagnostic establishes that coverage for its tested revision, not a cause or
repair of the archived failure.

## Paired source-controlled seek experiment

`--seek-cohort-diagnostic` adds two further 180-second sessions, while requiring
all three original phases above. The reference arm explicitly sets
`nativeLoopSeekPauseBeforeSeek=false`; the candidate arm sets it to `true`.
A diagnostic-only initialization hook applies that option when Studio assigns
its newly constructed Session, before initial media admission. Start and end
option snapshots record that boundary. No production query or control is added.

The cohort comes from original failed run `42444130199`, head
`373e3870a82421ff99a1a3add283ddbece785697`, artifact `13602957458`
(SHA-256 `3eae6b8870706e0f5719f829af7108512e639aa10a83c7bb3baa73d3543ae522`).
The archived target's decoded gap was 3,221 ms despite an attempted recovery;
that failure remains preserved. Both arms use the same six full manifest entries
and hash-verified forward and boomerang bytes:

| Role | Source | Slot |
| --- | --- | --- |
| Peer | `2f949d8676d1` | 1 |
| Peer | `efe8ffd8c723` | 2 |
| Resident sibling | `3ffa0d345ed1` | 3 |
| Target | `8356ed30a9fe` | 4 |
| Target predecessor | `443fbc2c885a` | 4 |
| Incoming sibling | `99835e485b6e` | 3 |

The adapter begins with the two peers, resident sibling and predecessor in Hold.
After decoded wraps are observed, it supplies pinned Blob items to the actual
`Session.reconcile` API: predecessor to target, then resident to incoming sibling.
The second transition starts after observing the resident's next phrase. Native
priming, seam waiting, crossfading, the preparation lease, persistent media
elements and audio graph remain owned by Session. The adapter never calls a
video's play, pause or seek methods. It verifies the manifest and incoming bytes
again in the browser and records admission hashes and exact transition samples.

Setup must prove all six sources decoded and wrapped, unchanged sibling and
slot identities, and actual incoming-sibling decoded advances while the target
and outgoing sibling coexist. Raw priming observations are retained separately
from qualified overlap evidence. The final quartet stays in Hold for 180 seconds
and must each decode and wrap again. This reproduces source identities and
transition order, not original wall timing, deck ages or ecological history.

Each arm preserves its unmodified `analyse()` verdict, including the expected
natural-succession failure for a fixed composition. A separate named controlled
verdict marks only succession as not applicable. Every other original check,
including the two-second decoded hold, observation coverage, errors, native
wraps and resource limits, remains required, together with the cohort coverage.
The candidate controlled verdict is required; the reference arm is diagnostic.
Neither can replace any original phase's full natural-evolution verdict.

The required candidate has one bounded retry for the observed WebKit setup
flake. It is eligible only when every ordinary playback check and intervention
check passed and the only failed source-coverage checks are
`siblingIncomingOverlap`, `preludeNativeProgress`, or `strategiesMatch`.
`preludeNativeProgress` is eligible only when the page lost its progress
observation. A measured native gap of 2000 ms or more stays terminal. Run
48023943400 (commit `066ad6c`, the macOS flake named in issue 655) failed
only that check because prelude samples 101-105 recorded a native gap of
3929 ms while the page was running and visible; that receipt does not retry.
An overlap failure retries only when both recorded rows are present and valid.
A row that fails validation, or a failure with no detail, stays terminal. The
first attempt and its complete evidence remain in the artifact, the retry uses
a separately named JSON and journal, and the receipt records the failed checks
that authorized it. At most one retry runs, and its complete controlled verdict
must pass. Any sustained-source, continuity, identity, resource, media,
intervention, infrastructure, or other regression fails immediately without a
retry.

Both arms keep the same production standby-rescue policy enabled; only the
pause-before-seek operation differs. Held composition can cross a physical
decoder change only with a complete, source-owned repair receipt and independent
fresh-frame and retirement evidence. Logical clip identity and birth time must
remain unchanged. Missing, stale or unrelated bridge evidence fails coverage;
native wraps are never inferred by joining frames from different sources.

Attempt attribution uses authoritative `nativeLoopSeek` proof receipts, joined
to exact cohort slot, source hash, URL and epoch after option assignment. The
ordinary event ring is retained but not double-counted: its wall timestamp is
recorded separately from the proof receipt. Missing receipts or a mismatched
strategy fail attribution. Zero attempts is `NOT_EXERCISED`; observed recovery
does not alone establish a causal improvement over the reference arm. The
original failures, all raw JSON/NDJSON, both verdicts, source hashes and strategy
substep receipts remain in the uploaded artifact without trimming.

## Native loop-seek recovery evidence

`progressSummary.nativeLoopSeek` retains attempted, recovered, rejected and
interrupted counts plus at most sixteen receipts in traced samples. `dropped`
reports receipt eviction; totals survive the ordinary 256-event log. Each receipt
identifies its source URL and epoch. Attempts include the observed native seam,
seeking state, accumulated simulation time and forward seek target. Recovery
requires two distinct nonseeking frames with uninterrupted source ownership.

These records do not reset or exclude any frame-progress gap. A causal assessment
must inspect the original native samples, attempt and recovery records, and the
unchanged continuity gates. Zero attempts means the mechanism was not exercised,
even if the run passed. Missing or evicted evidence cannot establish an otherwise
unobserved successful recovery. Historical failures remain retained separately.

## Running on a Mac

From a clean checkout, install the pinned browser in a temporary directory:

```bash
export NODE_PATH="$(mktemp -d)/node_modules"
npm install --prefix "${NODE_PATH%/node_modules}" --no-save --package-lock=false --ignore-scripts playwright@1.65.0
node "$NODE_PATH/playwright/cli.js" install webkit
python3 -m tools.publishing.build_studio_site --output var/site/macos-webkit
node src/simvltanea/browser/verify_webkit_sustained.js var/site/macos-webkit var/proofs/macos-webkit --held-source-diagnostic --seek-cohort-diagnostic
```

The workflow uploads `var/proofs/macos-webkit/` on success or failure, including
setup/build logs, source identity, raw samples, individual checks, and the final
receipt. During each sustained run, an asynchronous NDJSON journal appends one
bounded record at a time, honoring stream backpressure. It records run metadata,
samples, coarse snapshots and raw errors, preserving partial evidence if the
process terminates. Records over 2 MiB or stream write/flush failures fail the
run. Full-result JSON is serialized only after measurement finishes; the growing
result is never synchronously rewritten during playback. A partial journal
cannot count as a completed passing run. A failure in one sustained run does not
skip the other run.

Analyzer and journal regressions run without a browser:

```bash
python3 -m unittest src.simvltanea.browser.test_webkit_verifier src.simvltanea.browser.test_webkit_held_sources src.simvltanea.browser.test_webkit_seek_cohort src.simvltanea.browser.test_webkit_seek_adapter
```

Reanalysis writes a separate derived receipt and retains the original artifact
and its hash. It does not turn historical missing telemetry into positive proof.

This is an Apple desktop WebKit/media-backend check with an iPhone viewport
profile. It does not certify physical iPhone Safari, mobile hardware decoder
limits, audible loop seams, or frame-perfect rendering between observations.

## Physical iPhone: the device check page

The macOS job above certifies desktop WebKit only. The device check page closes
that gap on a real phone. It is staged with the Studio as `check.html`, and the
help overlay (`?`) links it as **Check this device**.

The page embeds the Studio (`watch.html?seed=1&mix=s0.1.2.3&evolve=0`) from the
same site, so it plays the four lowest clip ids of the library in four strips
with changes held. One tap on the playing picture lands inside the Studio's own
document, which iOS requires before Web Audio may start. Once every panel plays
on with sound, the page measures one fixed minute. The time from the tap to that
point is recorded as `settle_ms`, at most ten seconds. It checks seven items:

| Item | Passes when |
| --- | --- |
| `panels` | Four panels start playing their clips |
| `frames` | Each panel presents at least five new frames a second, or advances its time in half the samples |
| `sound` | Sound starts after the tap, and each panel's analyser RMS reaches 0.001 |
| `stalls` | No panel stops advancing for two seconds or more |
| `orientation` | The screen is turned at least once, and no loop is reset or replaced |
| `errors` | No media error and no Studio runtime error |
| `foreground` | The page stays on screen for the whole minute |

Frames are counted with `requestVideoFrameCallback` where the browser has it,
and from `currentTime` progress otherwise. The sound analysers tap each panel
after its own gain, before the mix. Pauses of half a second or more are listed
per panel in `stalls_ms`.

At the end the page names each item as Pass or Fail in plain words and shows a
receipt with a **Copy receipt** button. The receipt is one line of canonical
JSON: sorted keys, no spaces, integers only. It holds the following fields:

- the device descriptor read from the user agent;
- the viewport;
- the commit from the site's `build.json`, written by `build_studio_site`;
- the per-panel measurements and the results;
- `digest`, the SHA-256 of the receipt without its digest.

The same results always give the same bytes. The page sends nothing anywhere;
its only requests are the site's own files.

### Running it on an iPhone

1. Open `check.html` on the deployed Studio, or on a site built locally with
   `python3 -m tools.publishing.build_studio_site` and served over the network.
   Use Safari, turn the ringer and volume up, and keep the phone unlocked.
2. When the page says **Ready**, tap the playing picture once, away from its
   buttons.
3. While it runs, turn the phone sideways and back once. Keep the page on
   screen until the results appear, about a minute later.
4. Tap **Copy receipt**. Paste it into a file, for example
   `var/proofs/iphone-receipt.json`, and check it:

```bash
python3 -m tools.verification.verify_device_receipt var/proofs/iphone-receipt.json --platform iPhone
```

The verifier recomputes the digest and refuses an edited copy. It requires the
commit to exist in this repository and every item to have passed. It prints the
device, the viewport and the commit it accepted.

### Recording the run

Add a row to the table below with the date, the device and iOS version, the
commit, and the digest. Put the full receipt in a `json` code block under the
table. A failing receipt is recorded the same way, with the failing items
named; it does not close #89.

| Date | Device | iOS | Commit | Digest |
| --- | --- | --- | --- | --- |
| No run yet | | | | |

### Proving the page without a phone

`tools/verification/test_device_check.py` runs the page in headless Chromium
over synthetic fixture clips. Where Playwright's WebKit is installed, it also
runs the page in WebKit. Each run taps once, turns the viewport to landscape and
back, and finishes with a passing receipt that the verifier accepts. A copy
with one undecodable clip fails, and its `errors` item names that clip. The
same run is available by hand:

```bash
python3 -m tools.verification.run_device_check            # add --engine webkit or --broken
```

Neither engine here is a phone. The headless runs prove the page and its
receipt, not playback on iPhone hardware.
