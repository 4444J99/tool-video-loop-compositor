"""A small, dependency-free QR Code encoder (byte mode, error correction level M, versions 1-10).

It exists so each version page can show a scannable code for its stable link without any
network call or third-party service. The output is fully deterministic: the same text always
gives the same matrix and the same SVG bytes.
"""
from __future__ import annotations

from html import escape

# Per version (1-10), level M: (EC codewords per block, [(block count, data codewords per block), ...]).
_BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
_ALIGNMENT = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38],
    8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}
_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7}
_FORMAT_LEVEL_M = 0b00
QUIET_ZONE = 4


class QrError(ValueError):
    """The text does not fit the supported symbol sizes."""


def _build_tables():
    exp, log, value = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i], log[value] = value, i
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _build_tables()


def _multiply(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        following = [0] * (len(poly) + 1)
        for j, coefficient in enumerate(poly):
            following[j] ^= coefficient
            following[j + 1] ^= _multiply(coefficient, _EXP[i])
        poly = following
    return poly


def reed_solomon_remainder(data: list[int], degree: int) -> list[int]:
    """The `degree` error-correction codewords for `data` (GF(256), polynomial 0x11D)."""
    generator, remainder = _generator(degree), [0] * degree
    for byte in data:
        factor = byte ^ remainder.pop(0)
        remainder.append(0)
        for i in range(degree):
            remainder[i] ^= _multiply(generator[i + 1], factor)
    return remainder


def _capacity(version: int) -> int:
    return sum(count * size for count, size in _BLOCKS[version][1])


def _choose_version(length: int) -> int:
    for version in _BLOCKS:
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + 8 * length <= 8 * _capacity(version):
            return version
    raise QrError(f'{length} bytes do not fit a version 10 code at level M')


def _data_codewords(payload: bytes, version: int) -> list[int]:
    bits = [0, 1, 0, 0]
    count_bits = 8 if version < 10 else 16
    bits += [(len(payload) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for byte in payload:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    capacity_bits = 8 * _capacity(version)
    bits += [0] * min(4, capacity_bits - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    filled = len(words)
    while len(words) < _capacity(version):
        words.append(pad[(len(words) - filled) % 2])
    return words


def _interleave(words: list[int], version: int) -> list[int]:
    ec_length, groups = _BLOCKS[version]
    blocks, position = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[position:position + size])
            position += size
    ecc = [reed_solomon_remainder(block, ec_length) for block in blocks]
    result = []
    for i in range(max(len(block) for block in blocks)):
        result += [block[i] for block in blocks if i < len(block)]
    for i in range(ec_length):
        result += [block[i] for block in ecc]
    return result


def format_bits(mask: int) -> int:
    """The 15 format-information bits for level M and the given mask (BCH 15,5, XOR 0x5412)."""
    data = _FORMAT_LEVEL_M << 3 | mask
    remainder = data
    for _ in range(10):
        remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
    return (data << 10 | remainder) ^ 0x5412


def version_bits(version: int) -> int:
    """The 18 version-information bits (BCH 18,6); only used from version 7."""
    remainder = version
    for _ in range(12):
        remainder = (remainder << 1) ^ ((remainder >> 11) * 0x1F25)
    return version << 12 | remainder


def _mask_applies(mask: int, x: int, y: int) -> bool:
    return (
        (x + y) % 2 == 0, y % 2 == 0, x % 3 == 0, (x + y) % 3 == 0,
        (x // 3 + y // 2) % 2 == 0, x * y % 2 + x * y % 3 == 0,
        (x * y % 2 + x * y % 3) % 2 == 0, ((x + y) % 2 + x * y % 3) % 2 == 0)[mask]


class _Canvas:
    def __init__(self, version: int):
        self.version = version
        self.size = 17 + 4 * version
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.function = [[False] * self.size for _ in range(self.size)]
        self._draw_patterns()

    def _set(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x] = dark
        self.function[y][x] = True

    def _draw_patterns(self) -> None:
        size = self.size
        for i in range(size):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < size and 0 <= y < size:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        centres = _ALIGNMENT[self.version]
        for i, cx in enumerate(centres):
            for j, cy in enumerate(centres):
                if (i == 0 and j == 0) or (i == 0 and j == len(centres) - 1) or (i == len(centres) - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)
        if self.version >= 7:
            bits = version_bits(self.version)
            for i in range(18):
                a, b, bit = size - 11 + i % 3, i // 3, (bits >> i) & 1 == 1
                self._set(a, b, bit)
                self._set(b, a, bit)

    def draw_format(self, mask: int) -> None:
        bits, size = format_bits(mask), self.size

        def bit(i: int) -> bool:
            return (bits >> i) & 1 == 1
        for i in range(6):
            self._set(8, i, bit(i))
        self._set(8, 7, bit(6))
        self._set(8, 8, bit(7))
        self._set(7, 8, bit(8))
        for i in range(9, 15):
            self._set(14 - i, 8, bit(i))
        for i in range(8):
            self._set(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self._set(8, size - 15 + i, bit(i))
        self._set(8, size - 8, True)

    def place(self, codewords: list[int]) -> None:
        bits = [(word >> i) & 1 == 1 for word in codewords for i in range(7, -1, -1)]
        bits += [False] * _REMAINDER_BITS.get(self.version, 0)
        index, right = 0, self.size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vertical in range(self.size):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = self.size - 1 - vertical if upward else vertical
                    if not self.function[y][x] and index < len(bits):
                        self.dark[y][x] = bits[index]
                        index += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        for y in range(self.size):
            for x in range(self.size):
                if not self.function[y][x] and _mask_applies(mask, x, y):
                    self.dark[y][x] = not self.dark[y][x]


def _penalty(matrix: list[list[bool]]) -> int:
    size, score = len(matrix), 0
    lines = [row for row in matrix] + [[matrix[y][x] for y in range(size)] for x in range(size)]
    for line in lines:
        run = 1
        for i in range(1, size + 1):
            if i < size and line[i] == line[i - 1]:
                run += 1
                continue
            if run >= 5:
                score += 3 + run - 5
            run = 1
        text = ''.join('1' if cell else '0' for cell in line)
        for pattern in ('10111010000', '00001011101'):
            start = text.find(pattern)
            while start != -1:
                score += 40
                start = text.find(pattern, start + 1)
    for y in range(size - 1):
        for x in range(size - 1):
            if matrix[y][x] == matrix[y][x + 1] == matrix[y + 1][x] == matrix[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, matrix))
    total = size * size
    score += max(0, (abs(dark * 20 - total * 10) + total - 1) // total - 1) * 10
    return score


def encode(text: str) -> list[list[bool]]:
    """The QR matrix (True = dark, no quiet zone) for `text`, UTF-8 byte mode, level M."""
    payload = text.encode('utf-8')
    version = _choose_version(len(payload))
    codewords = _interleave(_data_codewords(payload, version), version)
    best, best_score = None, None
    for mask in range(8):
        canvas = _Canvas(version)
        canvas.place(codewords)
        canvas.apply_mask(mask)
        canvas.draw_format(mask)
        score = _penalty(canvas.dark)
        if best_score is None or score < best_score:
            best, best_score = canvas.dark, score
    return best


def to_svg(text: str, title: str, description: str = '') -> str:
    """A deterministic standalone SVG for `text`: one dark path on a white square, with a quiet zone."""
    matrix = encode(text)
    size = len(matrix)
    total = size + 2 * QUIET_ZONE
    segments = []
    for y, row in enumerate(matrix):
        x = 0
        while x < size:
            if not row[x]:
                x += 1
                continue
            start = x
            while x < size and row[x]:
                x += 1
            segments.append(f'M{start + QUIET_ZONE} {y + QUIET_ZONE}h{x - start}v1h-{x - start}z')
    details = f'<desc id="qr-desc">{escape(description)}</desc>' if description else ''
    labelled = 'qr-title qr-desc' if description else 'qr-title'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" width="{total * 6}" '
            f'height="{total * 6}" role="img" aria-labelledby="{labelled}" shape-rendering="crispEdges">'
            f'<title id="qr-title">{escape(title)}</title>{details}'
            f'<rect width="{total}" height="{total}" fill="#fff"/>'
            f'<path fill="#000" d="{"".join(segments)}"/></svg>')
