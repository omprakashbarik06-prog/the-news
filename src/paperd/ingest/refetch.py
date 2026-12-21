"""Re-fetch the bodies an older build cut short.

The extractor used to cap every JSON-LD article at 1,000 characters. It was fixed -
``_text(body, limit=None)`` - but the rows it produced were never replaced, so 44 per
cent of the corpus still holds about 154 words of a story that ran to 900.

This is the repair, not the fix. It finds the rows that carry the scar and fetches them
again:

  char_count = 1000        the exact figure the old cap produced. Not "about 1000" and
                           not "short" - a story that genuinely ends at 1,000 characters
                           is a coincidence, and re-fetching it costs one request and
                           changes nothing.

It uses the same fetcher as the ingest, so robots.txt, pacing and the browser
user-agent fallback all apply. A body that comes back no longer is left alone.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from paperd.ingest.fetch import FetchError, Fetcher
from paperd.normalize.extract import extract_from_page
from paperd.store.models import Article

log = logging.getLogger("paperd.ingest.refetch")

#: The character count the old cap produced. This is the signature of a truncated row.
TRUNCATED_CHARS = 1000

#: A re-fetched body must beat the old one by more than this to be written. Re-fetching
#: a page that genuinely ends at 1,000 characters must not churn the row.
MIN_GAIN_CHARS = 200


class RefetchReport:
    def __init__(self) -> None:
        self.found = 0
        self.attempted = 0
        self.improved = 0
        self.unchanged = 0
        self.failed = 0
        self.words_recovered = 0

    def summary(self) -> str:
        return (f"truncated={self.found} tried={self.attempted} "
                f"improved={self.improved} unchanged={self.unchanged} "
                f"failed={self.failed} words-recovered={self.words_recovered}")


def find_truncated(session, *, edition_date=None, limit: int | None = None) -> list[Article]:
    """Articles whose body carries the exact signature of the old cap."""
    query = (select(Article)
             .where(Article.char_count == TRUNCATED_CHARS)
             .where(Article.body_status == "fetched")
             .order_by(Article.id))
    if edition_date is not None:
        query = query.where(Article.edition_date == edition_date)
    if limit:
        query = query.limit(limit)
    return list(session.execute(query).scalars())


async def refetch(session, *, edition_date=None, limit: int | None = None,
                  dry_run: bool = False, fetcher: Fetcher | None = None) -> RefetchReport:
    from paperd.settings import settings

    report = RefetchReport()
    rows = find_truncated(session, edition_date=edition_date, limit=limit)
    report.found = len(rows)
    if dry_run or not rows:
        return report

    owns = fetcher is None
    fetcher = fetcher or Fetcher(settings)
    try:
        for article in rows:
            report.attempted += 1
            try:
                page = await fetcher.get(article.url, max_bytes=settings.body_max_bytes)
            except FetchError as exc:
                report.failed += 1
                log.debug("refetch failed %s: %s", article.url, exc)
                continue
            except Exception as exc:                     # noqa: BLE001 - one URL only
                report.failed += 1
                log.debug("refetch failed %s: %s", article.url, exc)
                continue

            body = extract_from_page(page.text, article.url)
            old_chars = int(article.char_count or 0)
            if not body.text or len(body.text) < old_chars + MIN_GAIN_CHARS:
                report.unchanged += 1
                continue

            report.words_recovered += max(0, body.word_count - int(article.word_count or 0))
            article.body_text = body.text
            article.body_html = page.text
            article.word_count = body.word_count
            article.char_count = body.char_count
            article.extraction = body.method
            report.improved += 1
            session.commit()
    finally:
        if owns:
            await fetcher.aclose()
    return report
