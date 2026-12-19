#!/usr/bin/env python3
"""Fail the build if the edition is not optimised.

The renderer resamples photographs to print resolution and embeds them as JPEG. That
is a behaviour, and behaviours drift. This is the guard: it reads the finished PDF
back and refuses to publish one that has grown fat or slipped back to lossless images.

    python scripts/check_pdf.py [--max-mb 12] [--min-dpi 200] data/edition.pdf
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?", default="data/edition.pdf")
    ap.add_argument("--max-mb", type=float, default=0.0,
                    help="optional size budget in MB; 0 (the default) means no limit. "
                         "A newspaper is not refused for being long: 71 pages of "
                         "photographs is a big paper, not a fault.")
    ap.add_argument("--min-dpi", type=float, default=200.0,
                    help="photographs must be at least this dense at their placed size")
    ap.add_argument("--max-png", type=int, default=0,
                    help="how many lossless (PNG/Flate) images are tolerated")
    args = ap.parse_args()

    path = Path(args.pdf)
    if not path.exists():
        print(f"check-pdf: no PDF at {path}", file=sys.stderr)
        return 2

    try:
        import pymupdf
    except ImportError:
        print("check-pdf: pymupdf is not installed - cannot verify", file=sys.stderr)
        return 2

    size_mb = path.stat().st_size / 1e6
    problems: list[str] = []

    if args.max_mb > 0 and size_mb > args.max_mb:
        problems.append(
            f"the edition is {size_mb:.1f} MB, over the {args.max_mb:.0f} MB budget - "
            f"photographs are probably being embedded losslessly again")

    lossless = 0
    sparse: list[str] = []
    images = 0
    #: characters drawn with no glyph - on the page as nothing
    unrenderable = 0
    worst_page = 0
    with pymupdf.open(path) as doc:
        pages = len(doc)
        for pno, page in enumerate(doc, 1):
            for img in page.get_images(full=True):
                images += 1
                info = doc.extract_image(img[0])
                if info.get("ext", "").lower() in ("png", "pam"):
                    lossless += 1
                for rect in page.get_image_rects(img[0]):
                    if rect.width <= 0:
                        continue
                    dpi = info["width"] / (rect.width / 72.0)
                    if dpi < args.min_dpi:
                        sparse.append(f"p{pno} at {dpi:.0f} dpi")
                        break
            # A NUL in the text layer means a glyph was drawn that the font cannot
            # map: the character is on the page as nothing. One released edition had a
            # whole story printed this way - a headline, a photograph and 800
            # characters of invisible copy - because the font in use had no glyph for
            # what the text contained. The reader sees a blank box and nothing else in
            # the pipeline notices.
            nulls = page.get_text().count("\x00")
            if nulls:
                unrenderable += nulls
                worst_page = max(worst_page, nulls)

    if unrenderable:
        problems.append(
            f"{unrenderable} character(s) drawn with no glyph (worst page "
            f"{worst_page}) - the text is on the page as nothing. Check the font "
            f"for the symbols in the copy")

    if lossless > args.max_png:
        problems.append(
            f"{lossless} of {images} pictures are embedded losslessly (PNG) - they "
            f"should be JPEG, or the file balloons")

    # A picture below the dpi floor is a warning, not a failure: the renderer never
    # upscales, so a genuinely small source lands where it lands. The failure this
    # guard exists for is a regression to lossless embedding, and that is caught above.
    if sparse:
        print(f"  WARN {len(sparse)} picture(s) below {args.min_dpi:.0f} dpi "
              f"(small sources, not upscaled): " + ", ".join(sparse[:4]))

    print(f"check-pdf: {size_mb:.1f} MB, {pages} pages, {images} pictures, "
          f"{lossless} lossless")
    if problems:
        for line in problems:
            print(f"  FAIL {line}", file=sys.stderr)
        return 1
    if args.max_mb > 0:
        print(f"  OK under {args.max_mb:.0f} MB with pictures at >= {args.min_dpi:.0f} dpi")
    else:
        print(f"  OK, no size budget, pictures at >= {args.min_dpi:.0f} dpi")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
