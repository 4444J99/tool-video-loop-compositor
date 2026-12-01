"""Composition files in Python: a second reader of ``simvltanea.composition/N``, held to the Studio's.

docs/COMPOSITION_FORMAT.md defines the format. The Studio's reader is ``browser.studio.js``
(``compositionVersion``, ``normalizeComposition``, ``compositionFile``, ``parseCompositionFile``); this
module reads the same files, applies the same checks and defaults in the same order, returns the same
current record and refuses the same files with the same one-line reasons. The parity test
(``simvltanea/browser/test_browser_composition_parity.py``) feeds one table of files to both readers and
requires identical records, canonical bytes and refusals.

The Studio runs in JavaScript, so this reader reads JSON the way ``JSON.parse`` does (no ``NaN`` or
``Infinity``, one kind of number, so ``1.0`` is the whole number 1), measures the 64 KiB limit in
UTF-16 code units as ``String.length`` does, and writes JSON the way ``JSON.stringify`` does, so the
canonical bytes of a record are the same from either reader.

Public functions:

* :func:`composition_version` - the version a record declares, or a refusal.
* :func:`normalize_composition` - a parsed record checked by its version's reader, as a current record.
* :func:`parse_composition_file` - file text to a current record.
* :func:`read_composition_bytes` - file bytes to a current record, as the Studio's Open file reads them.
* :func:`composition_file` - the canonical file text of a record.
* :func:`stringify` - ``JSON.stringify`` for the values a record holds.
"""
from __future__ import annotations

import json
import math
import re
import sys
import unicodedata
from json.scanner import py_make_scanner
from types import MappingProxyType
from typing import Any, Mapping

COMPOSITION_VERSION = 1
COMPOSITION_FORMAT_PREFIX = 'simvltanea.composition/'
COMPOSITION_FORMAT = f'{COMPOSITION_FORMAT_PREFIX}{COMPOSITION_VERSION}'
COMPOSITION_FILE_MAX_UNITS = 64 * 1024
COMPOSITION_NAME_MAX = 80
MAX_PANELS = 12
SEED_MAX = 0xFFFFFFFF
REFUSAL_PREFIX = 'This composition cannot be opened: '

# Every field of a version 1 file, in canonical order (the order of the field table).
COMPOSITION_KEYS = ('format', 'name', 'seed', 'roll', 'mix', 'builtin', 'seconds', 'loop', 'evolve',
                    'filters', 'filter_settings', 'volume', 'muted_panels', 'interaction')
# The filter settings, in canonical order (the order of the settings table).
FILTER_SETTING_KEYS = ('attackSeconds', 'curve', 'tail', 'gainDepth', 'lowpassDepth', 'brightnessDepth',
                       'saturationDepth', 'blurPx')
# What an omitted field means in a version 1 file, fixed when that version shipped (#186, #219).
COMPOSITION_V1_DEFAULTS: Mapping[str, Any] = MappingProxyType({
    'name': '', 'roll': 2, 'mix': None, 'builtin': False, 'seconds': 120, 'loop': 'boomerang', 'evolve': True,
    'filters': True, 'volume': 70, 'muted_panels': (), 'interaction': 0,
    'filter_settings': MappingProxyType({'attackSeconds': 1.2, 'curve': 'linear', 'tail': 0.12, 'gainDepth': 1,
                                         'lowpassDepth': 1, 'brightnessDepth': 1, 'saturationDepth': 1,
                                         'blurPx': 2}),
})
# The version 1 limits, fixed likewise.
COMPOSITION_V1_LIMITS: Mapping[str, Any] = MappingProxyType({
    'seconds': 600, 'interaction': 100, 'volume': 100,
    'filter_settings': MappingProxyType({'attackSeconds': (0.1, 5), 'tail': (0.05, 0.5), 'gainDepth': (0, 1),
                                         'lowpassDepth': (0, 1), 'brightnessDepth': (0, 1),
                                         'saturationDepth': (0, 1), 'blurPx': (0, 2)}),
})

_FORMAT = re.compile(r'simvltanea\.composition/([1-9][0-9]{0,5})')
_MIX = re.compile(r'([sa])([0-9]{1,4}(?:\.[0-9]{1,4}){0,11})')
# JavaScript's \s and String.prototype.trim: WhiteSpace and LineTerminator (Unicode Zs, not Python's isspace).
_JS_SPACE = '\t\n\v\f\r    -     　﻿'
_CONTROL = re.compile('[\u0000-\u001f\u007f-\u009f  ]')
_SPACE_RUN = re.compile(f'[{_JS_SPACE}]+')
_TRIM = re.compile(f'\\A[{_JS_SPACE}]+|[{_JS_SPACE}]+\\Z')
_ARRAY_INDEX = re.compile(r'0|[1-9][0-9]*')
_MAX_SAFE = 2 ** 53


class CompositionFileError(ValueError):
    """A composition the Studio would refuse; ``str(error)`` is the Studio's one-line message."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f'{REFUSAL_PREFIX}{reason}.')


def _fail(reason: str):
    raise CompositionFileError(reason)


# ---- JavaScript values -------------------------------------------------------------------------------

def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite(value: Any) -> bool:
    """``Number.isFinite``."""
    return _is_number(value) and (isinstance(value, int) or math.isfinite(value))


def _is_integer(value: Any) -> bool:
    """``Number.isInteger``: a finite number with no fraction, so ``1.0`` counts and ``True`` does not."""
    return _is_finite(value) and (isinstance(value, int) or value.is_integer())


def _number(value: int | float) -> int | float:
    """A JavaScript number as Python holds it: whole values as ``int`` (``-0`` as 0), others as ``float``."""
    if isinstance(value, float) and value.is_integer() and abs(value) < _MAX_SAFE:
        return int(value)
    return value


def _utf16_units(text: str) -> int:
    """``String.length``."""
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


def _utf16_slice(text: str, count: int) -> str:
    """``String.prototype.slice(0, count)``: a cut by UTF-16 code units, which may split a surrogate pair."""
    return text.encode('utf-16-le', 'surrogatepass')[:2 * count].decode('utf-16-le', 'surrogatepass')


def _utf16_order(text: str) -> bytes:
    """The key ``Array.prototype.sort`` orders strings by: their UTF-16 code units."""
    return text.encode('utf-16-be', 'surrogatepass')


def _own_keys(record: dict) -> list[str]:
    """``Object.keys`` order: array-index keys ascending by value, then the others as they were written."""
    def index(key: str) -> bool:
        return bool(_ARRAY_INDEX.fullmatch(key)) and int(key) < 2 ** 32 - 1
    indices = sorted((key for key in record if index(key)), key=int)
    return indices + [key for key in record if not index(key)]


def _number_text(value: int | float) -> str:
    """``Number.prototype.toString()`` for a finite number."""
    if isinstance(value, int):
        if abs(value) < _MAX_SAFE:
            return str(value)
        value = float(value)  # JavaScript holds every number as a double
    if value == 0:
        return '0'
    if value.is_integer() and abs(value) < _MAX_SAFE:
        return str(int(value))
    sign = '-' if value < 0 else ''
    # repr gives the shortest digits that read back as the same double, as JavaScript does.
    mantissa, _, exponent = repr(abs(value)).partition('e')
    whole, _, fraction = mantissa.partition('.')
    digits, point = whole + fraction, len(whole) + (int(exponent) if exponent else 0)
    stripped = digits.lstrip('0')
    digits, point = stripped.rstrip('0'), point - (len(digits) - len(stripped))
    count = len(digits)
    if count <= point <= 21:
        text = digits + '0' * (point - count)
    elif 0 < point <= 21:
        text = f'{digits[:point]}.{digits[point:]}'
    elif -6 < point <= 0:
        text = '0.' + '0' * -point + digits
    else:
        power = point - 1
        sign_power = '+' if power >= 0 else '-'
        text = (digits if count == 1 else f'{digits[0]}.{digits[1:]}') + f'e{sign_power}{abs(power)}'
    return sign + text


_ESCAPES = {'"': '\\"', '\\': '\\\\', '\b': '\\b', '\f': '\\f', '\n': '\\n', '\r': '\\r', '\t': '\\t'}


def _string_text(text: str) -> str:
    """``JSON.stringify`` of a string: short escapes, other controls and lone surrogates as ``\\uXXXX``."""
    out = []
    for char in text:
        code = ord(char)
        if char in _ESCAPES:
            out.append(_ESCAPES[char])
        elif code < 0x20 or 0xD800 <= code <= 0xDFFF:
            out.append(f'\\u{code:04x}')
        else:
            out.append(char)
    return '"' + ''.join(out) + '"'


def stringify(value: Any, indent: int = 0, _depth: int = 0) -> str:
    """``JSON.stringify(value, null, indent)`` for dicts, lists, strings, numbers, booleans and ``None``."""
    if value is None:
        return 'null'
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    if _is_number(value):
        return _number_text(value) if _is_finite(value) else 'null'
    if isinstance(value, str):
        return _string_text(value)
    pad, inner = ' ' * (indent * _depth), ' ' * (indent * (_depth + 1))
    joiner, opening, closing = (',\n' + inner, '\n' + inner, '\n' + pad) if indent else (',', '', '')
    colon = ': ' if indent else ':'
    if isinstance(value, (list, tuple)):
        if not value:
            return '[]'
        items = [stringify(item, indent, _depth + 1) for item in value]
        return '[' + opening + joiner.join(items) + closing + ']'
    if isinstance(value, Mapping):
        if not value:
            return '{}'
        items = [_string_text(key) + colon + stringify(value[key], indent, _depth + 1) for key in _own_keys(dict(value))]
        return '{' + opening + joiner.join(items) + closing + '}'
    raise TypeError(f'cannot write {type(value).__name__} as JSON')


def _parse_constant(name: str):
    raise ValueError(f'{name} is not JSON')


def _parse_int(text: str) -> int | float:
    # JavaScript reads every number as a double: a long run of digits rounds (or overflows to Infinity)
    # instead of failing, exactly as float() does; short ones are exact either way.
    return int(text) if len(text) <= 15 else float(text)


def _json_parse(text: str) -> Any:
    """``JSON.parse``: Python's reader without its extensions (``NaN``, ``Infinity``).

    ``JSON.parse`` reads arrays and objects nested as deep as 64 KiB allows; Python's C reader stops at
    its recursion limit. A text that deep is read again by the pure-Python reader with room to recurse,
    so the depth of a file never changes the answer.
    """
    decoder = json.JSONDecoder(parse_constant=_parse_constant, parse_int=_parse_int)
    try:
        return decoder.decode(text)
    except RecursionError:
        pass
    decoder.scan_once = py_make_scanner(decoder)
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 8 * COMPOSITION_FILE_MAX_UNITS))
    try:
        return decoder.decode(text)
    finally:
        sys.setrecursionlimit(limit)


# ---- Names and panels --------------------------------------------------------------------------------

def composition_name(value: Any) -> str:
    """The Studio's ``compositionName``: one NFC line of at most 80 characters, spaces collapsed."""
    if not isinstance(value, str):
        return ''
    text = _CONTROL.sub(' ', unicodedata.normalize('NFC', value))
    text = _TRIM.sub('', _SPACE_RUN.sub(' ', text))
    return _TRIM.sub('', text[:COMPOSITION_NAME_MAX])


def _clean_mix(value: Any) -> str | None:
    """The Studio's ``cleanMix``: a family letter and distinct loop numbers without leading zeros, or None."""
    match = _MIX.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    loops = [int(part) for part in match[2].split('.')]
    return f"{match[1]}{'.'.join(map(str, loops))}" if len(set(loops)) == len(loops) else None


def _muted(value: Any) -> bool:
    """Distinct panel numbers from 1 to 12 in ascending order."""
    if not isinstance(value, list) or len(value) > MAX_PANELS or not all(_is_integer(item) for item in value):
        return False
    return all(1 <= item <= MAX_PANELS for item in value) and all(a < b for a, b in zip(value, value[1:]))


# ---- Readers ------------------------------------------------------------------------------------------

def composition_version(record: Any) -> int:
    """The version a record declares, read before any other field; a refusal if it is not one this reads."""
    if not isinstance(record, dict):
        _fail('it is not a composition record')
    value = record.get('format')
    if not isinstance(value, str) or not value.startswith(COMPOSITION_FORMAT_PREFIX):
        _fail('it is not a SIMVLTANEA composition')
    match = _FORMAT.fullmatch(value)
    if not match:
        _fail(f'unknown format {_utf16_slice(_string_text(value), 60)}')
    version = int(match[1])
    if version > COMPOSITION_VERSION:
        _fail(f'it was made by a newer Studio ({value})')
    return version


def _read_v1(record: dict, seed_optional: bool) -> dict:
    """Version 1 (#186): omitted fields take the version 1 defaults; present ones must be exactly right."""
    unknown = sorted((key for key in record if key not in COMPOSITION_KEYS), key=_utf16_order)
    if unknown:
        _fail('unknown field ' + ', '.join(_utf16_slice(_string_text(key), 40) for key in unknown))
    defaults = COMPOSITION_V1_DEFAULTS
    out = {'format': COMPOSITION_FORMAT, 'name': defaults['name'], 'seed': None, 'roll': defaults['roll'],
           'mix': defaults['mix'], 'builtin': defaults['builtin'], 'seconds': defaults['seconds'],
           'loop': defaults['loop'], 'evolve': defaults['evolve'], 'filters': defaults['filters'],
           'filter_settings': dict(defaults['filter_settings']), 'volume': defaults['volume'], 'muted_panels': [],
           'interaction': defaults['interaction']}
    if 'name' in record:
        if not isinstance(record['name'], str):
            _fail('the name must be text')
        out['name'] = composition_name(record['name'])
        if out['name'] != record['name']:
            _fail('the name must be one line of at most 80 characters')
    # Only a link may lack a seed (it then plays a fresh roll); a saved composition always names one.
    seed = record.get('seed')
    if not (seed_optional and seed is None) and not (_is_integer(seed) and 0 <= seed <= SEED_MAX):
        _fail('the seed must be a whole number from 0 to 4294967295')
    out['seed'] = _number(seed) if seed is not None else None
    if 'roll' in record:
        if not (_is_number(record['roll']) and record['roll'] in (1, 2)):
            _fail('the roll version must be 1 or 2')
        out['roll'] = _number(record['roll'])
    if record.get('mix') is not None:
        if _clean_mix(record['mix']) != record['mix']:
            _fail('the panels must be a family letter and distinct loop numbers, like s3.7.1')
        out['mix'] = record['mix']
    for key in ('builtin', 'evolve', 'filters'):
        if key in record:
            if not isinstance(record[key], bool):
                _fail(f'{key} must be true or false')
            out[key] = record[key]
    if 'seconds' in record:
        if not (_is_integer(record['seconds']) and 1 <= record['seconds'] <= COMPOSITION_V1_LIMITS['seconds']):
            _fail(f"the length must be a whole number of seconds from 1 to {COMPOSITION_V1_LIMITS['seconds']}")
        out['seconds'] = _number(record['seconds'])
    if 'loop' in record:
        if not isinstance(record['loop'], str) or record['loop'] not in ('boomerang', 'forward'):
            _fail('the loop direction must be boomerang or forward')
        out['loop'] = record['loop']
    if 'filter_settings' in record:
        out['filter_settings'] = _read_filter_settings_v1(record['filter_settings'])
    if 'volume' in record:
        if not (_is_integer(record['volume']) and 0 <= record['volume'] <= COMPOSITION_V1_LIMITS['volume']):
            _fail('the volume must be a whole number from 0 to 100')
        out['volume'] = _number(record['volume'])
    if 'muted_panels' in record:
        panels = record['muted_panels']
        if not _muted(panels):
            _fail('the muted panels must be distinct panel numbers from 1 to 12, in ascending order')
        if out['mix'] and any(panel > len(out['mix'].split('.')) for panel in panels):
            _fail('a muted panel is beyond the panel count')
        out['muted_panels'] = [_number(panel) for panel in panels]
    if 'interaction' in record:
        limit = COMPOSITION_V1_LIMITS['interaction']
        if not (_is_integer(record['interaction']) and 0 <= record['interaction'] <= limit):
            _fail(f'the interaction must be a whole number from 0 to {limit}')
        out['interaction'] = _number(record['interaction'])
    return out


def _read_filter_settings_v1(settings: Any) -> dict:
    if not isinstance(settings, dict):
        _fail('the filter settings must be a record')
    for key in _own_keys(settings):
        if key not in FILTER_SETTING_KEYS:
            _fail(f'unknown filter setting {_utf16_slice(_string_text(key), 40)}')
    limits = COMPOSITION_V1_LIMITS['filter_settings']
    out = dict(COMPOSITION_V1_DEFAULTS['filter_settings'])
    for key in FILTER_SETTING_KEYS:
        if key not in settings:
            continue
        value = settings[key]
        if key == 'curve':
            if not isinstance(value, str) or value not in ('linear', 'smooth'):
                _fail(f'the filter setting {key} is out of range')
            out[key] = value
            continue
        low, high = limits[key]
        if not (_is_finite(value) and low <= value <= high):
            _fail(f'the filter setting {key} is out of range')
        out[key] = _number(value)
    return {key: out[key] for key in FILTER_SETTING_KEYS}


# Each version's reader; a version 2 adds its own and keeps this one, changed only to return its shape.
_READERS = MappingProxyType({1: _read_v1})


def normalize_composition(record: Any, *, seed_optional: bool = False) -> dict:
    """A parsed record (any version this reads) checked by its own reader and returned as a current record.

    ``seed_optional`` is for records read from a link, which may name no seed; a file always names one.
    """
    return _READERS[composition_version(record)](record, seed_optional)


def parse_composition_file(text: Any) -> dict:
    """The Studio's ``parseCompositionFile``: file text to a current record, or a refusal."""
    if not isinstance(text, str):
        _fail('it is not text')
    if _utf16_units(text) > COMPOSITION_FILE_MAX_UNITS:
        _fail('the file is too large')
    try:
        data = _json_parse(text)
    except ValueError:
        _fail('it is not valid JSON')
    return normalize_composition(data)


def read_composition_bytes(data: bytes) -> dict:
    """File bytes as the Studio's **Open file** reads them: over 64 KiB is refused unread; the rest is
    decoded as UTF-8 the way ``File.text()`` does (a leading byte order mark dropped, malformed bytes
    replaced) and parsed."""
    if len(data) > COMPOSITION_FILE_MAX_UNITS:
        _fail('the file is too large')
    if data.startswith(b'\xef\xbb\xbf'):
        data = data[3:]
    return parse_composition_file(data.decode('utf-8', 'replace'))


def composition_file(record: Any) -> str:
    """The canonical file text: every field in table order (``interaction`` left out at 0), two-space
    indentation and a final newline. The same record always gives the same text."""
    current = normalize_composition(record)
    keys = [key for key in COMPOSITION_KEYS
            if key != 'interaction' or current['interaction'] != COMPOSITION_V1_DEFAULTS['interaction']]
    return stringify({key: current[key] for key in keys}, 2) + '\n'


__all__ = [
    'COMPOSITION_FILE_MAX_UNITS', 'COMPOSITION_FORMAT', 'COMPOSITION_FORMAT_PREFIX', 'COMPOSITION_KEYS',
    'COMPOSITION_V1_DEFAULTS', 'COMPOSITION_V1_LIMITS', 'COMPOSITION_VERSION', 'CompositionFileError',
    'FILTER_SETTING_KEYS', 'REFUSAL_PREFIX', 'composition_file', 'composition_name', 'composition_version',
    'normalize_composition', 'parse_composition_file', 'read_composition_bytes', 'stringify',
]
