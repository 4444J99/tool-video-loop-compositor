#!/usr/bin/env python3
"""Write ``versions.json``, a public machine-readable export of the whole versions catalog, into a staged site.

Nothing here keeps a list of its own: every record of ``ENGINEERED_ITERATIONS`` (the data the Iterations page is
built from) becomes one entry, in the catalog's order. The output is schema-versioned, uses absolute URLs on the
public origin only, carries no local paths, and is byte-stable for the same catalog. Standard library only.
"""
from __future__ import annotations

import json
from pathlib import Path

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL
from simvltanea.browser.browser_shell import VERSION_STILL_ALT
from simvltanea.browser.edition_diagrams import diagram_alt, diagram_path

VERSIONS_FILE = 'versions.json'
SCHEMA_VERSION = 1


class VersionsJsonError(ValueError):
    """The export cannot be written faithfully."""


def _absolute(path: str) -> str:
    return path if '://' in path else PUBLIC_SITE_URL + path


def _still(item: dict) -> dict | None:
    """The still image of a record: its reviewed replay still, else its configuration diagram, else none."""
    alt = VERSION_STILL_ALT.get(item['slug'])
    if alt:
        return {'url': f'{PUBLIC_SITE_URL}visual-proof/versions/{item["slug"]}.png', 'alt': alt}
    if item['kind'] == 'edition' and item.get('configuration'):
        return {'url': PUBLIC_SITE_URL + diagram_path(item['slug']), 'alt': diagram_alt(item['configuration'])}
    return None


def version_records(records=ENGINEERED_ITERATIONS) -> list[dict]:
    result = []
    for item in records:
        changed = (item.get('changed_from_previous') or '').strip()
        result.append({
            'slug': item['slug'], 'kind': item['kind'], 'date': item['date'], 'title': item['title'],
            'description': item['description'], 'changed_from_previous': changed or None,
            'permalink': f'{PUBLIC_SITE_URL}iterations.html#v-{item["slug"]}',
            'replay_url': _absolute(item['url']) if item.get('url') else None,
            'still': _still(item)})
    return result


def versions_document(records=ENGINEERED_ITERATIONS) -> bytes:
    entries = version_records(records)
    slugs = [entry['slug'] for entry in entries]
    if not entries or len(set(slugs)) != len(slugs):
        raise VersionsJsonError('the catalog is empty or repeats a slug')
    document = {'schema_version': SCHEMA_VERSION, 'site': PUBLIC_SITE_URL, 'count': len(entries), 'versions': entries}
    return (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=False) + '\n').encode('utf-8')


def write_versions_file(site: Path) -> None:
    """Write ``versions.json`` into the staged ``site``, refusing to replace one."""
    target = Path(site) / VERSIONS_FILE
    if target.exists() or target.is_symlink():
        raise VersionsJsonError(f'site already holds {VERSIONS_FILE}')
    target.write_bytes(versions_document())


__all__ = ['SCHEMA_VERSION', 'VERSIONS_FILE', 'VersionsJsonError', 'version_records', 'versions_document',
           'write_versions_file']
