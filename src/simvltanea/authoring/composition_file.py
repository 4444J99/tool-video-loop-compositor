"""Composition files in Python: a second reader of ``simvltanea.composition/N``, held to the Studio's.

docs/COMPOSITION_FORMAT.md defines the format. The Studio's reader is ``browser.studio.js``
(``compositionVersion``, ``normalizeComposition``, ``compositionFile``, ``parseCompositionFile``); this
module reads the same files, applies the same checks and defaults in the same order, returns the same
current record and refuses the same files with the same one-line reasons. The parity test
(``simvltanea/browser/test_browser_composition_parity.py``) feeds one table of files to both readers and
requires identical records, canonical bytes and refusals.

Version 2 (#238) adds ``clocking``, which the Studio checks in ``browser.clocking.js``
(``normalizeClocking``, ``resolveClocks``); this module checks it the same way, with exact rationals.

Version 3 (#239) adds ``own_clips``: clips from a visitor's own folder, each named only by the SHA-256 of its
bytes. A record is written as version 3 only when it names own clips; every other record keeps the version 2
bytes, exactly as the Studio writes them.

Version 4 (#285) adds ``mode``: the play mode that chooses the public library's clips (a name from
``play_presets.PRESET_TABLE``). A record is written as version 4 only when it names a mode.

Version 5 (#287) lets ``clocking`` be seeded: ``phases`` and ``drift`` may be ``"seeded"``, and ``drift_max``
bounds a seeded drift. The values are drawn from the composition's seed when the clocks are set
(``play_clock.resolve_clocks``); the record keeps ``seeded`` as written. A record is written as version 5 only
when its clocking is seeded.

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
from fractions import Fraction
import sys
import unicodedata
from json.scanner import py_make_scanner
from types import MappingProxyType
from typing import Any, Mapping

from .play_presets import PRESET_TABLE

COMPOSITION_VERSION = 5
COMPOSITION_FORMAT_PREFIX = 'simvltanea.composition/'
COMPOSITION_FORMAT = f'{COMPOSITION_FORMAT_PREFIX}{COMPOSITION_VERSION}'
# The version a record without own clips or a play mode is written in: version 3 only adds own_clips and
# version 4 only adds mode.
COMPOSITION_V2_FORMAT = f'{COMPOSITION_FORMAT_PREFIX}2'
COMPOSITION_V3_FORMAT = f'{COMPOSITION_FORMAT_PREFIX}3'
COMPOSITION_V4_FORMAT = f'{COMPOSITION_FORMAT_PREFIX}4'
COMPOSITION_FILE_MAX_UNITS = 64 * 1024
COMPOSITION_NAME_MAX = 80
MAX_PANELS = 12
SEED_MAX = 0xFFFFFFFF
REFUSAL_PREFIX = 'This composition cannot be opened: '

# Every field of a current (version 4) file, in canonical order (the order of the field table). Version 1
# has the same fields without `clocking`.
COMPOSITION_KEYS = ('format', 'name', 'seed', 'roll', 'mix', 'builtin', 'seconds', 'loop', 'evolve',
                    'filters', 'filter_settings', 'volume', 'muted_panels', 'interaction', 'clocking', 'own_clips',
                    'mode')
COMPOSITION_V3_KEYS = tuple(key for key in COMPOSITION_KEYS if key != 'mode')
COMPOSITION_V2_KEYS = tuple(key for key in COMPOSITION_V3_KEYS if key != 'own_clips')
COMPOSITION_V1_KEYS = tuple(key for key in COMPOSITION_V2_KEYS if key != 'clocking')
# The play modes a version 4 record may name (#285): the built-in presets, in table order.
PLAY_MODES = tuple(PRESET_TABLE)
# An own clip's fingerprint (version 3): the SHA-256 of its bytes as 64 lowercase hex digits.
_FINGERPRINT = re.compile(r'[0-9a-f]{64}')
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

# Clocking (version 2): the settings in canonical order, their defaults and ranges as browser.clocking.js
# fixes them. A range given three values excludes its upper bound.
CLOCKING_MODES = ('off', 'free', 'sync')
CLOCKING_KEYS = ('mode', 'master_rate', 'cycle_seconds', 'ratios', 'phases', 'drift', 'drift_max')
# The settings before seeded clocking (versions 2 to 4); drift_max arrived with version 5 (#287).
CLOCKING_V2_KEYS = tuple(key for key in CLOCKING_KEYS if key != 'drift_max')
CLOCKING_DEFAULTS: Mapping[str, Any] = MappingProxyType({
    'mode': 'off', 'master_rate': '1', 'cycle_seconds': '4', 'ratios': ('1',), 'phases': ('0',), 'drift': ('0',),
    'drift_max': '1/200'})
CLOCKING_LIMITS: Mapping[str, tuple] = MappingProxyType({
    'master_rate': ('1/16', '8'), 'cycle_seconds': ('1/4', '3600'), 'ratios': ('1/16', '8'),
    'phases': ('0', '1', 'open'), 'drift': ('-1/50', '1/50'), 'drift_max': ('1/1000', '1/50')})
SEEDED = 'seeded'
CLOCKING_LIST_MAX = 12
CLOCKING_DENOMINATOR = 1000
RATE_GRID = 1_000_000
RATE_LOW, RATE_HIGH = '1/16', '8'

_FORMAT = re.compile(r'simvltanea\.composition/([1-9][0-9]{0,5})')
_MIX = re.compile(r'([sa])([0-9]{1,4}(?:\.[0-9]{1,4}){0,11})')
# JavaScript's \s and String.prototype.trim: WhiteSpace and LineTerminator (Unicode Zs, not Python's isspace).
_JS_SPACE = '\t\n\v\f\r    -     　﻿'
_CONTROL = re.compile('[\u0000-\u001f\u007f-\u009f  ]')
_SPACE_RUN = re.compile(f'[{_JS_SPACE}]+')
_TRIM = re.compile(f'\\A[{_JS_SPACE}]+|[{_JS_SPACE}]+\\Z')
_RATIONAL = re.compile(r'-?[0-9]{1,12}(?:\.[0-9]{1,12})?(?:/[0-9]{1,12})?')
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
        # A JavaScript array index has at most ten decimal digits.  Test that
        # before int(): Python deliberately refuses unbounded decimal strings.
        return len(key) <= 10 and bool(_ARRAY_INDEX.fullmatch(key)) and int(key) < 2 ** 32 - 1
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


# ---- Clocking (version 2) ----------------------------------------------------------------------------

def _fraction_text(value: Fraction) -> str:
    """``str(Fraction)``, as the Studio writes a rational: ``"3/2"``, ``"2"``, ``"-1/100"``."""
    return str(value)


def _parse_rational(text: str) -> Fraction:
    """Text matching the rational pattern, read exactly (``"0.25"`` is 1/4); a zero denominator raises."""
    whole, _, denominator = text.partition('/')
    if '.' in whole:
        negative = whole.startswith('-')
        integer, fraction = whole.lstrip('-').split('.')
        return Fraction(int(integer + fraction) * (-1 if negative else 1), 10 ** len(fraction))
    if denominator and int(denominator) == 0:
        raise ZeroDivisionError('division by zero')
    return Fraction(int(whole), int(denominator) if denominator else 1)


def canonical_rational(value: Any, low: str, high: str, open_high: bool = False) -> str | None:
    """``canonicalRational``: a JSON number or text (``"3/2"``, ``"0.25"``, ``"-1/100"``) within
    ``[low, high]`` (``high`` excluded when ``open_high``), denominator at most 1000, as canonical text; else
    None. A number is read through its JavaScript text, so ``1e-7`` is refused as JavaScript refuses it."""
    if isinstance(value, bool) or not (isinstance(value, str) or _is_number(value)):
        return None
    if _is_number(value) and not _is_finite(value):
        return None
    written = value if isinstance(value, str) else _number_text(_number(value))
    if not _RATIONAL.fullmatch(written) or ('.' in written and '/' in written):
        return None
    try:
        number = _parse_rational(written)
    except ZeroDivisionError:
        return None
    low_value, high_value = Fraction(low), Fraction(high)
    if (number.denominator > CLOCKING_DENOMINATOR or number < low_value or number > high_value
            or (open_high and number == high_value)):
        return None
    return _fraction_text(number)


def _canonical_list(value: Any, key: str, seeded: bool = True) -> list[str] | str | None:
    low, high, *rest = CLOCKING_LIMITS[key]
    if key == 'phases' and value == 'even' and isinstance(value, str):
        return 'even'
    if seeded and key in ('phases', 'drift') and isinstance(value, str) and value == SEEDED:
        return SEEDED
    if not isinstance(value, list) or not 1 <= len(value) <= CLOCKING_LIST_MAX:
        return None
    out = [canonical_rational(item, low, high, bool(rest)) for item in value]
    return None if None in out else out


def _grid(value: Fraction, steps: int) -> Fraction:
    """The value itself when its denominator is at most ``steps``, else rounded half up to ``1/steps``."""
    if value.denominator <= steps:
        return value
    return Fraction(math.floor(Fraction(value.numerator * steps * 2 + value.denominator, value.denominator * 2)), steps)


def _panel_rate(master: Fraction, ratio: Fraction, drift: Fraction, k: int) -> Fraction:
    rate = _grid(master * ratio * (1 + drift), RATE_GRID)
    if rate < Fraction(RATE_LOW) or rate > Fraction(RATE_HIGH):
        _fail(f'panel {k + 1} would play at rate {_fraction_text(rate)}, outside {RATE_LOW} to {RATE_HIGH}')
    return rate


def clock_rates(clocking: Mapping[str, Any], panels: int) -> list[Fraction]:
    """``checkRates``: each panel's rate, in panel order; a refusal naming the first panel whose rate leaves the
    browser's range of 1/16 to 8. A seeded drift is tried at ``-drift_max`` and ``drift_max`` (a rate grows with its
    drift), so a record that passes plays in range for every seed; its panel's rate is given at ``drift_max``."""
    master = Fraction(clocking['master_rate'])
    rates = []
    for k in range(panels):
        ratios, drift = clocking['ratios'], clocking['drift']
        ratio = Fraction(ratios[k % len(ratios)])
        if clocking['mode'] != 'free':
            rates.append(_panel_rate(master, ratio, Fraction(0), k))
        elif drift == SEEDED:
            bound = Fraction(clocking['drift_max'])
            _panel_rate(master, ratio, -bound, k)
            rates.append(_panel_rate(master, ratio, bound, k))
        else:
            rates.append(_panel_rate(master, ratio, Fraction(drift[k % len(drift)]), k))
    return rates


def normalize_clocking(clocking: Any, panels: int = MAX_PANELS, seeded: bool = True) -> dict | None:
    """``normalizeClocking``: a composition's clocking as its full canonical record, or None when its mode is
    off; a refusal otherwise. ``panels`` is the composition's panel count when ``mix`` names it. ``seeded=False``
    reads it as versions 2 to 4 do: no ``seeded`` value and no ``drift_max``. The canonical record holds
    ``drift_max`` exactly when its drift is seeded."""
    if not isinstance(clocking, dict):
        _fail('the clocking must be a record')
    keys = CLOCKING_KEYS if seeded else CLOCKING_V2_KEYS
    unknown = sorted((key for key in clocking if key not in keys), key=_utf16_order)
    if unknown:
        _fail('unknown clocking setting ' + ', '.join(_utf16_slice(_string_text(key), 40) for key in unknown))
    mode = clocking.get('mode', CLOCKING_DEFAULTS['mode'])
    if not isinstance(mode, str) or mode not in CLOCKING_MODES:
        _fail('the clocking mode must be off, free or sync')
    out: dict[str, Any] = {'mode': mode}
    for key in CLOCKING_V2_KEYS[1:]:
        default = CLOCKING_DEFAULTS[key]
        if key not in clocking:
            out[key] = list(default) if isinstance(default, tuple) else default
            continue
        if isinstance(default, tuple):
            value = _canonical_list(clocking[key], key, seeded)
        else:
            value = canonical_rational(clocking[key], *CLOCKING_LIMITS[key][:2])
        if value is None:
            _fail(f'the clocking setting {key} is out of range')
        out[key] = value
    if 'drift_max' in clocking:
        if out['drift'] != SEEDED:
            _fail('drift_max needs seeded drift')
        value = canonical_rational(clocking['drift_max'], *CLOCKING_LIMITS['drift_max'])
        if value is None:
            _fail('the clocking setting drift_max is out of range')
        out['drift_max'] = value
    elif out['drift'] == SEEDED:
        out['drift_max'] = CLOCKING_DEFAULTS['drift_max']
    if mode == 'sync' and (out['drift'] == SEEDED or any(value != '0' for value in out['drift'])):
        _fail('sync clocking cannot drift')
    if mode == 'off':
        return None
    clock_rates(out, panels)
    return out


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


def _read_fields(record: dict, keys: tuple[str, ...], seed_optional: bool) -> dict:
    """The fields versions 1 and 2 share, read the version 1 way: omitted fields take the version 1 defaults,
    present ones must be exactly right and fields outside ``keys`` are refused. The result is a current
    record, unclocked."""
    unknown = sorted((key for key in record if key not in keys), key=_utf16_order)
    if unknown:
        _fail('unknown field ' + ', '.join(_utf16_slice(_string_text(key), 40) for key in unknown))
    defaults = COMPOSITION_V1_DEFAULTS
    out = {'format': COMPOSITION_FORMAT, 'name': defaults['name'], 'seed': None, 'roll': defaults['roll'],
           'mix': defaults['mix'], 'builtin': defaults['builtin'], 'seconds': defaults['seconds'],
           'loop': defaults['loop'], 'evolve': defaults['evolve'], 'filters': defaults['filters'],
           'filter_settings': dict(defaults['filter_settings']), 'volume': defaults['volume'], 'muted_panels': [],
           'interaction': defaults['interaction'], 'clocking': None, 'own_clips': None, 'mode': None}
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


def _read_v1(record: dict, seed_optional: bool) -> dict:
    """Version 1 (#186): the first file version. It has no clocking, so it reads as unclocked."""
    return _read_fields(record, COMPOSITION_V1_KEYS, seed_optional)


def is_seeded(clocking: Mapping[str, Any] | None) -> bool:
    """``isSeeded``: whether a clocking record draws its phases or drift from the seed (version 5)."""
    return bool(clocking) and (clocking.get('phases') == SEEDED or clocking.get('drift') == SEEDED)


def _read_v2(record: dict, seed_optional: bool, keys: tuple[str, ...] = COMPOSITION_V2_KEYS,
             seeded_clocking: bool = False) -> dict:
    """Version 2 (#238): version 1 and ``clocking``. An omitted clocking, ``null`` or mode off is ``None``.
    Clocking is checked against the panel count when ``mix`` names it, else every count up to twelve."""
    out = _read_fields(record, keys, seed_optional)
    if record.get('clocking') is not None:
        # Seeded phases and drift (and drift_max) exist from version 5 (#287); earlier versions refuse them.
        out['clocking'] = normalize_clocking(record['clocking'],
                                             len(out['mix'].split('.')) if out['mix'] else MAX_PANELS,
                                             seeded=seeded_clocking)
    return out


def own_mix(family_initial: str, count: int) -> str:
    """``ownMix``: the ``mix`` of a composition of own clips, the family's initial and panels numbered from 0."""
    return family_initial + '.'.join(str(index) for index in range(count))


def _read_v3(record: dict, seed_optional: bool, keys: tuple[str, ...] = COMPOSITION_V3_KEYS,
             seeded_clocking: bool = False) -> dict:
    """Version 3 (#239): version 2 and ``own_clips``. Omitted or ``null``, the built-in or public loops;
    present, 1 to 12 distinct fingerprints beside a ``mix`` that numbers the panels from 0, without builtin."""
    out = _read_v2(record, seed_optional, keys, seeded_clocking)
    clips = record.get('own_clips')
    if clips is None:
        return out
    if (not isinstance(clips, list) or not clips or len(clips) > MAX_PANELS
            or any(not isinstance(clip, str) or not _FINGERPRINT.fullmatch(clip) for clip in clips)
            or len(set(clips)) != len(clips)):
        _fail('the own clips must be 1 to 12 distinct fingerprints of 64 hex digits')
    if not out['mix'] or out['mix'] != own_mix(out['mix'][0], len(clips)):
        _fail('the panels of own clips must be numbered from 0, one per clip, like s0.1.2')
    if out['builtin']:
        _fail('a composition of own clips cannot play the built-in loops')
    out['own_clips'] = list(clips)
    return out


def _read_v4(record: dict, seed_optional: bool, seeded_clocking: bool = False) -> dict:
    """Version 4 (#285): version 3 and ``mode``. Omitted or ``null``, the clips are rolled as before; present,
    the name of a play mode (``PLAY_MODES``), which chooses the public library's clips. The built-in loops and
    own clips have no play mode."""
    out = _read_v3(record, seed_optional, COMPOSITION_KEYS, seeded_clocking)
    mode = record.get('mode')
    if mode is None:
        return out
    if not isinstance(mode, str):
        _fail('the play mode must be text')
    if mode not in PLAY_MODES:
        _fail(f'unknown play mode {_utf16_slice(_string_text(mode), 40)}')
    if out['builtin']:
        _fail('the built-in loops have no play mode')
    if out['own_clips'] is not None:
        _fail('a composition of own clips has no play mode')
    out['mode'] = mode
    return out


# Each version's reader; a later version adds its own and keeps these, changed only to return its shape.
def _read_v5(record: dict, seed_optional: bool) -> dict:
    """Version 5 (#287): version 4 whose clocking may be seeded: ``seeded`` phases, ``seeded`` drift and
    ``drift_max``, drawn from the composition's seed when the clocks are set."""
    return _read_v4(record, seed_optional, seeded_clocking=True)


_READERS = MappingProxyType({1: _read_v1, 2: _read_v2, 3: _read_v3, 4: _read_v4, 5: _read_v5})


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
    """The canonical file text: every field in table order (``interaction`` left out at 0, ``clocking`` when
    off, ``own_clips`` and ``mode`` when None), two-space indentation and a final newline, in the version that
    holds the record: 5 with seeded clocking, 4 with a play mode, 3 with own clips, else 2. The same record always gives the same text."""
    current = normalize_composition(record)
    keys = [key for key in COMPOSITION_KEYS
            if (key != 'interaction' or current['interaction'] != COMPOSITION_V1_DEFAULTS['interaction'])
            and (key != 'clocking' or current['clocking'] is not None)
            and (key != 'own_clips' or current['own_clips'] is not None)
            and (key != 'mode' or current['mode'] is not None)]
    written = {key: current[key] for key in keys}
    written['format'] = (COMPOSITION_FORMAT if is_seeded(current['clocking']) else COMPOSITION_V4_FORMAT
                         if current['mode'] else COMPOSITION_V3_FORMAT if current['own_clips'] else COMPOSITION_V2_FORMAT)
    return stringify(written, 2) + '\n'


__all__ = [
    'COMPOSITION_FILE_MAX_UNITS', 'COMPOSITION_FORMAT', 'COMPOSITION_FORMAT_PREFIX', 'COMPOSITION_KEYS',
    'COMPOSITION_V1_DEFAULTS', 'COMPOSITION_V1_KEYS', 'COMPOSITION_V2_FORMAT', 'COMPOSITION_V2_KEYS', 'COMPOSITION_V1_LIMITS', 'COMPOSITION_VERSION',
    'COMPOSITION_V3_FORMAT', 'COMPOSITION_V3_KEYS', 'COMPOSITION_V4_FORMAT', 'PLAY_MODES', 'CLOCKING_V2_KEYS', 'SEEDED',
    'is_seeded',
    'CLOCKING_DEFAULTS', 'CLOCKING_KEYS', 'CLOCKING_LIMITS', 'CLOCKING_MODES', 'CompositionFileError',
    'FILTER_SETTING_KEYS', 'REFUSAL_PREFIX', 'canonical_rational', 'clock_rates', 'composition_file',
    'composition_name', 'composition_version', 'normalize_clocking', 'normalize_composition',
    'own_mix', 'parse_composition_file', 'read_composition_bytes', 'stringify',
]
