"""Font registration, with an honest fallback chain.

Neither paper's family is licensable here - Publico and WEA are both commercial -
so each role resolves to the first available file in its chain and records which one
it actually used, so a licensed build can drop the real face in without touching the
renderer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

NOTO = "/usr/share/fonts/truetype/noto"
LIBERATION = "/usr/share/fonts/truetype/liberation"
#: fonts we ship, so a checkout renders the same everywhere
VENDORED = str(Path(__file__).with_name("fonts"))

#: role -> candidate (font name, file) in preference order. The last entry of each
#: chain is a built-in base-14 face, so registration can never fail outright.
# The vendored copy always wins. A system face is the fallback, never the first
# choice: the body used to be read from /usr/share/fonts, so a CI runner without that
# exact font set the same copy in different type and laid the page out differently -
# the whole edition, not just a test, depended on which machine built it.
CHAINS: dict[str, list[tuple[str, str | None]]] = {
    "serif_body": [("NotoSerif", f"{VENDORED}/NotoSerif-Regular.ttf"),
                   ("NotoSerif", f"{NOTO}/NotoSerif-Regular.ttf"),
                   ("LiberationSerif", f"{LIBERATION}/LiberationSerif-Regular.ttf"),
                   ("Times-Roman", None)],
    "serif_bold": [("NotoSerif-Bold", f"{VENDORED}/NotoSerif-Bold.ttf"),
                   ("NotoSerif-Bold", f"{NOTO}/NotoSerif-Bold.ttf"),
                   ("LiberationSerif-Bold", f"{LIBERATION}/LiberationSerif-Bold.ttf"),
                   ("Times-Bold", None)],
    "serif_italic": [("NotoSerif-Italic", f"{VENDORED}/NotoSerif-Italic.ttf"),
                     ("NotoSerif-Italic", f"{NOTO}/NotoSerif-Italic.ttf"),
                     ("LiberationSerif-Italic", f"{LIBERATION}/LiberationSerif-Italic.ttf"),
                     ("Times-Italic", None)],
    # Publico Headline / WEA New Display. Playfair is the intended stand-in but is
    # not installed here, so the chain falls through to a bold text serif.
    "display": [("Playfair", "/usr/share/fonts/truetype/playfair/PlayfairDisplay-Bold.ttf"),
                ("NotoSerif-Bold", f"{VENDORED}/NotoSerif-Bold.ttf"),
                ("NotoSerif-Bold", f"{NOTO}/NotoSerif-Bold.ttf"),
                ("Times-Bold", None)],
    "sans_label": [("NotoSans", f"{VENDORED}/NotoSans-Regular.ttf"),
                   ("NotoSans", f"{NOTO}/NotoSans-Regular.ttf"),
                   ("LiberationSans", f"{LIBERATION}/LiberationSans-Regular.ttf"),
                   ("Helvetica", None)],
    "sans_bold": [("NotoSans-Bold", f"{VENDORED}/NotoSans-Bold.ttf"),
                  ("NotoSans-Bold", f"{NOTO}/NotoSans-Bold.ttf"),
                  ("LiberationSans-Bold", f"{LIBERATION}/LiberationSans-Bold.ttf"),
                  ("Helvetica-Bold", None)],
    # The masthead: a custom blackletter, as The New York Times has set its nameplate
    # since 1851, closest commercially to Engravers' Old English BT.
    #
    # UnifrakturMaguntia is the chosen face: a lighter OFL blackletter, which suits a
    # paper whose brief is austere. Engravers' Old English BT follows in the chain
    # because it is Bitstream/Monotype's and cannot ship here - if it is ever
    # licensed, moving its three entries above UnifrakturMaguntia is the whole change.
    # Pirata One stays as a heavier fallback.
    "masthead": [("UnifrakturMaguntia", f"{VENDORED}/UnifrakturMaguntia-Book.ttf"),
                 ("EngraversOldEnglishBT", f"{VENDORED}/EngraversOldEnglishBT-Regular.ttf"),
                 ("EngraversOldEnglishBT", f"{VENDORED}/EngraversOldEnglishBT.ttf"),
                 ("EngraversOldEnglishBT", f"{VENDORED}/EngraversOldEnglishBT-Regular.otf"),
                 ("PirataOne", f"{VENDORED}/PirataOne-Regular.ttf"),
                 ("UnifrakturMaguntia", f"{VENDORED}/UnifrakturMaguntia-Book.ttf"),
                 ("NotoSerif-Bold", f"{NOTO}/NotoSerif-Bold.ttf"),
                 ("Times-Bold", None)],
}


@dataclass(slots=True)
class Resolved:
    role: str
    name: str
    file: str | None
    fallback: bool


def register_all() -> dict[str, Resolved]:
    """Register every role's font. Idempotent, and never raises."""
    out: dict[str, Resolved] = {}
    for role, chain in CHAINS.items():
        chosen = None
        for index, (name, path) in enumerate(chain):
            if path is None:
                chosen = Resolved(role, name, None, fallback=index > 0)
                break
            if not os.path.exists(path):
                continue
            if name not in pdfmetrics.getRegisteredFontNames():
                try:
                    # TTFont handles .otf with CFF outlines too, which is how
                    # Engravers' Old English BT is usually sold
                    pdfmetrics.registerFont(TTFont(name, path))
                except Exception:            # a broken file must not stop the build
                    continue
            chosen = Resolved(role, name, path, fallback=index > 0)
            break
        out[role] = chosen or Resolved(role, "Times-Roman", None, fallback=True)
    return out


def fallback_report(resolved: dict[str, Resolved]) -> list[str]:
    """Which roles are not running the face the design asked for."""
    return [f"{role} -> {r.name}" for role, r in resolved.items() if r.fallback]


#: What to print when the font in use has no glyph for a character. A newspaper sets
#: "Rs 5 crore", not a blank. Anything not listed here and not in the font is dropped.
REPLACEMENTS = {
    "\u20b9": "Rs ",      # rupee sign - absent from Liberation, present in Noto
    "\u2014": " - ",      # em dash
    "\u2013": "-",        # en dash
    "\u2018": "'", "\u2019": "'",
    "\u201c": '"', "\u201d": '"',
    "\u2026": "...",
    "\u00a0": " ",
    "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
    "\u2022": "-",
}

_COVERAGE: dict[str, set[int]] = {}


def covered(name: str, path: str | None) -> set[int]:
    """The codepoints this font can actually draw. Empty means 'assume everything'."""
    if name in _COVERAGE:
        return _COVERAGE[name]
    points: set[int] = set()
    if path:
        try:
            from fontTools.ttLib import TTFont as _TTFont

            with _TTFont(path, fontNumber=0) as face:
                for table in face["cmap"].tables:
                    points.update(table.cmap.keys())
        except Exception:
            points = set()
    _COVERAGE[name] = points
    return points


def sanitise(text: str, name: str, path: str | None) -> str:
    """Make `text` printable in this font.

    A character the font cannot draw is drawn as nothing: the reader gets a blank
    where a word should be, and the pipeline reports success. One released edition
    carried 4,138 such characters - a whole story printed as white space, with a
    headline, a photograph and stray digits where the copy should have been.
    """
    if not text:
        return text
    points = covered(name, path)
    if not points:                      # unknown coverage: replace the usual offenders
        for bad, good in REPLACEMENTS.items():
            text = text.replace(bad, good)
        return text
    out: list[str] = []
    for ch in text:
        if ord(ch) in points:
            out.append(ch)
        else:
            out.append(REPLACEMENTS.get(ch, ""))
    return "".join(out)
