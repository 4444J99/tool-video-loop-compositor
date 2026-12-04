<<<<<<< HEAD
# Process and proof

SIMVLTANEA separates behaviour that automated tests prove from review that only the owner can perform. The launch checklist records each request, its test evidence and any remaining owner-only check. It does not turn an open artistic decision into an engineering claim.

The public versions catalog records source-pinned engineered versions and identifies where a replay uses the current public clip library because historical media is unavailable. Dates are source-commit dates in UTC; a successful deployment alone does not certify playback.

## Read the records

- [Launch readiness](https://github.com/4444J99/tool-video-loop-compositor/blob/main/docs/LAUNCH.md): claims, proof tests and owner-only checks.
- [Iterations catalog](https://loop-compositor-studio.pages.dev/iterations.html): the public version history.
- [About SIMVLTANEA](https://loop-compositor-studio.pages.dev/about/): a plain-language introduction.
- [Studio](https://loop-compositor-studio.pages.dev/#watch): the current public Studio.
||||||| 37cf55d
=======
# Process

SIMVLTANEA was made through recovery, separation, testing, and publication. This is a curated chronology: each entry selects the records that explain a change and links back to evidence. Archived conversations are summarized by identifier rather than reproduced. The archive contains no substitute for review of the linked artifact.

## 2017-08-17 — TripTicks establishes the lineage

TripTicks, published by ETCETER4, is the verified historical three-panel instantiation. Its surviving encode establishes a lineage, not the full present system or its unavailable original media. The [project manifest](../archive/PROJECT_MANIFEST.md) records what is verified and what remains missing; the [surviving video](https://www.youtube.com/watch?v=PHP7mOJT60I) is the public artifact.

## 2026-09-05 — The Portvs incubator becomes an N-loop engine

Work in the Portvs `triptych-video-canon` incubator separated the reusable composition engine from any one artwork. [THRD-001](../archive/chatgpt/threads/THRD-001_pr9-verification-and-paired-layouts.md) records the paired-layout invariant, [THRD-002](../archive/chatgpt/threads/THRD-002_handoff-located-sources-to-composition-engine.md) and [HNDF-002](../archive/chatgpt/handoffs/HNDF-002_visual-form-canon-next-tranche-handoff.md) bound the move from recovered sources to an executable Artifact 001, and [Portvs PR #9](https://github.com/organvm/portvs/pull/9) is the incubator milestone.

## 2026-09-06 — Continuity is proved and handed off

The implementation moved from model tests to native-browser evidence. [THRD-007](../archive/chatgpt/threads/THRD-007_independent-browser-continuity-proof-c3fbae7d.md) describes the independent orientation-continuity probe, [RCPT-001](../archive/chatgpt/receipts/RCPT-001_browser-continuity-receipt-2026-09-06.md) records its result, and [HNDF-001](../archive/chatgpt/handoffs/HNDF-001_autonomous-handoff-nloop-to-rendered-system.md) hands the verified N-loop work onward as a rendered system.

## 2026-09-10 — SIMVLTANEA becomes the canonical home

The [closeout plan](plans/2026-09-10-closeout.md) records extraction from Portvs into a governed repository, while [identity migration](governance/IDENTITY_MIGRATION.md) keeps TripTicks as an historical instantiation and Portvs as incubator. The [project manifest](../archive/PROJECT_MANIFEST.md) names the resulting lineage: TripTicks (2017), Portvs incubation, and SIMVLTANEA (2026).

## 2026-11-06 — The Browser Studio is published

The Studio made independent clocks and authored layouts directly playable in a client-only browser page, then publishing staged that page with a pinned public library rather than private source media. [PR #51](https://github.com/4444J99/tool-video-loop-compositor/pull/51) is the Studio milestone, [PR #87](https://github.com/4444J99/tool-video-loop-compositor/pull/87) is the staged-library publishing milestone, and the [Browser Studio guide](authoring/BROWSER_STUDIO.md) describes the result.

## 2026-11-07 — The library demo becomes a living field

The public demo grew from a staged clip set into continuous playback with deliberate succession and recovery. [PR #88](https://github.com/4444J99/tool-video-loop-compositor/pull/88) joined the Studio, library, and playback ecology while retaining reviewed, reproducible public media; the [public demo guide](authoring/PUBLIC_DEMO.md) and [playback record](authoring/STUDIO_PLAYBACK.md) preserve those boundaries.

## 2026-12-01 — Launch work turns features into a public path

A first-minute welcome, an end-to-end browser journey, a launch ledger, and captures made from the running Studio turned the engineering system into a legible public release. These landed in [PR #201](https://github.com/4444J99/tool-video-loop-compositor/pull/201), [PR #199](https://github.com/4444J99/tool-video-loop-compositor/pull/199), [PR #204](https://github.com/4444J99/tool-video-loop-compositor/pull/204), and [PR #249](https://github.com/4444J99/tool-video-loop-compositor/pull/249). [The launch record](LAUNCH.md) ties each ask to proof and separates automated evidence from checks only the owner can make.

## 2026-12-02 — The deployed Studio is checked end to end

Launch closed with a check of the same deployed Studio visitors receive, complementing the repository build, browser journey, accessibility, and public-media checks rather than treating an upload as proof of playback. [PR #335](https://github.com/4444J99/tool-video-loop-compositor/pull/335) is the live-check milestone; the [deployment guide](authoring/STUDIO_DEPLOYMENT.md) and [launch record](LAUNCH.md) give its operational context.
>>>>>>> origin/main
