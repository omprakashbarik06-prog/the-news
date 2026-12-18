"""Config loading: YAML -> SourceSpec, plus DB upsert helpers."""

from __future__ import annotations

from pathlib import Path
import json
import re
from typing import Any, Iterable

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.contracts import SourceSpec
from paperd.store.models import Source
from paperd.settings import Settings, settings as default_settings

REQUIRES_URL = {"rss", "substack", "bing", "opml", "authed_web"}


def _authority(merged: dict[str, Any]) -> float:
    """Editorial authority on the 0..1 scale the score expects.

    Accepts the document's ``authority: 0.90`` or our older ``weight: 1.5`` and
    normalises the latter, so both config shapes work and nothing silently
    becomes a 0.9-vs-1.5 comparison bug.
    """
    if merged.get("authority") is not None:
        return max(0.0, min(1.0, float(merged["authority"])))
    weight = float(merged.get("weight", 1.0))
    return max(0.0, min(1.0, round(weight / 1.6, 3)))


def load_fallbacks(settings: Settings | None = None) -> dict[str, str]:
    """source key -> the source that covers it when its host is unreachable.

    Declared in config/sources.yaml under a top-level ``fallbacks:`` map. It turns
    "42 sources failed" into "42 hosts are unreachable and all 42 are covered by
    an aggregator that answers", which is the only actionable version of that
    number on a restricted network.
    """
    cfg = settings or default_settings
    document = _read_yaml(cfg.sources_file)
    mapping = document.get("fallbacks") or {}
    return {str(k): str(v) for k, v in mapping.items() if v}


def load_suppression(settings: Settings | None = None) -> list[str]:
    """Read config/suppression.txt: one domain or URL fragment per line."""
    cfg = settings or default_settings
    path = cfg.suppression_file
    if not path.exists():
        return []
    entries: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            entries.append(line.lower())
    return entries


def is_suppressed(url: str, entries: list[str]) -> str | None:
    """Return the matching suppression entry, or None."""
    lowered = (url or "").lower()
    for entry in entries:
        if entry in lowered:
            return entry
    return None


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def load_source_specs(
    settings: Settings | None = None,
    *,
    include_disabled: bool = False,
    keys: Iterable[str] | None = None,
    files: list[Path] | None = None,
) -> list[SourceSpec]:
    """Load every configured source, newest config wins on duplicate keys."""
    cfg = settings or default_settings
    paths = files or [cfg.sources_file, cfg.newsletters_file]
    wanted = set(keys) if keys else None

    specs: dict[str, SourceSpec] = {}
    for path in paths:
        document = _read_yaml(path)
        defaults = document.get("defaults") or {}
        for entry in document.get("sources") or []:
            merged = {**defaults, **entry}
            key = str(merged.get("key") or "").strip()
            if not key:
                continue
            kind = str(merged.get("kind") or "rss")
            url = merged.get("url")
            options = merged.get("options") or {}
            needs_url = kind in REQUIRES_URL or (kind == "google_news" and not (url or options))
            if needs_url and not url:
                # Unconfigured source (feed URL not verified yet): keep it visible
                # in `sources list` but never try to fetch it.
                merged["enabled"] = False
                merged.setdefault("notes", "feed URL not set - fill it in and run `paperd sources verify`")
            spec = SourceSpec(
                key=key,
                name=str(merged.get("name") or key),
                kind=kind,  # type: ignore[arg-type]
                url=str(url) if url else None,
                publisher=merged.get("publisher"),
                # The spec's config shape is `desks: [national, opinion]`; the
                # first entry is the ingest-time prior, the full list is kept for
                # the editorial stage to allocate across desks.
                section=merged.get("section")
                or ((merged.get("desks") or [None])[0] if merged.get("desks") else None),
                language=str(merged.get("language") or "en"),
                enabled=bool(merged.get("enabled", True)),
                weight=float(merged.get("weight", 1.0)),
                preserve_body=bool(merged.get("preserve_body", kind == "substack")),
                rights=str(merged.get("rights") or defaults.get("rights") or "excerpt"),
                lane=str(merged.get("lane") or defaults.get("lane") or "aggregator"),
                deferred=bool(merged.get("deferred", False)),
                authority=_authority(merged),
                notes=merged.get("notes"),
                options=options,
            )
            if not spec.enabled and not include_disabled:
                continue
            if wanted is not None and spec.key not in wanted:
                continue
            specs[spec.key] = spec

    return sorted(specs.values(), key=lambda s: (-s.weight, s.key))


def upsert_sources(session: Session, specs: Iterable[SourceSpec]) -> dict[str, Source]:
    """Insert-or-update Source rows; returns key -> row."""
    rows: dict[str, Source] = {}
    existing = {row.key: row for row in session.scalars(select(Source)).all()}

    for spec in specs:
        row = existing.get(spec.key)
        if row is None:
            row = Source(key=spec.key)
            session.add(row)
        row.name = spec.name
        row.kind = spec.kind
        row.url = spec.url
        row.publisher = spec.publisher
        row.section = spec.section
        row.language = spec.language
        row.enabled = spec.enabled
        row.weight = spec.weight
        row.preserve_body = spec.preserve_body
        row.rights = spec.rights
        row.lane = spec.lane
        row.options = {**(row.options or {}), "deferred": spec.deferred}
        row.authority = spec.authority
        row.notes = spec.notes
        row.options = spec.options or {}
        rows[spec.key] = row

    session.flush()
    return rows


def source_specs_from_db(session: Session, keys: Iterable[str] | None = None) -> list[SourceSpec]:
    """Sources as stored (used when config files are not present, e.g. in CI)."""
    query = select(Source).where(Source.enabled.is_(True))
    if keys:
        query = query.where(Source.key.in_(list(keys)))
    return [
        SourceSpec(
            key=row.key,
            name=row.name,
            kind=row.kind,  # type: ignore[arg-type]
            url=row.url,
            publisher=row.publisher,
            section=row.section,
            language=row.language,
            enabled=row.enabled,
            weight=row.weight,
            preserve_body=row.preserve_body,
            rights=row.rights,
            lane=row.lane,
            authority=row.authority,
            notes=row.notes,
            options=row.options or {},
        )
        for row in session.scalars(query.order_by(Source.weight.desc(), Source.key)).all()
    ]


FEED_CANDIDATES = ("/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml")


def feed_candidates(homepage: str) -> list[str]:
    """Likely feed URLs for a publication homepage, best first.

    Substack, Ghost, beehiiv and WordPress all answer ``/feed`` or ``/rss``; the
    rest are common fallbacks. Order matters: the first one that parses wins.
    """
    base = homepage.rstrip("/")
    if base.endswith((".xml", ".rss")) or "/feed" in base:
        return [base]
    return [base + suffix for suffix in FEED_CANDIDATES]


def _yaml_scalar(value: str) -> str:
    """Quote only when YAML needs it, so the generated config stays readable."""
    text = str(value)
    needs_quote = (
        not text
        or text != text.strip()
        or any(ch in text for ch in ':#{}[],&*?|<>%@`\'"')
        or text.lower() in {"true", "false", "null", "yes", "no", "on", "off", "~"}
        or re.fullmatch(r"[-+]?[0-9.]+", text) is not None
    )
    return json.dumps(text) if needs_quote else text


def append_source_block(path: Path, entry: dict[str, Any], comment: str = "") -> None:
    """Append one source to a YAML config file as text.

    Deliberately text-append rather than ``yaml.safe_dump`` of the whole file:
    that would reflow every comment an editor wrote in config/newsletters.yaml.
    """
    lines = ["", f"  # added by `paperd sources add`{f' - {comment}' if comment else ''}",
             f"  - key: {entry['key']}",
             f"    name: {_yaml_scalar(entry['name'])}",
             f"    kind: {entry['kind']}",
             f"    url: {entry['url']}"]
    for field in ("publisher", "section", "rights", "lane", "language", "weight", "notes"):
        if entry.get(field) not in (None, ""):
            value = entry[field]
            lines.append(
                f"    {field}: {_yaml_scalar(value) if isinstance(value, str) else value}"
            )
    lines.append(f"    enabled: {str(bool(entry.get('enabled', True))).lower()}")
    path.write_text(path.read_text(encoding="utf-8").rstrip() + "\n" + "\n".join(lines) + "\n",
                    encoding="utf-8")
