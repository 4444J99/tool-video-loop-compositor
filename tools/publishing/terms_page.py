"""Render the public Key terms page, and the packaged term list the catalog links from, out of docs/TERMS.md.

Run ``python3 -m tools.publishing.terms_page --write`` after editing ``docs/TERMS.md``. The earliest version
shown for a term is computed from ``ENGINEERED_ITERATIONS`` by ``simvltanea.browser.terms``, not listed here.
"""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import re

from simvltanea.browser import ENGINEERED_ITERATIONS, TERMS, earliest_record
from tools.paths import REPO_ROOT
from tools.publishing.about_page import PUBLIC_ORIGIN, page_shell

TERMS_SOURCE = REPO_ROOT / "docs" / "TERMS.md"
TERMS_JSON = REPO_ROOT / "src" / "simvltanea" / "browser" / "terms.json"
TERMS_PATH = "terms/index.html"
TERMS_URL = PUBLIC_ORIGIN + "/terms/"


def parse_terms(source: str) -> tuple[str, str, list[dict]]:
    """Return the page title, its introduction, and the terms; reject any shape it does not understand."""
    blocks = re.split(r"^## ", source, flags=re.MULTILINE)
    head = [line.strip() for line in blocks[0].strip().splitlines() if line.strip()]
    if not head or not head[0].startswith("# ") or len(head) < 2:
        raise ValueError("TERMS.md must begin with a level-one heading and an introduction")
    terms = []
    for block in blocks[1:]:
        lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
        if len(lines) != 3 or not lines[1].startswith("Words: "):
            raise ValueError(f"each term is a heading, a Words line and one definition paragraph: {lines[0]!r}")
        words = [word.strip() for word in lines[1][len("Words: "):].split(",")]
        if not words or any(not word for word in words):
            raise ValueError(f"each term must list at least one non-empty word: {lines[0]!r}")
        slug = re.sub(r"[^a-z0-9]+", "-", lines[0].lower()).strip("-")
        terms.append({"slug": slug, "term": lines[0], "words": words, "definition": lines[2]})
    return head[0][2:].strip(), " ".join(head[1:]), terms


def terms_json() -> str:
    _, _, terms = parse_terms(TERMS_SOURCE.read_text(encoding="utf-8"))
    return json.dumps({"terms": terms}, indent=2, ensure_ascii=False) + "\n"


def version_href(record: dict) -> str:
    """A playable version's own page, else the record's card in the catalog."""
    if record.get("url"):
        return f"/versions/{record['slug']}/"
    return f"/iterations.html#v-{record['slug']}"


def render_terms() -> bytes:
    title, intro, terms = parse_terms(TERMS_SOURCE.read_text(encoding="utf-8"))
    out = [f"<p>{escape(intro)}</p>"]
    for term in terms:
        record = earliest_record(term, ENGINEERED_ITERATIONS)
        if record is None:
            raise ValueError(f"no version shows the term {term['term']!r}")
        slug = escape(term["slug"], quote=True)
        out.append(
            f'<h2 id="{slug}">{escape(term["term"])}<a class="share" href="#{slug}" '
            f'aria-label="Share the term {escape(term["term"], quote=True)}">#</a></h2>\n'
            f'<p>{escape(term["definition"])}</p>\n'
            f'<p>First shown in <a href="{escape(version_href(record), quote=True)}">{escape(record["title"])}</a>.</p>')
    return page_shell(title, "\n".join(out), "terms")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate src/simvltanea/browser/terms.json")
    args = parser.parse_args()
    expected = terms_json()
    if args.write:
        TERMS_JSON.write_text(expected, encoding="utf-8")
        print(f"wrote {TERMS_JSON.relative_to(REPO_ROOT)}")
        return 0
    if TERMS_JSON.read_text(encoding="utf-8") != expected:
        print("terms.json is out of date; run python3 -m tools.publishing.terms_page --write")
        return 1
    print(f"{len(TERMS)} terms are current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
