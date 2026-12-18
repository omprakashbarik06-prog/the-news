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
CHAINS: dict[str, list[tuple[str, str | None]]] = {
    "serif_body": [("NotoSerif", f"{NOTO}/NotoSerif-Regular.ttf"),
                   ("LiberationSerif", f"{LIBERATION}/LiberationSerif-Regular.ttf"),
                   ("Times-Roman", None)],
    "serif_bold": [("NotoSerif-Bold", f"{NOTO}/NotoSerif-Bold.ttf"),
                   ("LiberationSerif-Bold", f"{LIBERATION}/LiberationSerif-Bold.ttf"),
                   ("Times-Bold", None)],
    "serif_italic": [("NotoSerif-Italic", f"{NOTO}/NotoSerif-Italic.ttf"),
                     ("LiberationSerif-Italic", f"{LIBERATION}/LiberationSerif-Italic.ttf"),
                     ("Times-Italic", None)],
    # Publico Headline / WEA New Display. Playfair is the intended stand-in but is
    # not installed here, so the chain falls through to a bold text serif.
    "display": [("Playfair", "/usr/share/fonts/truetype/playfair/PlayfairDisplay-Bold.ttf"),
                ("NotoSerif-Bold", f"{NOTO}/NotoSerif-Bold.ttf"),
                ("Times-Bold", None)],
    "sans_label": [("NotoSans", f"{NOTO}/NotoSans-Regular.ttf"),
                   ("LiberationSans", f"{LIBERATION}/LiberationSans-Regular.ttf"),
                   ("Helvetica", None)],
    "sans_bold": [("NotoSans-Bold", f"{NOTO}/NotoSans-Bold.ttf"),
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
