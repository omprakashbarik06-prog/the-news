"""Stage 1b - the expensive body pass, as its own command.

``paperd ingest`` is the cheap pass: every source, headline, dek, timestamp,
canonical URL, no article pages. ``paperd bodies`` is the expensive pass: it
walks the stories already stored with ``body_status="deferred"`` and fetches the
article page for each.

Why two commands rather than one:

* a publisher that blocks or slows us degrades this stage only - the day's
  candidate list is already on disk;
* re-running it after a fix costs no feed traffic;
* the cheap pass stays inside seconds, so the 04:30 run never waits on 1,500
  page fetches before it can decide anything;
* it is the seam the editorial stage sits behind: you can fetch bodies for the
  survivors of a filter instead of for every candidate.

Rights are respected here: a source with ``rights: headline_link`` is never
fetched, because its body is not ours to store.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.contracts import ExtractedBody
from paperd.ingest.fetch import FetchError, Fetcher
from paperd.ingest.media import MediaStore
from paperd.normalize.extract import extract_from_page
from paperd.settings import Settings, settings as default_settings
from paperd.store.models import Article, RejectedItem, Source

log = logging.getLogger(__name__)

MIN_USABLE_WORDS = 120
#: Save progress in batches. A run that commits once at the end loses everything
#: if it is killed - which is exactly what happened to the first attempt.
DEFAULT_BATCH_SIZE = 100


@dataclass(slots=True)
class BodiesReport:
    attempted: int = 0
    fetched: int = 0
    unavailable: int = 0
    skipped_rights: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"attempted={self.attempted} fetched={self.fetched} "
            f"unavailable={self.unavailable} rights_skipped={self.skipped_rights}"
        )


class BodyFetcher:
    def __init__(
        self,
        session: Session,
        *,
        fetcher: Fetcher | None = None,
        settings: Settings | None = None,
        dry_run: bool = False,
        fetch_media: bool | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        per_article_timeout: float | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or default_settings
        self.fetcher = fetcher
        self.dry_run = dry_run
        self.fetch_media = self.settings.fetch_media if fetch_media is None else fetch_media
        self.batch_size = max(1, batch_size)
        # A host that accepts the connection and then goes quiet must not hold a
        # whole batch open; the fetch layer retries, so cap the whole attempt.
        self.per_article_timeout = (
            self.settings.body_timeout if per_article_timeout is None else per_article_timeout
        )

    def pending(
        self,
        *,
        since: dt.datetime | None = None,
        limit: int | None = None,
        sections: list[str] | None = None,
        source_keys: list[str] | None = None,
        min_words: int = 0,
    ) -> list[Article]:
        query = (
            select(Article)
            .where(Article.body_status == "deferred")
            .order_by(Article.published_at.desc().nullslast(), Article.id.desc())
        )
        if since is not None:
            query = query.where(Article.published_at >= since)
        if sections:
            query = query.where(Article.section.in_(sections))
        if source_keys:
            query = query.join(Source, Article.source_id == Source.id).where(Source.key.in_(source_keys))
        if limit:
            query = query.limit(limit)
        return list(self.session.scalars(query).all())

    async def run(
        self,
        *,
        since: dt.datetime | None = None,
        limit: int | None = None,
        sections: list[str] | None = None,
        source_keys: list[str] | None = None,
    ) -> BodiesReport:
        report = BodiesReport()
        articles = self.pending(since=since, limit=limit, sections=sections, source_keys=source_keys)
        if not articles:
            return report

        owns_fetcher = self.fetcher is None
        fetcher = self.fetcher or Fetcher(self.settings)
        self.fetcher = fetcher
        semaphore = asyncio.Semaphore(max(1, self.settings.concurrency))
        sources = {row.id: row for row in self.session.scalars(select(Source)).all()}

        async def one(article: Article) -> None:
            source = sources.get(article.source_id)
            if source is not None and source.rights == "headline_link":
                article.body_status = "skipped"
                report.skipped_rights += 1
                return
            if not article.url.startswith("http"):
                article.body_status = "unavailable"
                report.unavailable += 1
                return
            if article.url_status == "unresolved":
                # A Google News stub: the publisher URL was never recovered, so
                # the body is not obtainable. Fetching the stub costs a 600 KB JS
                # shell and yields nothing, so do not spend a request on it.
                article.body_status = "unavailable"
                report.unavailable += 1
                self._record_rejection(article, "url_unresolved", article.url)
                return
            report.attempted += 1
            async with semaphore:
                try:
                    page = await asyncio.wait_for(
                        fetcher.get(article.url, max_bytes=self.settings.body_max_bytes),
                        timeout=self.per_article_timeout,
                    )
                except asyncio.TimeoutError:
                    article.body_status = "unavailable"
                    report.unavailable += 1
                    report.errors.append(f"{article.url}: timed out after {self.per_article_timeout}s")
                    self._record_rejection(article, "body_timeout", str(self.per_article_timeout))
                    return
                except FetchError as exc:
                    article.body_status = "unavailable"
                    report.unavailable += 1
                    report.errors.append(f"{article.url}: {exc}")
                    self._record_rejection(article, "body_unavailable", str(exc))
                    return
            body: ExtractedBody = extract_from_page(page.text, article.url)
            if body.text and body.word_count >= MIN_USABLE_WORDS:
                article.body_text = body.text
                article.body_html = page.text
                article.word_count = body.word_count
                article.char_count = body.char_count
                article.body_status = "fetched"
                article.extraction = body.method
                article.image_url = body.image_url or article.image_url
                article.author = article.author or body.author
                if self.fetch_media and (article.image_url or article.body_html):
                    store = MediaStore(
                        self.settings.media_dir,
                        fetcher,
                        edition_date=str(article.edition_date or "current"),
                    )
                    for record in await store.capture_article(
                        article,
                        caption=body.image_caption,
                        credit=body.image_credit,
                        licence="personal" if article.personal_use else None,
                    ):
                        self.session.add(record)
                report.fetched += 1
            else:
                article.body_status = "unavailable"
                report.unavailable += 1
                self._record_rejection(article, "body_too_short", f"{body.word_count} words")

        try:
            total = len(articles)
            for start in range(0, total, self.batch_size):
                batch = articles[start : start + self.batch_size]
                await asyncio.gather(*(one(article) for article in batch))
                if not self.dry_run:
                    # Commit per batch: a killed run keeps everything it finished.
                    self.session.commit()
                log.info(
                    "bodies %d/%d  fetched=%d unavailable=%d rights_skipped=%d",
                    min(start + self.batch_size, total),
                    total,
                    report.fetched,
                    report.unavailable,
                    report.skipped_rights,
                )
        finally:
            if owns_fetcher:
                await fetcher.aclose()
        return report

    def _record_rejection(self, article: Article, reason: str, detail: str = "") -> None:
        if self.dry_run:
            return
        self.session.add(
            RejectedItem(
                source_id=article.source_id,
                url=article.url,
                title=article.title,
                reason=reason,
                detail=detail[:500],
            )
        )
