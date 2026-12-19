"""One place that decides how big a picture is.

The packer reserved a picture's height assuming a 3:2 frame while the renderer drew it
at the file's real shape. A portrait photograph therefore drew 25 percent taller than
the space reserved for it, and everything below was placed too high - measured on a
released edition, 26 of 111 boxes had a picture taller than its slot.

Both stages call this now, so there is one answer.
"""

from __future__ import annotations

from pathlib import Path

#: A picture is cropped to this band. Narrower is a portrait that cannot fill a column;
#: wider is a banner, not a photograph.
MIN_ASPECT = 1.2
MAX_ASPECT = 2.4
#: What we assume when the file cannot be read. Only a fallback: it must never be the
#: value used for a picture we can actually measure.
DEFAULT_ASPECT = 1.5


def photo_aspect(path: str) -> float:
    """Width over height, clamped to the band we print."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            if im.height:
                return min(MAX_ASPECT, max(MIN_ASPECT, im.width / im.height))
    except Exception:
        pass
    return DEFAULT_ASPECT


def picture_height_in(path: str, width_in: float, max_height_in: float) -> float:
    """The height a picture takes in a slot `width_in` wide, capped by the room.

    The cap matters: the renderer crops to whatever this returns, so a capped picture
    is cropped to fill its slot rather than drawn at its natural height over the story
    below it.
    """
    return min(width_in / photo_aspect(path), max_height_in)
