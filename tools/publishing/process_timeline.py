#!/usr/bin/env python3
"""Validate and generate the public process chronology from its single source."""
from __future__ import annotations

import argparse
from datetime import date
from html import escape
import json
from pathlib import Path
import re

from tools.paths import REPO_ROOT

SOURCE = REPO_ROOT / "config/process-timeline.json"
MARKDOWN = REPO_ROOT / "docs/PROCESS.md"
GENERATED = REPO_ROOT / "src/simvltanea/browser/browser_process_generated.py"
REPOSITORY = "https://github.com/4444J99/tool-video-loop-compositor"
PR_LINK = re.compile(rf"{re.escape(REPOSITORY)}/pull/[1-9][0-9]*\Z")
# External pull requests that are themselves the cited record (the incubator milestone).
PROCESS_RECORD_URLS = frozenset({"https://github.com/organvm/portvs/pull/9"})
SLUG = re.compile(r"p-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
ERA_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


def load_timeline(path: Path = SOURCE) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "simvltanea.process-timeline/1" or not isinstance(data.get("entries"), list):
        raise ValueError("process timeline has an unsupported schema")
    return data["entries"]


def _validate_versions(entries: list[dict], catalog: list[dict]) -> None:
    by_slug = {item["slug"]: item for item in catalog if item.get("url")}
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if "versions" not in entry:
            continue
        slugs = entry["versions"]
        if not isinstance(slugs, list) or not slugs or not all(isinstance(slug, str) for slug in slugs):
            raise ValueError(f"entry {index} versions must be a non-empty list of slugs")
        end = _window_end(entries, index)
        for slug in slugs:
            if slug not in by_slug:
                raise ValueError(f"entry {index} cites an unknown version: {slug}")
            if slug in seen:
                raise ValueError(f"entry {index} cites a version already cited elsewhere: {slug}")
            seen.add(slug)
            if not entry["date"] <= by_slug[slug]["date"] < end:
                raise ValueError(f"entry {index} cites a version outside its date window: {slug}")


def validate(entries: list[dict], catalog: list[dict] | None = None) -> None:
    previous: date | None = None
    slugs: set[str] = set()
    for index, entry in enumerate(entries):
        slug = entry.get("slug")
        if not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise ValueError(f"entry {index} has an invalid explicit slug")
        if slug in slugs:
            raise ValueError(f"entry {index} has a duplicate slug: {slug}")
        slugs.add(slug)
        try:
            if not isinstance(entry["date"], str) or not DATE.fullmatch(entry["date"]):
                raise ValueError
            stamp = date.fromisoformat(entry["date"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"entry {index} has an invalid date") from error
        if previous is not None and stamp < previous:
            raise ValueError(f"entry {index} is not in ascending date order")
        previous = stamp
        if not entry.get("title") or not entry.get("body"):
            raise ValueError(f"entry {index} needs a title and body")
        evidence = entry.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError(f"entry {index} has no evidence link")
        for link in evidence:
            label, url = link.get("label"), link.get("url")
            if not label or not url:
                raise ValueError(f"entry {index} has an incomplete evidence link")
            if "/pull/" in url and url not in PROCESS_RECORD_URLS and not PR_LINK.fullmatch(url):
                raise ValueError(f"entry {index} has a malformed pull-request link: {url}")
            if "://" not in url and not (REPO_ROOT / url).is_file():
                raise ValueError(f"entry {index} evidence file does not exist: {url}")
    _validate_eras(entries)
    _validate_versions(entries, _catalog() if catalog is None else catalog)


def _validate_eras(entries: list[dict]) -> None:
    """An entry that opens an era carries ``era``; the first entry must open one, and era slugs are unique."""
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if "era" not in entry:
            if index == 0:
                raise ValueError("the first entry must open an era")
            continue
        era = entry["era"]
        if (not isinstance(era, dict) or set(era) != {"slug", "name"} or not isinstance(era["name"], str)
                or not era["name"] or not isinstance(era["slug"], str) or not ERA_SLUG.fullmatch(era["slug"])):
            raise ValueError(f"entry {index} has an invalid era")
        if era["slug"] in seen:
            raise ValueError(f"entry {index} repeats the era {era['slug']}")
        seen.add(era["slug"])


def _catalog() -> list[dict]:
    """Read playable records from the generated public catalog."""
    document = (REPO_ROOT / "VERSIONS.md").read_text(encoding="utf-8").split("\n## Editions", 1)[0]
    records = []
    pattern = re.compile(r"^### (\d{4}-\d{2}-\d{2}) — (.+)$", re.MULTILINE)
    matches = list(pattern.finditer(document))
    for index, match in enumerate(matches):
        section = document[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(document)]
        permanent = re.search(r"iterations\.html#v-([a-z0-9-]+)", section)
        playable = re.search(r"\[Open the playable replay]\(([^)]+)\)", section)
        if permanent and playable:
            records.append({"date": match.group(1), "title": match.group(2),
                            "slug": permanent.group(1), "url": playable.group(1)})
    return records


def _window_end(entries: list[dict], index: int) -> str:
    start = entries[index]["date"]
    return next((later["date"] for later in entries[index + 1:] if later["date"] > start), "9999-12-31")


def catalog_links(entries: list[dict], catalog: list[dict] | None = None) -> list[list[dict]]:
    """Compute playable catalog links for each entry, giving each version to one entry.

    An entry may name its own versions in ``versions`` (catalog slugs); it then carries exactly
    those. Any other version falls back to the date window: from an entry's date up to the next
    strictly later date. Of the entries that share a date, only the first without ``versions``
    carries the window's unnamed versions, so no version is cited under an entry it is not about.
    """
    catalog = _catalog() if catalog is None else catalog
    by_slug = {item["slug"]: item for item in catalog if item.get("url")}
    named = {slug for entry in entries for slug in entry.get("versions", ())}
    result: list[list[dict]] = []
    for index, entry in enumerate(entries):
        if "versions" in entry:
            result.append([by_slug[slug] for slug in entry["versions"] if slug in by_slug])
            continue
        start = entry["date"]
        if any(earlier["date"] == start and "versions" not in earlier for earlier in entries[:index]):
            result.append([])
            continue
        end = _window_end(entries, index)
        result.append([item for item in catalog
                       if item.get("url") and start <= item["date"] < end and item["slug"] not in named])
    return result


def _md_url(url: str) -> str:
    if "://" in url:
        return url
    return ("../" + url) if not url.startswith("docs/") else url.removeprefix("docs/")


def render_markdown(entries: list[dict]) -> str:
    lines = ["# Process and proof", "",
        "SIMVLTANEA separates behaviour that automated tests prove from review that only the owner can perform. The launch checklist records each request, its test evidence and any remaining owner-only check. It does not turn an open artistic decision into an engineering claim.", "",
        "The public versions catalog records source-pinned engineered versions and identifies where a replay uses the current public clip library because historical media is unavailable. Dates are source-commit dates in UTC; a successful deployment alone does not certify playback.", "", "## Read the records", "",
        "- [Launch readiness](https://github.com/4444J99/tool-video-loop-compositor/blob/main/docs/LAUNCH.md): claims, proof tests and owner-only checks.",
        "- [Story](https://loop-compositor-studio.pages.dev/story/): a three-minute path through the stages and what to try first.",
        "- [Process Pictures](https://loop-compositor-studio.pages.dev/process/pictures/): dated proof frames, replay stills, and launch captures.",
        "- [Iterations catalog](https://loop-compositor-studio.pages.dev/iterations.html): the public version history.",
        "- [About SIMVLTANEA](https://loop-compositor-studio.pages.dev/about/): a plain-language introduction.",
        "- [Studio](https://loop-compositor-studio.pages.dev/#watch): the current public Studio.", "",
        "SIMVLTANEA was made through recovery, separation, testing, and publication. This is a curated chronology: each entry selects the records that explain a change and links back to evidence. Archived conversations are summarized by identifier rather than reproduced. The archive contains no substitute for review of the linked artifact.", ""]
    versions = catalog_links(entries)
    for entry, playable in zip(entries, versions):
        lines += [f'<a id="{entry["slug"]}"></a>', "", f"## {entry['date']} — {entry['title']}", "", entry["body"], ""]
        links = [f"[{link['label']}]({_md_url(link['url'])})" for link in entry["evidence"]]
        links += [f"[{item['title']}](https://loop-compositor-studio.pages.dev/iterations.html#v-{item['slug']})"
                  for item in playable]
        lines += ["Evidence: " + " · ".join(links), ""]
    return "\n".join(lines)


def render_html(entries: list[dict]) -> str:
    rows = []
    for entry, playable in zip(entries, catalog_links(entries)):
        links = [(link["label"], link["url"] if "://" in link["url"] else f"{REPOSITORY}/blob/main/{link['url']}")
                 for link in entry["evidence"]]
        links += [(item["title"], f"https://loop-compositor-studio.pages.dev/iterations.html#v-{item['slug']}")
                  for item in playable]
        linked = " · ".join(f'<a href="{escape(url, quote=True)}">{escape(label)}</a>' for label, url in links)
        rows.append(f'<li id="{escape(entry["slug"], quote=True)}"><time datetime="{entry["date"]}">{entry["date"]}</time><h2>{escape(entry["title"])}</h2>'
                    f'<p>{escape(entry["body"].replace("`", ""))}</p><p class="links">{linked}</p></li>')
    return "".join(rows)


def generate(check: bool = False) -> None:
    entries = load_timeline()
    validate(entries)
    rendered = render_markdown(entries)
    browser_entries = []
    for entry, playable in zip(entries, catalog_links(entries)):
        item = {**entry, "evidence": list(entry["evidence"])}
        item["evidence"] += [{"label": version["title"], "url":
                              f"https://loop-compositor-studio.pages.dev/iterations.html#v-{version['slug']}"}
                             for version in playable]
        browser_entries.append(item)
    generated = ('"""Generated by ``python3 -m tools.publishing.process_timeline``; do not edit."""\n\n'
                 f"PROCESS_TIMELINE = {browser_entries!r}\n")
    if check:
        if not MARKDOWN.exists() or MARKDOWN.read_text(encoding="utf-8") != rendered:
            raise SystemExit("generated process timeline is stale; run python3 -m tools.publishing.process_timeline")
        if not GENERATED.exists() or GENERATED.read_text(encoding="utf-8") != generated:
            raise SystemExit("generated browser process data is stale; run python3 -m tools.publishing.process_timeline")
    else:
        MARKDOWN.write_text(rendered, encoding="utf-8")
        GENERATED.write_text(generated, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    generate(parser.parse_args().check)


if __name__ == "__main__":
    main()
