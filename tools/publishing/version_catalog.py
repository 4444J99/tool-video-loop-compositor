#!/usr/bin/env python3
"""Generate the complete public version catalog and its GitHub rendering."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import re
from datetime import datetime, timezone

from tools.paths import REPO_ROOT

ARCHIVE = REPO_ROOT / "archive/engineered-iterations"
REGISTRY = REPO_ROOT / "editions/registry.json"
TAG_SNAPSHOT = REPO_ROOT / "config/version-tags.json"
GENERATED = REPO_ROOT / "src/simvltanea/browser/browser_versions_generated.py"
MARKDOWN = REPO_ROOT / "VERSIONS.md"


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=REPO_ROOT, text=True, capture_output=True, check=True)
    return done.stdout


def iteration_slugs() -> set[str]:
    early = {p.name for p in (ARCHIVE / "early").iterdir() if p.is_dir()}
    later = {p.name for p in ARCHIVE.iterdir() if p.is_dir() and p.name != "early"}
    return early | later


def local_tags() -> set[str]:
    return {line for line in _git("tag", "--list").splitlines() if line}


DESCRIPTION_PLACEHOLDER = "DESCRIPTION REQUIRED: replace with one or two reviewed sentences."
WITHHELD_TITLE = "Withheld edition"
WITHHELD_DESCRIPTION = "This edition is withheld from the public catalog. No public replay was built."


def tag_snapshot() -> dict:
    """Build the tracked tag index from a complete local Git checkout."""
    records = []
    reviewed = {}
    if TAG_SNAPSHOT.exists():
        reviewed = {item["name"]: (item.get("title"), item.get("description")) for item in
                    json.loads(TAG_SNAPSHOT.read_text(encoding="utf-8")).get("tags", [])}
    for name in sorted(local_tags()):
        revision = _git("rev-list", "-n", "1", name).strip()
        committed = _git("show", "-s", "--format=%cI", revision).strip()
        committed_at = datetime.fromisoformat(committed).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        records.append({
            "name": name,
            "revision": revision,
            "committed_at": committed_at,
            "message": _git("show", "-s", "--format=%s", revision).strip(),
            "title": reviewed.get(name, (None, None))[0],
            "description": reviewed.get(name, (None, None))[1],
        })
    return {"schema": "simvltanea.git-tags/1",
            "repository": "4444J99/tool-video-loop-compositor", "tags": records}


def require_tag_descriptions(snapshot: dict) -> None:
    """Reject tag metadata that has not received a visitor-facing review."""
    tags = snapshot["tags"]
    problems = []
    descriptions = [(item.get("description") or "").strip() for item in tags]
    jargon = ("ambient Git", "inherited read-only snapshot descriptors", "projections", "atom")
    for item, description in zip(tags, descriptions):
        title = (item.get("title") or "").strip()
        if (not title or title == item["name"] or
                re.fullmatch(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+", title)):
            problems.append(f"{item['name']}: visitor-facing title required")
        if not description or description == DESCRIPTION_PLACEHOLDER:
            problems.append(f"{item['name']}: reviewed description required")
        if len(re.findall(r"[.!?](?:\s|$)", description)) > 2:
            problems.append(f"{item['name']}: description exceeds two sentences")
        if any(term.casefold() in (title + " " + description).casefold() for term in jargon):
            problems.append(f"{item['name']}: visitor text contains internal jargon")
    repeated = {text for text in descriptions if text and descriptions.count(text) > 1}
    if repeated:
        problems.append("tag descriptions must be unique")
    if problems:
        raise SystemExit("; ".join(problems))


def refresh_tag_snapshot() -> None:
    """Write the snapshot, giving new tags a placeholder that the checks reject.

    Name, revision, date and subject are generated from Git; only the reviewed
    title and description are typed by hand. Generation and ``--check`` refuse the
    placeholder, so no catalog file is built until it is replaced.
    """
    snapshot = tag_snapshot()
    for item in snapshot["tags"]:
        if not item.get("description"):
            item["description"] = DESCRIPTION_PLACEHOLDER
    TAG_SNAPSHOT.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")


def source_records() -> tuple[list[dict], list[dict]]:
    snapshot = json.loads(TAG_SNAPSHOT.read_text(encoding="utf-8"))
    require_tag_descriptions(snapshot)
    tags = snapshot["tags"]
    editions = json.loads(REGISTRY.read_text(encoding="utf-8"))["editions"]
    tag_records = []
    for tag in tags:
        tag_records.append(dict(
            slug="tag-" + hashlib.sha256(tag["name"].encode()).hexdigest()[:12],
            title=tag["title"], date=tag["committed_at"][:10],
            committed_at=tag["committed_at"], kind="tag", revision=tag["revision"], source_id=tag["name"],
            description=tag["description"]))
    edition_records = []
    withheld_number = 0
    for edition in editions:
        title = edition.get("work_title") or edition["name"]
        catalog = edition["public_catalog"]
        if not catalog["public"]:
            withheld_number += 1
            title = WITHHELD_TITLE
            public_slug = f"withheld-edition-{withheld_number}"
            description = WITHHELD_DESCRIPTION
        else:
            public_slug = "edition-" + edition["slug"]
            description = catalog["description"]
        record = dict(
            slug=public_slug, title=title, date=catalog["committed_at"][:10],
            committed_at=catalog["committed_at"], kind="edition", revision=catalog["revision"],
            description=description)
        if catalog["public"]:
            from simvltanea.browser.edition_diagrams import derive_configuration
            record["source_id"] = edition["slug"]
            record["configuration"] = derive_configuration(edition)
        edition_records.append(record)
    return tag_records, edition_records


def render_python(tags: list[dict], editions: list[dict]) -> str:
    return ('"""Generated by ``python3 -m tools.publishing.version_catalog``; do not edit.\n\n'
            'The inputs are the Git tag snapshot and production edition registry.\n"""\n\n'
            'TAG_ITERATIONS = ' + repr(tuple(tags)) + '\n\nEDITION_ITERATIONS = ' + repr(tuple(editions)) + '\n')


def complete_catalog() -> list[dict]:
    # Import only after the generated module has been refreshed.
    from simvltanea.browser import ENGINEERED_ITERATIONS
    return list(ENGINEERED_ITERATIONS)


def render_markdown(records: list[dict]) -> str:
    from simvltanea.browser import catalog_groups
    lines = ["# SIMVLTANEA versions", "", "This file is generated by `python3 -m tools.publishing.version_catalog`. "
             "It contains the same grouped catalog published on the Iterations page.", ""]
    labels = {"replay":"engineered iteration", "studio":"engineered iteration", "lab":"engineered iteration",
              "deployment":"preserved website", "tag":"Git tag", "edition":"edition"}
    for heading, items in catalog_groups(records):
        lines += [f"## {heading} ({len(items)})", ""]
        for item in items:
            lines += [f"### {item['date']} — {item['title']}", "", f"**{labels[item['kind']]}**", "",
                      item["description"], ""]
            if item.get("url"):
                change = item.get("changed_from_previous") or "First playable version in this chronology."
                lines += ["**What changed**", "", change, ""]
            if item.get("source_id"):
                lines += [f"Source: `{item['source_id']}`", ""]
            if item.get("availability"):
                availability = item["availability"]
                lines += [f"**{availability['status']}** — last manually verified "
                          f"{availability['last_verified']}. This dated review does not guarantee playback.", ""]
            lines += [f"[Permanent link](https://loop-compositor-studio.pages.dev/iterations.html#v-{item['slug']})", ""]
            if item.get("url"):
                url = item["url"]
                if url.startswith("iterations/"):
                    url = "https://loop-compositor-studio.pages.dev/" + url
                lines += [f"[Open the playable replay]({url})", ""]
            else:
                reason = ("Edition configuration only; no replay was built." if item["kind"] == "edition"
                          else "Repository record only; no replay was built.")
                lines += ["**Not playable here**", "", reason, ""]
    return "\n".join(lines)


def verify_inputs() -> list[str]:
    errors = []
    snapshot = json.loads(TAG_SNAPSHOT.read_text(encoding="utf-8"))
    actual = tag_snapshot()
    if actual != snapshot:
        expected_names = {item["name"] for item in snapshot["tags"]}
        actual_names = {item["name"] for item in actual["tags"]}
        errors.append(f"tag snapshot differs (missing {sorted(actual_names-expected_names)!r}; "
                      f"stale {sorted(expected_names-actual_names)!r})")
    return errors


def generate(check: bool = False) -> None:
    tags, editions = source_records()
    python = render_python(tags, editions)
    if not check:
        GENERATED.write_text(python, encoding="utf-8")
    elif GENERATED.read_text(encoding="utf-8") != python:
        raise SystemExit("generated browser version data is stale")
    from simvltanea.browser import build_iterations
    records = build_iterations(tags, editions)
    markdown = render_markdown(records)
    if check:
        if MARKDOWN.read_text(encoding="utf-8") != markdown:
            raise SystemExit("VERSIONS.md is stale")
        problems = verify_inputs()
        if problems:
            raise SystemExit("; ".join(problems))
    else:
        MARKDOWN.write_text(markdown, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--refresh-tags", action="store_true")
    args = parser.parse_args()
    if args.refresh_tags:
        refresh_tag_snapshot()
    generate(args.check)

if __name__ == "__main__":
    main()
