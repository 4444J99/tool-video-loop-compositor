"""Named, source-pinned versions of the artwork and its software."""

import json
from pathlib import Path

from .browser_versions_generated import EDITION_ITERATIONS, TAG_ITERATIONS

PUBLIC_ITERATIONS_URL = "https://loop-compositor-studio.pages.dev/iterations.html"
CAPTION_CHARACTER_LIMIT = 280


def caption_description(record):
    """Choose catalog prose for a caption, shortening only at a sentence boundary."""
    description = record["description"]
    heading = f'{record["title"]} ({record["date"]})'
    if len(f"{heading}\n\n{description}\n\n") <= CAPTION_CHARACTER_LIMIT:
        return description
    # Catalog descriptions use reviewed, period-terminated prose.  The pinned
    # shortening rule is the first sentence, including its final period.
    first_end = description.find(". ")
    first = description if first_end < 0 else description[:first_end + 1]
    if len(f"{heading}\n\n{first}\n\n") > CAPTION_CHARACTER_LIMIT:
        raise ValueError(f'first sentence exceeds caption limit: {record["slug"]}')
    return first


def version_caption(record):
    """Return the exact plain-text social caption for a playable catalog record."""
    if not record.get("url"):
        raise ValueError("captions are only available for playable versions")
    link = f'{PUBLIC_ITERATIONS_URL}#v-{record["slug"]}'
    return f'{record["title"]} ({record["date"]})\n\n{caption_description(record)}\n\n{link}'

ARCHIVED_ITERATIONS = (
    dict(slug="studio-authored", title="Authored-loop Studio", date="2026-11-06",
         committed_at="2026-11-06T00:20:23Z", kind="studio",
         revision="c7c226348727ee60629f7fc34bf2b1073f1f6e98",
         description="The first browser Studio: choose independent loops, then play the authored portrait and landscape arrangements. It moved the authored arrangements into a Studio where the visitor picks the loops before playback."),
    dict(slug="studio-strips", title="Full-bleed strips Studio", date="2026-11-06",
         committed_at="2026-11-06T02:09:42Z", kind="studio",
         revision="cf0209a4b51d30540bc3d960e830a660a63a8b77",
         description="The original 1–12-panel strips interface, with its crop curve and authored-layout alternative. It expanded the panel range to twelve while retaining authored arrangements as an alternative."),
    dict(slug="studio-instant", title="Instant-play Studio", date="2026-11-06",
         committed_at="2026-11-06T17:44:51Z", kind="studio",
         revision="f1ac9107ff4c02bc60e849663ed81a534be8ef4b",
         description="The first minimal, immediate-play interface. This replay loads public video clips into its original import controls."),
    dict(slug="studio-library", title="Public-library Studio", date="2026-11-06",
         committed_at="2026-11-06T19:17:42Z", kind="studio",
         revision="9c5ce0ad0c275a23bd8c2014e47cfc8d4bcc7987",
         description="The first Studio that could draw its compositions from a published clip library. It changed the Studio from local imports to selecting clips from a published manifest."),
    dict(slug="modular-lab", title="Modular Lab — original", date="2026-11-07",
         committed_at="2026-11-07T02:53:10Z", kind="lab",
         revision="a77e1defdcc246647ab715854b03498f60d83f8d",
         description="The separate instrument with a rack of controls for ordering, relationships, timing, framing, sound and reveal. It introduced those controls outside the simpler Studio interface."),
    dict(slug="modular-continuous", title="Modular Lab — continuous playback", date="2026-11-07",
         committed_at="2026-11-07T22:44:20Z", kind="lab",
         revision="60fe7198ed032f3465a84034c987e35c5db37206",
         description="The Lab's continuous-playback foundation, including energy, prominence and loop-boundary timing. It added those playback controls to the original modular instrument."),
    dict(slug="modular-preload", title="Modular Lab — prepared successors", date="2026-11-07",
         committed_at="2026-11-07T23:08:22Z", kind="lab",
         revision="e564080feeb37b478b23f29e42022dca48889c73",
         description="The next Lab version prepares a new video before the current one finishes. This reduces the wait between videos."),
    dict(slug="modular-integrated", title="Modular Lab — reconciled", date="2026-11-08",
         committed_at="2026-11-08T20:58:20Z", kind="lab",
         revision="d6b61b72fc197455837c0fd824a9bfd0dcfafb55",
         description="The preserved modular instrument after the two engineering histories were integrated. It combined the continuous-playback and prepared-successor changes in one implementation."),
)

EARLY_ITERATIONS = (
    dict(slug="authored-loops", title="Authored independent loops", date="2026-09-10",
         committed_at="2026-09-10T15:59:51Z", kind="replay",
         revision="65510a93c3b9842b6a6b428964681d5a0aacead4",
         description="The first recovered browser engine for multiple independent loops, with a separate clock for each video and layouts for both screen orientations. Videos keep their places when the screen turns instead of restarting."),
    dict(slug="seamed-slices", title="Seamed slice field", date="2026-09-10",
         committed_at="2026-09-10T23:58:12Z", kind="replay",
         revision="7577a9ce36052d7f0d966206a02d06eff216f68f",
         description="The early slice experiment: cropped windows and the original seam-processing controls. It added deterministic partial-frame crops and feathered joins to the independent-loop field."),
    dict(slug="spatial-audio", title="Spatial audio v1.1", date="2026-09-13",
         committed_at="2026-09-13T15:22:22Z", kind="replay",
         revision="c638a25d5c863f28b13188a50799ecbc3d723dc7",
         description="The first version where visitors can turn on sound for selected public videos. It added a synchronized soundtrack and the option to place each loop’s sound across the speakers."),
    dict(slug="viewport-composition", title="Viewport composition", date="2026-10-25",
         committed_at="2026-10-25T03:26:01Z", kind="replay",
         revision="192ccf23728b1ac8b3848539a27520228f63c9f1",
         description="The October browser player can recover when a video stops unexpectedly. It continues to show several videos together in their assigned panels."),
)

DEPLOYED_ITERATIONS = (
    dict(slug="continuous-studio", title="Continuous ecosystem Studio", date="2026-11-07",
         committed_at="2026-11-07T21:22:21Z", kind="deployment",
         revision="63612a9a7394d8b4e1ec1d375baaa17eaf265eb9",
         url="https://c1054351.loop-compositor-studio.pages.dev/",
         description="Persistent video decks, overlapping arrivals, finite clip lives and competing sound. It changed playback from discrete replacement to a continuous population of clips."),
    dict(slug="presence-filters", title="Clip presence filters", date="2026-11-07",
         committed_at="2026-11-07T22:47:57Z", kind="deployment",
         revision="8e3369fe77de4f50fae671a6f77f97f0b1aa7afd",
         url="https://33af4610.loop-compositor-studio.pages.dev/",
         description="The first per-clip audiovisual presence and filter implementation. It added independent presence and filter state to each clip."),
    dict(slug="adjustable-filters", title="Adjustable clip filters", date="2026-11-07",
         committed_at="2026-11-07T22:58:34Z", kind="deployment",
         revision="d0ed94586192b398be5bdc458e89620b57e19016",
         url="https://0fe8f773.loop-compositor-studio.pages.dev/",
         description="The version that exposed synchronized image and audio filter adjustments. It made the previously fixed filter processing adjustable in the interface."),
    dict(slug="effects-lab", title="Effects Lab", date="2026-11-07",
         committed_at="2026-11-07T23:31:45Z", kind="deployment",
         revision="d81eec6dbebb95975f0120427f085989d5803c20",
         url="https://3d678bfa.loop-compositor-studio.pages.dev/lab.html",
         description="The original effects experiment with independent picture and sound timing. It added separate timing paths for visual and audio effects."),
    dict(slug="arrangement-editor", title="Arrangement editor", date="2026-11-08",
         committed_at="2026-11-08T00:05:14Z", kind="deployment",
         revision="191d400fc1ce6347421c6bceeb186bf06c9834f5",
         url="https://16d63a9f.loop-compositor-studio.pages.dev/lab.html",
         description="The first direct timeline editor, replacing the slider-only Effects Lab. It changed effect arrangement from indirect sliders to timeline manipulation."),
    dict(slug="panel-workspace", title="Spatial panel workspace", date="2026-11-08",
         committed_at="2026-11-08T04:10:34Z", kind="deployment",
         revision="4998d7389418f555e2d75de0a9e1d3b930fc8335",
         url="https://fafae868.loop-compositor-studio.pages.dev/lab.html",
         description="The editor with visible panels, per-panel clip queues and spatial assignment. It added spatial assignment and separate source queues to the timeline editor."),
    dict(slug="integrated-filters", title="Integrated clip-filter editor", date="2026-11-08",
         committed_at="2026-11-08T01:54:00Z", kind="deployment",
         revision="1a2742519fc7829431deb58d459e61345d423d5e",
         url="https://6061fab7.loop-compositor-studio.pages.dev/lab.html",
         description="The editing workspace combined with adjustable clip filters and source restoration. It integrated the earlier filter controls and preserved source restoration into editing."),
    dict(slug="parallel-workspace", title="Parallel composition workspace", date="2026-11-08",
         committed_at="2026-11-08T18:00:34Z", kind="deployment",
         revision="e563073312b7a085d88af5f15acb0d332c5391ed",
         url="https://bf6d702a.loop-compositor-studio.pages.dev/workspace.html",
         description="Compose becomes its own environment alongside the generative Studio. It separated manual composition from the generative playback interface."),
)


AVAILABILITY_RECORD = Path(__file__).resolve().parent / "preserved_deployments.json"


def _deployment_availability(path=AVAILABILITY_RECORD):
    """Load the packaged availability record, keyed by deployment slug."""
    return {item["slug"]: item for item in json.loads(path.read_text(encoding="utf-8"))["deployments"]}


def _availability_for(slug, records):
    try:
        return records[slug]
    except KeyError:
        raise ValueError(f"preserved_deployments.json has no availability record for deployment {slug!r}; "
                         "add one (see tools/verification/verify_preserved_deployments.py)") from None


def build_iterations(tags=TAG_ITERATIONS, editions=EDITION_ITERATIONS):
    """Build the one canonical catalog used by both the Studio and Markdown."""
    availability = _deployment_availability()
    records = list(sorted(
        [dict(item, url="iterations/"+item["slug"]+"/", source_id=item["slug"])
         for item in (*EARLY_ITERATIONS, *ARCHIVED_ITERATIONS)]
        + [dict(item, source_id=item["slug"], availability=_availability_for(item["slug"], availability))
           for item in DEPLOYED_ITERATIONS]
        + list(tags) + list(editions),
        key=lambda item: (item["committed_at"], item["kind"], item["title"])))
    return [dict(item, caption=version_caption(item)) if item.get("url") else item
            for item in records]


ENGINEERED_ITERATIONS = tuple(build_iterations())


def catalog_groups(records=ENGINEERED_ITERATIONS):
    """Return the public catalog sections, with membership derived from record data."""
    records = tuple(records)
    groups = (
        ("Playable versions", tuple(item for item in records if item.get("url"))),
        ("Editions", tuple(item for item in records if item["kind"] == "edition")),
        ("Repository milestones", tuple(item for item in records if item["kind"] == "tag")),
    )
    if any(not items for _, items in groups):
        raise ValueError("every catalog section must contain at least one entry")
    grouped = [item for _, items in groups for item in items]
    if len(grouped) != len(records) or len({id(item) for item in grouped}) != len(records):
        raise ValueError("every catalog entry must belong to exactly one section")
    return groups


def catalog_counts(records=ENGINEERED_ITERATIONS):
    """Return counts in the same order as :func:`catalog_groups`."""
    return tuple(len(items) for _, items in catalog_groups(records))
