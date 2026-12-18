"""OPML import - how Feedly, Inoreader, NewsBlur and Ground News lists get in.

Rather than re-implement each aggregator's API (Feedly needs OAuth and Inoreader
a paid tier for some endpoints), the ingest accepts the standard OPML export
every one of them produces. Import once, and the feeds live in the database as
ordinary RSS sources with their aggregator recorded in ``options``.

Ground News has no public feed API; its saved lists export to OPML too, so the
same path covers it.
"""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree as ET

from paperd.contracts import SourceSpec


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:80] or "feed"


def parse_opml(path: str | Path, aggregator: str | None = None) -> list[SourceSpec]:
    """Return one SourceSpec per ``<outline xmlUrl=...>`` in the OPML file."""
    tree = ET.parse(str(path))
    root = tree.getroot()

    specs: list[SourceSpec] = []
    seen: set[str] = set()
    for outline in root.iter("outline"):
        url = outline.get("xmlUrl") or outline.get("xmlurl")
        if not url:
            continue
        title = outline.get("title") or outline.get("text") or url
        key = _slug(title)
        if key in seen:
            key = f"{key}-{len(seen)}"
        seen.add(key)
        specs.append(
            SourceSpec(
                key=key,
                name=title,
                kind="rss",
                url=url,
                publisher=title,
                language=(outline.get("language") or "en")[:16],
                notes=f"imported from OPML{f' ({aggregator})' if aggregator else ''}",
                options={"aggregator": aggregator, "html_url": outline.get("htmlUrl")},
            )
        )
    return specs
