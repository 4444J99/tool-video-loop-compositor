"""Key terms: which terms a piece of version text uses, and which version first shows each.

``terms.json`` is generated from ``docs/TERMS.md`` by ``python3 -m tools.publishing.terms_page --write``
(a test fails when it is out of date). The earliest version of a term is computed from the catalog records,
never listed by hand: the oldest playable record whose title, description or change note uses one of the
term's words, or, when no playable record does, the oldest record of any kind that does.
"""
from __future__ import annotations

from html import escape
import json
from pathlib import Path
import re

TERMS = tuple(json.loads((Path(__file__).resolve().parent / 'terms.json').read_text(encoding='utf-8'))['terms'])


def _pattern(term: dict) -> re.Pattern:
    return re.compile(r'\b(?:' + '|'.join(re.escape(word) for word in term['words']) + r')\b', re.IGNORECASE)


def record_text(record: dict) -> str:
    return ' '.join((record['title'], record['description'], record.get('changed_from_previous') or ''))


def earliest_record(term: dict, records) -> dict | None:
    """The oldest record that shows the term, preferring one that can be played."""
    pattern = _pattern(term)
    shown = [(record['date'], index, record) for index, record in enumerate(records)
             if pattern.search(record_text(record))]
    for playable in (True, False):
        found = [entry for entry in shown if bool(entry[2].get('url')) == playable]
        if found:
            return min(found, key=lambda entry: entry[:2])[2]
    return None


def terms_used(text: str) -> list[dict]:
    """Every term that has a word in the text, in the order of its first use."""
    firsts = [(match.start(), term) for term in TERMS if (match := _pattern(term).search(text))]
    return [term for _, term in sorted(firsts, key=lambda item: item[0])]


def link_terms(text: str, prefix: str) -> str:
    """Escape the text, wrapping the first use of each term in a link to its entry under ``prefix``."""
    spans: list[tuple[int, int, dict]] = []
    for term in TERMS:
        match = _pattern(term).search(text)
        if match and not any(match.start() < end and start < match.end() for start, end, _ in spans):
            spans.append((match.start(), match.end(), term))
    out, cursor = [], 0
    for start, end, term in sorted(spans, key=lambda span: span[0]):
        out.append(escape(text[cursor:start]))
        out.append(f'<a class="term" href="{escape(prefix + "#" + term["slug"], quote=True)}">'
                   f'{escape(text[start:end])}</a>')
        cursor = end
    out.append(escape(text[cursor:]))
    return ''.join(out)
