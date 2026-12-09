#!/usr/bin/env python3
"""Validate the reviewed external-deployment snapshot without using the network."""
from __future__ import annotations

import argparse
from datetime import date
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from simvltanea.deployment_catalog import DEPLOYED_ITERATIONS
from tools.paths import REPO_ROOT

RECORD = REPO_ROOT / "src/simvltanea/browser/preserved_deployments.json"
SCHEMA = "simvltanea.preserved-deployments/1"
STATUS = "preserved external site"
MAX_AGE_DAYS = 90
# Pinned independently of the data it checks: one Cloudflare Pages deployment hash per host.
ALLOWED_HOST = re.compile(r"[0-9a-f]{8}\.loop-compositor-studio\.pages\.dev")


def _allowed(parsed) -> bool:
    return (parsed.scheme == "https" and bool(parsed.hostname and ALLOWED_HOST.fullmatch(parsed.hostname))
            and not parsed.username and not parsed.password)


def _url_allowed(value: str) -> bool:
    """Return False for both disallowed and syntactically malformed URLs."""
    try:
        return _allowed(urlsplit(value))
    except ValueError:
        return False


def validate(record: dict, *, today: date | None = None) -> list[str]:
    """Return all local validation failures for an availability record."""
    today = today or date.today()
    errors: list[str] = []
    if not isinstance(record, dict) or set(record) != {"schema", "deployments"}:
        return ["record must contain exactly 'schema' and 'deployments'"]
    if record["schema"] != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    rows = record["deployments"]
    if not isinstance(rows, list):
        return errors + ["deployments must be a list"]
    required = {"slug", "url", "status", "last_verified"}
    slugs: list[str] = []
    catalog = {item["slug"]: item for item in DEPLOYED_ITERATIONS}
    for number, row in enumerate(rows, 1):
        where = f"deployment {number}"
        if not isinstance(row, dict) or set(row) != required:
            errors.append(f"{where} must contain exactly {sorted(required)!r}")
            continue
        bad = [k for k in ("slug", "url", "status", "last_verified") if not isinstance(row[k], str)]
        if bad:
            errors.append(f"{where}: fields must be strings: {bad!r}")
            continue
        slug = row["slug"]
        slugs.append(slug)
        if row["status"] != STATUS:
            errors.append(f"{slug}: status must be {STATUS!r}")
        if not _url_allowed(row["url"]):
            errors.append(f"{slug}: URL must use HTTPS on an allowlisted historical deployment host")
        if slug in catalog and not _url_allowed(catalog[slug]["url"]):
            errors.append(f"{slug}: catalog URL is not on an allowlisted historical deployment host")
        if slug in catalog and row["url"] != catalog[slug]["url"]:
            errors.append(f"{slug}: URL does not match the catalog")
        try:
            verified = date.fromisoformat(row["last_verified"])
        except (TypeError, ValueError):
            errors.append(f"{slug}: last_verified must be an ISO date (YYYY-MM-DD)")
        else:
            if row["last_verified"] != verified.isoformat():
                errors.append(f"{slug}: last_verified must be an ISO date (YYYY-MM-DD)")
                continue
            age = (today - verified).days
            if age < 0:
                errors.append(f"{slug}: last_verified is in the future")
            elif age > MAX_AGE_DAYS:
                errors.append(f"{slug}: verification is {age} days old; manually verify it and update last_verified (maximum {MAX_AGE_DAYS} days)")
    duplicates = sorted({slug for slug in slugs if slugs.count(slug) > 1})
    if duplicates:
        errors.append(f"duplicate deployment slugs: {duplicates!r}")
    missing = sorted(set(catalog) - set(slugs))
    extra = sorted(set(slugs) - set(catalog))
    if missing:
        errors.append(f"missing availability records for catalog deployments: {missing!r}")
    if extra:
        errors.append(f"availability records have unknown catalog slugs: {extra!r}")
    return errors


def load(path: Path = RECORD) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, default=RECORD)
    args = parser.parse_args()
    errors = validate(load(args.record))
    if errors:
        raise SystemExit("preserved deployment verification failed:\n- " + "\n- ".join(errors))
    print(f"preserved deployment availability: {len(DEPLOYED_ITERATIONS)} reviewed records are current (offline check)")


if __name__ == "__main__":
    main()
