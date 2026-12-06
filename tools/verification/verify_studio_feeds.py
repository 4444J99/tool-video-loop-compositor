#!/usr/bin/env python3
"""Check a built Studio site's Atom feed, sitemap and link-preview tags (the Studio build has no editions)."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from tools.paths import REPO_ROOT  # noqa: F401  (puts src/ on sys.path)
from tools.verification import verify_public_site as public


def problems(site_dir: Path) -> list[str]:
    errors: list[str] = []
    from tools.publishing import site_feeds
    if not (site_dir / site_feeds.SITEMAP_FILE).is_file():
        return [f"{site_dir / site_feeds.SITEMAP_FILE}: the site has no sitemap"]
    public.validate_feed_files(site_dir, errors)
    public.validate_page_previews(site_dir, errors)
    robots = site_dir / "robots.txt"
    if not robots.is_file() or site_feeds.SITEMAP_FILE not in robots.read_text(encoding="utf-8", errors="replace"):
        errors.append(f"{robots}: robots.txt must name {site_feeds.SITEMAP_FILE}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.site_dir.is_dir():
        print(f"site directory does not exist: {args.site_dir}", file=sys.stderr)
        return 1
    errors = problems(args.site_dir)
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print(f"studio feeds ok: {args.site_dir}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
