"""Flag a held-post crop that is enlarged too far or rendered blown out.

A post pane that shows a tiny part of its source scaled to fill the cell is
soft and can read as a white column. Two checks:

* Enlargement: the crop rectangle is scaled to *fill* the cell (cover fit, the
  way a pane is filled), so the factor is ``max(cell_w / crop_w, cell_h / crop_h)``.
  Over ``ENLARGEMENT_LIMIT`` (4x) fails. The source size is used only to confirm
  that the crop lies inside it.
* Blown out: given the rendered pane image, the share of pixels with Rec. 601
  luma 235 or above. Over ``BLOWN_OUT_LIMIT`` (25%) fails.

    python3 -m tools.publishing.crop_check --source 1920x1080 --crop 400,200,640,360 \\
        --cell 540x960 [--pane pane.png]

``--crop`` is ``x,y,width,height`` in source pixels. Exit 0 when every given
check passes, 1 when one fails, 2 on unusable input.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ENLARGEMENT_LIMIT = 4.0
BLOWN_OUT_LIMIT = 0.25
LUMA_LIMIT = 235


def enlargement(source: tuple[int, int], crop: tuple[int, int, int, int], cell: tuple[int, int]) -> float:
    """Scale factor of ``crop`` (x, y, w, h) filling ``cell`` (w, h) after fit-to-cell."""
    sw, sh = source
    x, y, w, h = crop
    cw, ch = cell
    if min(sw, sh, w, h, cw, ch) <= 0 or x < 0 or y < 0:
        raise ValueError('sizes must be positive and the crop origin must not be negative')
    if x + w > sw or y + h > sh:
        raise ValueError(f'crop {w}x{h} at {x},{y} lies outside the {sw}x{sh} source')
    return max(cw / w, ch / h)


def blown_out_share(path: Path) -> float:
    """Share of pixels in the image at ``path`` with luma (Rec. 601) of 235 or above."""
    from PIL import Image
    with Image.open(path) as image:
        gray = image.convert('L')
        histogram = gray.histogram()
    total = sum(histogram)
    if total == 0:
        raise ValueError(f'{path.name} has no pixels')
    return sum(histogram[LUMA_LIMIT:]) / total


def _pair(text: str, sep: str = 'x', count: int = 2) -> tuple[int, ...]:
    parts = text.lower().split(sep)
    if len(parts) != count:
        raise argparse.ArgumentTypeError(f'expected {count} integers separated by {sep!r}, got {text!r}')
    try:
        return tuple(int(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f'expected integers, got {text!r}') from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.crop_check',
        description='Fail when a crop is enlarged over 4x to fill its cell or its pane is over 25% luma 235+.')
    parser.add_argument('--source', required=True, type=_pair, metavar='WxH', help='source size in pixels')
    parser.add_argument('--crop', required=True, type=lambda t: _pair(t, ',', 4), metavar='X,Y,W,H',
                        help='crop rectangle in source pixels')
    parser.add_argument('--cell', required=True, type=_pair, metavar='WxH', help='cell size in pixels')
    parser.add_argument('--pane', type=Path, default=None, help='rendered pane image to test for blown-out pixels')
    args = parser.parse_args(argv)
    try:
        factor = enlargement(args.source, args.crop, args.cell)
        share = blown_out_share(args.pane) if args.pane else None
    except (ValueError, OSError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    failed = False
    print(f'enlargement {factor:.2f}x (limit {ENLARGEMENT_LIMIT:g}x)')
    if factor > ENLARGEMENT_LIMIT:
        print(f'FAIL: crop is enlarged {factor:.1f}x', file=sys.stderr)
        failed = True
    if share is not None:
        print(f'luma {LUMA_LIMIT}+ share {share:.1%} (limit {BLOWN_OUT_LIMIT:.0%})')
        if share > BLOWN_OUT_LIMIT:
            print(f'FAIL: {share:.0%} of the pane is blown out', file=sys.stderr)
            failed = True
    if not failed:
        print('All clear: crop and pane are within limits')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
