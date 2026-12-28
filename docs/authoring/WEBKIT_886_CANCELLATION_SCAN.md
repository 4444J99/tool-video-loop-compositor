# Issue #886 cancellation scan — 2026-12-28

Offline comparison of saved `macos-webkit` playback reports for the controls-arm
cancellation reported in issue #886 ("a visible incoming deck's read is
cancelled 91 ms before its retirement"). Tool:
`tools/verification/playback_cancellations.py` (standard library only, no
network). Tests: `tools/verification/test_playback_cancellations.py`.
Runnable example: `examples/playback-cancellation/report.json`.

Visibility is read from the latest retained sample at or before the
cancellation wall; a deck counts as visible when it is active, has weight > 0,
or still reports a foreground progress trace.

## Evidence checked (public artifacts only)

- Run `51775144181` (PR #885 test head `952d27f`), **attempt 1** and
  **attempt 2** artifacts `macos-webkit-952d27f…` (both downloaded, not
  expired).
- Two further public occurrences: run `51948639378` (`main` push, artifact
  `macos-webkit-85699ef…`) and run `51932192157` (artifact
  `macos-webkit-d180d75…`).

## What the table shows

Attempt 1 reproduces the issue row exactly: `controls.json` wall 10949,
blob `…82d1cd42`, deck `loop-2/1`, **visible** (weight 0.47, foreground),
last observed play at wall 10512 (+437 ms), retirement offset **+91 ms**,
nearest handoff context `handoff-deferred:fade` at +94 ms. The other three
attempt-1 controls cancellations are hidden standbys (weight 0, not
foreground) with retirement offsets −733, −213, −65 ms.

Attempt 2 controls has no matching visible-mid-handoff cancellation. Its
wall-10370 cancel hit `loop-4/1` blob `…a43dfffc` while the deck was still
hidden (weight 0, not foreground at the last pre-cancel sample); the deck
only reached weight 0.86 / foreground at wall 10625, ~255 ms *after* the
cancel — the reverse ordering of #886. A second cancel of the same blob at
wall 20498 came 119 ms *after* its retirement while the deck faded out
(weight 0, foreground still set).

Second public occurrence — run `51948639378` `controls.json` wall 13256:
`loop-3/1` visible mid-handoff (weight 0.29, foreground), last play +124 ms
before the cancel, retirement +9796 ms later, no adjacent
`handoff-deferred`. Run `51932192157` `controls.json` wall 2903 cancelled a
fully active deck (`loop-2/0`, weight 1) with last play +211 ms and
retirement +7137 ms later.

## Findings

- Across the four `controls.json` reports (13 cancellations), four rows are
  visible-deck cancellations and nine are hidden/standby reads. Visible
  cases split into two shapes: mid-handoff incoming decks (attempt 1
  #886 event, run `51948639378`) and already-active decks
  (`51932192157`, plus fading-out rows).
- Only the attempt-1 event pairs the cancellation with retirement ~91 ms
  later and an immediate `handoff-deferred` (`fade`, `noProgressMs` 800).
  Every other visible cancellation retires seconds later or had already
  retired, with no deferred handoff at the cancel.
- Hidden/standby cancellations dominate and retire within ~1 s, consistent
  with the already-classified disposal paths in WEBKIT_VERIFICATION.md.
- The attempt-2 wall-10370 row shows the ordering can also run the other
  way: a hidden preparation read cancelled shortly *before* its deck became
  visible, which the retirement-order skew rule does not cover either.

## Gaps and uncertainty

- Sample cadence is ~1 s (137 ms polling inside, 1 s snapshots), so
  "last play" and visibility are bounded by the nearest retained sample,
  not the exact cancel instant. The +91 ms retirement offset is
  event-to-event and exact.
- Whether WebKit dropped the read or runner clock skew caused the
  attempt-1 ordering is still not established; this scan only confirms the
  pattern recurs on visible incoming decks. The extra occurrences lack the
  tight retirement coupling, so they neither confirm nor refute skew.
- `WebKitBlobResource error 1` console/request records were excluded per
  the verifier's cancellation dialects; they are retained in the raw
  reports.
- Only `controls.json` was compared in detail; `fresh`, `seeded`,
  `held-sources` and `seek-cohort-*` in the same artifacts contain
  additional cancellations (mostly hidden or active-deck navigation reads)
  scannable with the same tool.
