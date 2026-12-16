import hashlib
import re
import unittest

from tools.publishing import qr_code
from tools.publishing.qr_code import (_ALIGNMENT, _BLOCKS, _Canvas, _EXP, _LOG, _mask_applies, encode,
                                      format_bits, reed_solomon_remainder, to_svg, version_bits)

STRINGS = ('https://loop-compositor-studio.pages.dev/versions/x/', 'A', 'Zażółć gęślą jaźń ✓ ' * 6)


def decode(matrix):
    """A test decoder: reads the format info from both copies, unmasks, de-interleaves, checks every
    Reed-Solomon block (all syndromes zero) and returns the byte-mode text."""
    size = len(matrix)
    version = (size - 17) // 4
    cell = lambda x, y: 1 if matrix[y][x] else 0
    first = [cell(8, i) for i in range(6)] + [cell(8, 7), cell(8, 8), cell(7, 8)] + [cell(14 - i, 8) for i in range(9, 15)]
    second = [cell(size - 1 - i, 8) for i in range(8)] + [cell(8, size - 15 + i) for i in range(8, 15)]
    assert first == second, 'the two format copies disagree'
    word = sum(bit << i for i, bit in enumerate(first))
    mask = next(m for m in range(8) if format_bits(m) == word)
    template = _Canvas(version)
    bits, right = [], size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vertical in range(size):
            for j in range(2):
                x, upward = right - j, ((right + 1) & 2) == 0
                y = size - 1 - vertical if upward else vertical
                if not template.function[y][x]:
                    bits.append(cell(x, y) ^ int(_mask_applies(mask, x, y)))
        right -= 2
    words = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits) - len(bits) % 8, 8)]
    ec_length, groups = _BLOCKS[version]
    sizes = [size_ for count, size_ in groups for _ in range(count)]
    blocks = [[] for _ in sizes]
    position = 0
    for i in range(max(sizes)):
        for block, length in zip(blocks, sizes):
            if i < length:
                block.append(words[position])
                position += 1
    ecc = [[] for _ in sizes]
    for _ in range(ec_length):
        for block in ecc:
            block.append(words[position])
            position += 1
    data = []
    for block, check in zip(blocks, ecc):
        codeword = block + check
        for root in range(ec_length):   # syndrome at alpha^root must vanish
            total = 0
            for coefficient in codeword:
                total = (_EXP[(_LOG[total] + root) % 255] if total else 0) ^ coefficient
            assert total == 0, 'Reed-Solomon syndrome is not zero'
        data += block
    stream = ''.join(f'{word:08b}' for word in data)
    assert stream[:4] == '0100', 'not byte mode'
    count_bits = 8 if version < 10 else 16
    length = int(stream[4:4 + count_bits], 2)
    body = stream[4 + count_bits:4 + count_bits + 8 * length]
    return bytes(int(body[i:i + 8], 2) for i in range(0, len(body), 8)).decode('utf-8')


class QrCodeTests(unittest.TestCase):
    def test_reference_vectors_for_the_building_blocks(self):
        # The published level-M format words, version-7 information word and a worked Reed-Solomon example.
        self.assertEqual([f'{format_bits(m):015b}' for m in range(3)],
                         ['101010000010010', '101000100100101', '101111001111100'])
        self.assertEqual(f'{version_bits(7):018b}', '000111110010010100')
        self.assertEqual(reed_solomon_remainder([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17], 10),
                         [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])

    def test_matrices_decode_back_to_the_text(self):
        for text in STRINGS:
            matrix = encode(text)
            self.assertEqual(decode(matrix), text)
            self.assertEqual(len(matrix), len(matrix[0]))

    def test_every_supported_version_decodes(self):
        seen = set()
        for length in (1, 14, 26, 42, 62, 84, 106, 122, 152, 180, 213):
            text = ('v' * length)[:length]
            matrix = encode(text)
            seen.add((len(matrix) - 17) // 4)
            self.assertEqual(decode(matrix), text)
        self.assertEqual(seen, set(range(1, 11)))
        self.assertEqual(set(_ALIGNMENT), set(_BLOCKS))

    def test_finder_and_timing_patterns_are_in_place(self):
        matrix = encode(STRINGS[0])
        size = len(matrix)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            self.assertTrue(matrix[cy][cx] and not matrix[cy][cx + 2] and matrix[cy][cx + 3])
        self.assertTrue(all(matrix[6][i] == (i % 2 == 0) for i in range(8, size - 8)))

    def test_three_pinned_matrices(self):
        digests = [hashlib.sha256(''.join(''.join('1' if c else '0' for c in row) for row in encode(t)).encode()).hexdigest()
                   for t in STRINGS]
        self.assertEqual(digests, PINNED)

    def test_too_long_text_is_refused(self):
        with self.assertRaises(qr_code.QrError):
            encode('x' * 300)

    def test_svg_is_deterministic_labelled_and_self_contained(self):
        one = to_svg(STRINGS[0], 'QR code for Version X', 'Opens Version X')
        self.assertEqual(one, to_svg(STRINGS[0], 'QR code for Version X', 'Opens Version X'))
        self.assertIn('<title id="qr-title">QR code for Version X</title>', one)
        self.assertIn('role="img"', one)
        self.assertNotRegex(one, r'href=|<script|<image|url\(')
        modules = sum(int(n) for n in re.findall(r'h(\d+)v1', one))
        self.assertEqual(modules, sum(map(sum, encode(STRINGS[0]))))


PINNED = ['42ae4ecf5592e7226b46c0077bbb945ee1a269946bbc703478269ad650b50eb0',
          '2092585037e9da5651bc5530c31a5a1faebf5717f680e96bd47ad1394a60eeed',
          '3a4e72422ebc5790fb3d409b38ae58f419095e268272df61770b5886b0d5091f']

if __name__ == '__main__':
    unittest.main()
