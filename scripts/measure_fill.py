#!/usr/bin/env python3
"""Measure how much of each column is actually used, from the finished PDF.

Ink depth lies: text can reach the bottom of a page while half the page is white,
because a picture slot was reserved and left empty. This measures the thing the reader
sees - for every column, how far down the page the type actually runs.

    python scripts/measure_fill.py data/edition.pdf --min 95 --max 98.5
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

MM = 72 / 25.4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?", default="data/edition.pdf")
    ap.add_argument("--min", type=float, default=95.0, help="minimum mean fill")
    ap.add_argument("--max", type=float, default=98.5, help="maximum mean fill")
    ap.add_argument("--page-min", type=float, default=90.0,
                    help="no single page below this")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    path = Path(args.pdf)
    if not path.exists():
        print(f"measure-fill: no PDF at {path}", file=sys.stderr)
        return 2

    try:
        import pymupdf
    except ImportError:
        print("measure-fill: pymupdf is not installed", file=sys.stderr)
        return 2

    doc = pymupdf.open(path)
    width, height = doc[0].rect.width, doc[0].rect.height
    left, right = 15 * MM, width - 15 * MM
    top, bottom = 14 * MM, height - 18 * MM
    col, gutter = 1.60 * 72, 10
    columns = [(left + i * (col + gutter), left + i * (col + gutter) + col)
               for i in range(8)]
    frame = bottom - top

    pages: list[float] = []
    empties = 0
    for number, page in enumerate(doc, 1):
        words = [w for w in page.get_text("words")
                 if top - 2 < w[1] < bottom + 2 and not w[4].isdigit()]
        fills = []
        for x0, x1 in columns:
            inside = [w for w in words if w[0] >= x0 - 4 and w[2] <= x1 + 4]
            low = max((w[3] for w in inside), default=top)
            fills.append((low - top) / frame * 100)
            if not inside:
                empties += 1
        pages.append(sum(fills) / len(fills))
        if args.verbose:
            print(f"  p{number:>2}  " + " ".join(f"{f:3.0f}" for f in fills)
                  + f"   {pages[-1]:5.1f}%")

    mean = sum(pages) / len(pages)
    worst = min(pages)
    print(f"measure-fill: {len(pages)} pages, mean {mean:.1f}%, worst page {worst:.1f}%, "
          f"{empties} empty column(s)")

    failed = False
    if mean < args.min:
        print(f"  FAIL mean fill {mean:.1f}% is below {args.min:.1f}%", file=sys.stderr)
        failed = True
    if mean > args.max:
        print(f"  FAIL mean fill {mean:.1f}% is above {args.max:.1f}% - over-set, the "
              f"page will look crammed", file=sys.stderr)
        failed = True
    if worst < args.page_min:
        print(f"  FAIL page at {worst:.1f}%, below the {args.page_min:.1f}% floor",
              file=sys.stderr)
        failed = True
    if failed:
        return 1
    print(f"  OK inside {args.min:.0f}-{args.max:.0f}% with no page under "
          f"{args.page_min:.0f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
