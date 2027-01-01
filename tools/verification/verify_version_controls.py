"""Verify the source-backed control guides for playable historical versions."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "src/simvltanea/browser/version_controls.json"
ARCHIVE = ROOT / "archive/engineered-iterations"
EARLY = {p.name for p in (ARCHIVE / "early").iterdir() if p.is_dir()}
ARCHIVED = ({p.name for p in ARCHIVE.iterdir() if p.is_dir() and p.name != "early"}
            | EARLY)
DEPLOYED = {
    "continuous-studio", "presence-filters", "adjustable-filters", "effects-lab",
    "arrangement-editor", "panel-workspace", "integrated-filters", "parallel-workspace",
}
REASON = "deployed build; source not preserved in this repository"


def load_and_verify(path: Path = CONFIG) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    versions = data.get("versions")
    if not isinstance(versions, list):
        raise ValueError("versions must be a list")
    by_slug = {}
    for entry in versions:
        slug = entry.get("slug") if isinstance(entry, dict) else None
        if not isinstance(slug, str) or not slug or slug in by_slug:
            raise ValueError(f"invalid or duplicate replay slug: {slug!r}")
        by_slug[slug] = entry
    expected = ARCHIVED | DEPLOYED
    if set(by_slug) != expected:
        raise ValueError(
            f"version entries differ: missing={sorted(expected - set(by_slug))}, "
            f"extra={sorted(set(by_slug) - expected)}"
        )
    for slug in ARCHIVED:
        controls = by_slug[slug].get("controls")
        if not isinstance(controls, list) or not controls:
            raise ValueError(f"{slug}: controls must be a nonempty list")
        early = slug in EARLY
        root = ARCHIVE / "early" / slug if early else ARCHIVE / slug
        source_root = root if early else root / "source"
        for control in controls:
            if not isinstance(control, dict) or not str(control.get("text", "")).strip():
                raise ValueError(f"{slug}: every control needs text")
            citation = control.get("source")
            if not isinstance(citation, str) or Path(citation).is_absolute() or ".." in Path(citation).parts:
                raise ValueError(f"{slug}: invalid source citation {citation!r}")
            target = source_root / citation
            resolved = target.resolve()
            containment = (root if early else root / "source").resolve()
            if not resolved.is_file() or not resolved.is_relative_to(containment):
                raise ValueError(f"{slug}: cited source does not exist: {citation}")
    for slug in DEPLOYED:
        if by_slug[slug].get("controls") is not None or by_slug[slug].get("reason") != REASON:
            raise ValueError(f"{slug}: deployed source absence must use the standard reason")
    return by_slug


def main() -> None:
    entries = load_and_verify()
    print(f"version controls verified: {len(entries)} entries")


if __name__ == "__main__":
    main()
