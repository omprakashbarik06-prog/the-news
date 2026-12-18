"""Fetch the pictures for articles we already have.

Ingest captures media when it fetches a body. That is right for a fresh article and
useless for a restored database: on CI the database comes back from cache with every
body already fetched, so nothing is new, the capture branch never runs, and the paper
prints blank wells however good the network is.

This walks the articles that have an image URL and no media row and fills the gap. It
is idempotent - a picture already stored is skipped - so it can run on every ingest.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.ingest.fetch import Fetcher
from paperd.ingest.media import MediaStore
from paperd.settings import Settings
from paperd.store.models import Article, Media


@dataclass(slots=True)
class BackfillReport:
    considered: int = 0
    stored: int = 0
    failed: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"considered={self.considered} stored={self.stored} "
                f"failed={self.failed} skipped={self.skipped}")


async def backfill(session: Session, settings: Settings, *, limit: int | None = None,
                   dry_run: bool = False) -> BackfillReport:
    """Store a picture for every article that has one and no local file."""
    report = BackfillReport()

    have = select(Media.article_id).where(Media.article_id.is_not(None))
    query = (
        select(Article)
        .where(Article.image_url.is_not(None))
        .where(Article.image_url != "")
        .where(Article.id.not_in(have))
        .order_by(Article.published_at.desc())
    )
    if limit:
        query = query.limit(limit)

    articles = list(session.execute(query).scalars())
    report.considered = len(articles)
    if dry_run or not articles:
        return report

    async with Fetcher(settings) as fetcher:
        store = MediaStore(settings.media_dir, fetcher, edition_date="backfill")
        for article in articles:
            try:
                records = await store.capture_article(article)
            except Exception as exc:                      # noqa: BLE001
                report.errors.append(f"{article.url}: {type(exc).__name__}: {exc}")
                report.failed += 1
                continue
            if not records:
                report.skipped += 1
                continue
            for record in records:
                session.add(record)
                if record.local_path:
                    report.stored += 1
                else:
                    report.failed += 1
            session.commit()

    return report
