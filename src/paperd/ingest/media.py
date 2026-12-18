"""Media handling: download every image at ingest, serve it locally.

Why not hotlink: publisher CDNs move, signed URLs expire, and a broken image in
a printed PDF is a printing error. So each asset is fetched once, stored under
``data/media/<edition>/``, measured, and referenced locally from ``body_html``.

What a newspaper needs that a scraper usually forgets:

* ``credit`` - an uncredited photo cannot run (agency rules require a captioned
  credit, and The Hindu labels file photos explicitly);
* ``licence`` - agency images carry terms, so the composer may have to substitute
  a house graphic;
* ``width``/``height`` - the 800 px floor and the 1.2-2.4 aspect gate are decided
  on real pixels, not on a claim in a meta tag;
* ``is_chart`` - charts and tables from newsletters are worth preserving at high
  resolution, and must not be cropped like a photo.

Tracking pixels are skipped: 1x1 gifs and sub-2 KB responses are analytics, not
pictures.
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path

from urllib.parse import urljoin

from paperd.ingest.fetch import FetchError, Fetcher
from paperd.store.models import Article, Media

log = logging.getLogger(__name__)

MIN_BYTES = 2_000
#: An article page can carry dozens of <img> tags; the first few are the story.
MAX_INLINE_IMAGES = 8
MIN_PIXELS = 3
IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc\s*=\s*["\'])([^"\']+)(["\'])', re.IGNORECASE)
CHART_HINTS = ("chart", "graph", "infographic", "figure", "data-", "table")

#: Analytics beacons and ad pixels are not pictures. Fetching them would also be
#: a privacy-hostile request we have no reason to make.
TRACKER_HOSTS = (
    "scorecardresearch.com",
    "doubleclick.net",
    "googletagmanager.com",
    "google-analytics.com",
    "facebook.com/tr",
    "quantserve.com",
    "outbrain.com",
    "taboola.com",
    "newrelic.com",
    "segment.io",
    "mixpanel.com",
)


@dataclass(slots=True)
class StoredAsset:
    url: str
    local_path: str | None
    content_type: str | None = None
    width: int | None = None
    height: int | None = None
    size: int | None = None
    status: str = "stored"


def _dimensions(data: bytes) -> tuple[int | None, int | None]:
    """Read pixel dimensions without keeping the decoded image in memory."""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            return int(image.width), int(image.height)
    except Exception:  # noqa: BLE001 - a broken image is not a crash
        return None, None


def _guess_type(url: str, data: bytes) -> str:
    head = data[:16]
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and b"WEBP" in head:
        return "image/webp"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head.lstrip()[:5] in (b"<?xml", b"<svg "):
        return "image/svg+xml"
    return mimetypes.guess_type(url)[0] or "application/octet-stream"


def _extension(content_type: str, url: str) -> str:
    mapping = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/svg+xml": ".svg",
    }
    return mapping.get(content_type) or (Path(url.split("?")[0]).suffix or ".bin")


class MediaStore:
    """Downloads, measures and records assets for one edition."""

    def __init__(
        self,
        root: str | Path,
        fetcher: Fetcher,
        *,
        edition_date: str | None = None,
        max_bytes: int = 12_000_000,
    ) -> None:
        self.root = Path(root)
        self.edition_date = edition_date or "current"
        self.directory = self.root / self.edition_date
        self.fetcher = fetcher
        self.max_bytes = max_bytes

    async def store(self, url: str, *, caption: str | None = None, credit: str | None = None,
                    licence: str | None = None) -> StoredAsset:
        if not url.startswith("http"):
            return StoredAsset(url=url, local_path=None, status="skipped")
        lowered = url.lower()
        if any(host in lowered for host in TRACKER_HOSTS):
            return StoredAsset(url=url, local_path=None, status="skipped")
        # the publisher's own social card is on every article: do not spend a request
        # on it, and never let it stand in for a photograph
        if MediaStore.is_generic(url):
            return StoredAsset(url=url, local_path=None, status="skipped")
        try:
            response = await self.fetcher.get(url, max_bytes=self.max_bytes)
        except FetchError as exc:
            log.debug("media fetch failed %s: %s", url, exc)
            return StoredAsset(url=url, local_path=None, status="failed")

        data = response.content or response.text.encode()
        if len(data) < MIN_BYTES:
            return StoredAsset(url=url, local_path=None, size=len(data), status="skipped")

        content_type = _guess_type(url, data)
        if not content_type.startswith("image/"):
            return StoredAsset(url=url, local_path=None, content_type=content_type, status="skipped")

        width, height = _dimensions(data)
        if width is not None and height is not None and (width < MIN_PIXELS or height < MIN_PIXELS):
            return StoredAsset(url=url, local_path=None, width=width, height=height, status="skipped")

        self.directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(data).hexdigest()[:24]
        filename = f"{digest}{_extension(content_type, url)}"
        target = self.directory / filename
        if not target.exists():
            target.write_bytes(data)

        return StoredAsset(
            url=url,
            local_path=str(target.relative_to(self.root.parent)),
            content_type=content_type,
            width=width,
            height=height,
            size=len(data),
        )

    async def capture_article(
        self,
        article: Article,
        *,
        caption: str | None = None,
        credit: str | None = None,
        licence: str | None = None,
    ) -> list[Media]:
        """Download the lead image plus every inline image, and localise the HTML."""
        # A picture with no credit cannot run, and most publishers do not state one in
        # the markup. The publication that served it is the honest answer, and it is
        # what a paper prints for a staff photograph.
        if not credit:
            source = getattr(article, "source", None)
            name = getattr(source, "name", None) if source is not None else None
            credit = f"Photo: {name}" if name else None

        records: list[Media] = []
        seen: set[str] = set()

        if article.image_url:
            asset = await self.store(
                article.image_url, caption=caption, credit=credit, licence=licence
            )
            seen.add(article.image_url)
            records.append(self._record(article, asset, caption, credit, licence, is_chart=False))

        if article.body_html:
            inline = 0
            for match in IMG_SRC_RE.finditer(article.body_html):
                # Publisher HTML mixes absolute, protocol-relative and
                # root-relative srcs; resolve them against the article URL or the
                # asset silently never loads.
                src = urljoin(article.url, match.group(2).strip())
                if src in seen or src.startswith("data:"):
                    continue
                if inline >= MAX_INLINE_IMAGES:
                    break
                seen.add(src)
                inline += 1
                is_chart = any(hint in src.lower() for hint in CHART_HINTS)
                asset = await self.store(src, licence=licence)
                records.append(self._record(article, asset, None, credit, licence, is_chart=is_chart))

            for record in records:
                if record.local_path:
                    article.body_html = article.body_html.replace(
                        record.orig_url, f"/media/{Path(record.local_path).name}"
                    )
        return records

    @staticmethod
    def _record(
        article: Article,
        asset: StoredAsset,
        caption: str | None,
        credit: str | None,
        licence: str | None,
        *,
        is_chart: bool,
    ) -> Media:
        return Media(
            article_id=article.id,
            orig_url=asset.url,
            local_path=asset.local_path,
            content_type=asset.content_type,
            width=asset.width,
            height=asset.height,
            bytes=asset.size,
            caption=caption,
            credit=credit,
            licence=licence,
            is_chart=is_chart,
            status=asset.status,
        )

    #: A publisher's own social card or logo appears on every article. Printing it is
    #: worse than printing nothing, so these never enter the manifest.
    GENERIC = ("og-image", "og_image", "social", "default-share", "share-image",
               "placeholder", "logo", "sprite", "favicon", "avatar", "brand")

    @classmethod
    def is_generic(cls, url: str) -> bool:
        lowered = url.lower()
        return any(token in lowered for token in cls.GENERIC)

    @staticmethod
    def placeable(media: Media, *, min_width: int = 800, min_ratio: float = 1.2,
                  max_ratio: float = 2.4) -> bool:
        """The placement gate: lead images only, and only when they are usable.

        An image without a credit is not usable in a newspaper, so it fails here
        rather than at the composer.
        """
        if media.status != "stored" or not media.local_path:
            return False
        if not media.credit:
            return False
        if MediaStore.is_generic(media.orig_url or ""):
            return False
        if media.is_chart:
            return True
        if not media.width or not media.height or media.width < min_width:
            return False
        ratio = media.width / media.height
        return min_ratio <= ratio <= max_ratio
