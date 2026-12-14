# About SIMVLTANEA

SIMVLTANEA places independent video loops together in one screen. Each loop keeps its own clock, while an authored layout determines how the loops share the space. Turning the screen changes the layout without resetting, duplicating or substituting a loop. These behaviours are proven by the repository's automated tests.

The Studio is a static, client-only page for watching the public library or choosing your own videos. Videos chosen from your device are read in your browser and never uploaded. Browser playback, the local-library path and the privacy statement are proven by automated tests; listening to real footage and approving the engineering layout presets remain checks for the owner.

![Four loops in strips on the Studio's first visit.](../evidence/visual-proof/frames/launch-first-visit.png)
![Twelve independent loops in full-bleed strips.](../evidence/visual-proof/frames/launch-twelve-strips.png)
![Five loops in an authored portrait layout.](../evidence/visual-proof/frames/launch-authored-portrait.png)

[Open the Studio](https://loop-compositor-studio.pages.dev/#watch){: .button}

## Explore the project

- [Story](https://loop-compositor-studio.pages.dev/story/): a three-minute path from the origin to what to try first.
- [Iterations catalog](https://loop-compositor-studio.pages.dev/iterations.html): engineered versions, from recovered early browser engines to the current composition workspace.
- [Versions list](https://loop-compositor-studio.pages.dev/iterations.html#versions): the dated, source-pinned list behind the catalog.
- [Process](https://loop-compositor-studio.pages.dev/process.html): how claims, proofs and owner-only checks are recorded.
- [Key terms](https://loop-compositor-studio.pages.dev/terms/): the words the version descriptions use, in plain language.
- [History](https://loop-compositor-studio.pages.dev/history/): one browsable map of process events and the playable versions they cite.
- [Eras](https://loop-compositor-studio.pages.dev/iterations/era/simvltanea/): the catalog one era at a time (TripTicks, Portvs, SIMVLTANEA), with each era's opening note, events, versions and milestones.
- [Not recovered](https://loop-compositor-studio.pages.dev/not-recovered/): the versions and media that are withheld, replayed with today's clips, or have no replay.
- [Quick start](authoring/QUICK_START.md): get your own clips playing on Mac or Windows.
- [Privacy statement](#privacy): what happens when you choose your own videos.

## Privacy

The Studio reads videos you choose on your device, in your browser. It never uploads them. Saved composition links and files identify your clips only by a fingerprint of their bytes, never by the file name. The public demo gate also rejects GPS, EXIF and other capture metadata.

The public library and the three captures on this page contain no private media. The captures are regenerated from the Studio with synthetic FFmpeg sources by `python3 -m tools.publishing.launch_captures`.
