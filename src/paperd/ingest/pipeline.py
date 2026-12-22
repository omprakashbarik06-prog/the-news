"""The ingest pipeline: source -> adapter -> fetch body -> extract -> dedupe -> classify -> store.

Ordering decisions worth knowing:

* **Sources are processed sequentially, bodies concurrently.** A 40-feed run
  should not look like a burst from one IP; article pages, spread over hundreds
  of hosts, are safe to fan out. Concurrency is bounded by
  ``THENEWS_CONCURRENCY`` and every host is paced by ``Fetcher``.
* **Commit per source.** A failure on feed 37 does not lose feeds 1-36, and a
  scheduled run that is killed leaves a consistent database.
* **Nothing is silently dropped.** A story that cannot be de-duplicated,
  classified or body-fetched is still stored, with ``body_status`` /
  ``url_status`` / ``duplicate_of_id`` recording why. The editorial stage can
  then decide; the ingest stage never decides for it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.ingest.adapters import get_adapter
from paperd.language import language_of
from paperd.contracts import ExtractedBody, RawItem, RunReport, SourceResult, SourceSpec
from paperd.cluster.simhash import (
    is_near_duplicate,
    simhash64,
    title_similarity,
    title_tokens,
    to_signed,
)
from paperd.config import is_suppressed, load_suppression
from paperd.normalize import shorteners
from paperd.normalize.canonical import canonicalize_url, content_hash
from paperd.store.models import (
    Article,
    DuplicateCandidate,
    FeedState,
    IngestRun,
    RejectedItem,
    Source,
)
from paperd.normalize.extract import extract_from_feed_html, extract_from_page
from paperd.ingest.fetch import FetchError, Fetcher
from paperd.settings import Settings, settings as default_settings
from paperd.enrich.classify import Classification, Taxonomy, default_taxonomy

log = logging.getLogger(__name__)

MIN_BODY_WORDS = 120
#: The press cycle rolls over at 06:00 IST, so 03:00 IST on the 18th still
#: belongs to the edition dated the 17th.
CUTOFF_IST = dt.time(6, 0)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def edition_date_for(moment: dt.datetime, cutoff: dt.time = CUTOFF_IST) -> dt.date:
    """The edition a moment belongs to: before the cutoff counts as yesterday."""
    local = moment.astimezone(IST)
    return local.date() if local.time() >= cutoff else local.date() - dt.timedelta(days=1)
MAX_FUTURE_SKEW = dt.timedelta(hours=6)
NEAR_DUP_LOOKBACK = dt.timedelta(days=5)
NEAR_DUP_CANDIDATE_LIMIT = 5000
TITLE_DUPLICATE_THRESHOLD = 0.72


class IngestPipeline:
    def __init__(
        self,
        session: Session,
        *,
        fetcher: Fetcher | None = None,
        settings: Settings | None = None,
        taxonomy: Taxonomy | None = None,
        fetch_bodies: bool | None = None,
        dry_run: bool = False,
        edition_date: dt.date | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or default_settings
        self.taxonomy = taxonomy or default_taxonomy()
        self.fetcher = fetcher
        self.fetch_bodies = self.settings.fetch_bodies if fetch_bodies is None else fetch_bodies
        #: pictures come with the text unless explicitly switched off
        self.fetch_media = self.settings.fetch_media
        self.dry_run = dry_run
        self.edition_date = edition_date or edition_date_for(dt.datetime.now(dt.timezone.utc))
        self._semaphore = asyncio.Semaphore(max(1, self.settings.concurrency))
        # (simhash, article_id) of everything stored recently, plus this run.
        self._recent: list[tuple[int, int]] = []
        # (headline tokens, article_id) - catches wire copy we never downloaded.
        self._recent_titles: list[tuple[frozenset[str], int]] = []
        # config/suppression.txt: takedown list, checked before anything is stored
        self.suppression: list[str] = load_suppression(self.settings)

    # -- public API -------------------------------------------------------

    async def _ingest_sources(self, sources, *, since=None, limit=None):
        """Every source in turn, inside a wall-clock budget.

        They were tried concurrently. It does not work here: the session is a SQLAlchemy
        Session on SQLite, and one session cannot serve six tasks at once - the run died
        with "Can't operate on closed transaction inside context manager" on the first
        batch. Making it work means a session per task and a write lock, which is a
        bigger change than a timeout deserves.

        So the sources stay sequential, and the budget is the guard that matters. A run
        killed mid-fetch publishes nothing; a run that stops fetching still prints,
        minus the feeds it had not reached, and names them in the report.
        """
        deadline = time.monotonic() + float(self.settings.ingest_budget_s or 0)
        self.budget_skipped = []
        results = []
        for spec in sources:
            if self.settings.ingest_budget_s and time.monotonic() >= deadline:
                self.budget_skipped.append(getattr(spec, "key", str(spec)))
                continue
            results.append(await self._ingest_source(spec, since=since, limit=limit))
        return results

    async def run(
        self,
        sources: Sequence[SourceSpec],
        *,
        since: dt.datetime | None = None,
        limit_per_source: int | None = None,
    ) -> RunReport:
        report = RunReport(started_at=dt.datetime.now(dt.timezone.utc))
        run_row = self._start_run(len(sources))
        report.run_id = run_row

        self._load_recent_simhashes(since)

        owns_fetcher = self.fetcher is None
        fetcher = self.fetcher or Fetcher(self.settings)
        self.fetcher = fetcher          # media capture reuses the same client
        self.fetcher = fetcher
        try:
            results = await self._ingest_sources(sources, since=since,
                                                 limit=limit_per_source)
            report.sources_skipped = len(self.budget_skipped)
            if self.budget_skipped:
                log.warning(
                    "budget of %ss reached: %d source(s) not fetched this run: %s",
                    self.settings.ingest_budget_s, len(self.budget_skipped),
                    ", ".join(self.budget_skipped[:8])
                    + (" ..." if len(self.budget_skipped) > 8 else ""))
            for result in results:
                report.per_source.append(result)
                report.items_seen += result.items_seen
                report.articles_new += result.articles_new
                report.duplicates_skipped += result.duplicates
                report.bodies_fetched += result.bodies_fetched
                for counter in ("blocked_by_robots", "blocked_by_policy"):
                    try:
                        setattr(report, counter, getattr(self.fetcher, counter))
                    except AttributeError:
                        pass
                if result.status == "failed":
                    report.sources_failed += 1
                log.info(
                    "source=%s status=%s seen=%d new=%d dup=%d bodies=%d %dms",
                    result.source_key,
                    result.status,
                    result.items_seen,
                    result.articles_new,
                    result.duplicates,
                    result.bodies_fetched,
                    result.duration_ms,
                )
        finally:
            if owns_fetcher:
                await fetcher.aclose()

        report.sources_total = len(sources)
        report.finished_at = dt.datetime.now(dt.timezone.utc)
        report.status = (
            "ok"
            if report.sources_failed == 0
            else ("failed" if report.sources_failed == report.sources_total else "partial")
        )
        self._finish_run(run_row, report)
        return report

    # -- per source -------------------------------------------------------

    async def _ingest_source(
        self, spec: SourceSpec, *, since: dt.datetime | None, limit: int | None
    ) -> SourceResult:
        started = time.monotonic()
        result = SourceResult(source_key=spec.key)

        source_row = self._get_source_row(spec)
        state = self._get_state(source_row.id)
        if state is None and not self.dry_run:
            # Created up front so a source that has never once succeeded still
            # records its failure streak - that is how a dead feed is spotted.
            state = FeedState(source_id=source_row.id)
            self.session.add(state)
            self.session.flush()

        try:
            adapter = get_adapter(spec.kind)
        except ValueError as exc:
            result.status = "failed"
            result.errors.append(str(exc))
            return result

        try:
            fetched = await adapter.items(
                spec,
                self.fetcher,
                etag=state.etag if state else None,
                last_modified=state.last_modified if state else None,
                since=since,
                limit=limit,
            )
        except FetchError as exc:
            result.status = "failed"
            result.errors.append(str(exc))
            if "robots" in str(exc):
                self._reject(source_row, None, None, "robots", str(exc))
            if state is not None and not self.dry_run:
                # "[connect] ..." is greppable without a schema migration, and
                # `paperd doctor` groups on it.
                state.last_error = f"[{getattr(exc, 'kind', 'http')}] {exc}"[:1000]
                state.consecutive_failures = (state.consecutive_failures or 0) + 1
                state.last_run_at = dt.datetime.now(dt.timezone.utc)
                self.session.commit()
            result.duration_ms = int((time.monotonic() - started) * 1000)
            return result
        except Exception as exc:  # noqa: BLE001 - one bad source must not kill the run
            result.status = "failed"
            result.errors.append(f"{type(exc).__name__}: {exc}")
            log.exception("adapter failure source=%s", spec.key)
            if state is not None and not self.dry_run:
                state.last_error = f"[error] {type(exc).__name__}: {exc}"[:1000]
                state.consecutive_failures = (state.consecutive_failures or 0) + 1
                state.last_run_at = dt.datetime.now(dt.timezone.utc)
                self.session.commit()
            result.duration_ms = int((time.monotonic() - started) * 1000)
            return result

        result.http_status = fetched.http_status
        result.items_seen = len(fetched.items)

        if fetched.not_modified:
            result.status = "not_modified"
            if state is not None and not self.dry_run:
                state.last_status = 304
                state.last_run_at = dt.datetime.now(dt.timezone.utc)
                state.last_error = None
                state.consecutive_failures = 0
                self.session.commit()
            result.duration_ms = int((time.monotonic() - started) * 1000)
            return result

        # 0. Resolve link shorteners first: identity is computed from the URL, so
        #    a bit.ly link and the publisher's own link must be the same article.
        candidates = fetched.items
        if not self.dry_run and self.fetcher is not None:
            candidates = await self._resolve_shorteners(candidates)

        # 1. Drop items we already have by canonical URL (one indexed query).
        known = self._known_canonical_urls([canonicalize_url(i.url) for i in candidates])
        fresh: list[RawItem] = []
        for item in candidates:
            if canonicalize_url(item.url) in known:
                result.duplicates += 1
                self._reject(source_row, item.url, item.title, "duplicate_url", "already stored")
                continue
            blocked = is_suppressed(item.url, self.suppression)
            if blocked:
                self._reject(source_row, item.url, item.title, "suppressed", blocked)
                continue
            fresh.append(item)

        # 2. Resolve bodies concurrently.
        bodies = await self._resolve_bodies(fresh, spec)
        result.bodies_fetched = sum(1 for _, status in bodies if status == "fetched")

        # 3. Normalise, classify, de-duplicate, store.
        for item, (body, body_status) in zip(fresh, bodies):
            # A savepoint per item, not session.rollback(). Rolling the session back
            # also discarded the Source row created for this source and every
            # article already stored for it, so the next item then failed with
            # "FOREIGN KEY constraint failed" - which is exactly what one BBC item
            # did in production, taking its source's other work with it.
            try:
                with self.session.begin_nested():
                    article, is_new = self._store_item(item, spec, source_row, body, body_status)
                    # Fetch the picture with the story. This pipeline resolves bodies
                    # itself rather than going through BodyFetcher, so media capture
                    # lived in a path that ingest never ran - every article arrived
                    # with an image_url and no file, and the paper printed empty wells.
                    if is_new and body_status == "fetched" and self.fetch_media:
                        await self._capture_media(article, body)
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"{item.url}: {type(exc).__name__}: {exc}")
                log.warning("item failed source=%s url=%s err=%s", spec.key, item.url, exc)
                continue
            if is_new:
                result.articles_new += 1
            else:
                result.duplicates += 1

        if not self.dry_run:
            state.etag = fetched.etag
            state.last_modified = fetched.last_modified
            state.last_status = fetched.http_status
            state.last_run_at = dt.datetime.now(dt.timezone.utc)
            state.last_error = None
            state.consecutive_failures = 0
            state.items_seen_total = (state.items_seen_total or 0) + result.items_seen
            state.articles_new_total = (state.articles_new_total or 0) + result.articles_new
            self.session.commit()

        result.duration_ms = int((time.monotonic() - started) * 1000)
        return result

    async def _capture_media(self, article, body) -> None:
        """Download the article's picture, and record the attempt either way."""
        from paperd.ingest.media import MediaStore

        try:
            store = MediaStore(
                self.settings.media_dir, self.fetcher,
                edition_date=str(article.edition_date or "current"),
            )
            for record in await store.capture_article(
                article,
                caption=getattr(body, "image_caption", None),
                credit=getattr(body, "image_credit", None),
                licence="personal" if article.personal_use else None,
            ):
                self.session.add(record)
        except Exception as exc:  # noqa: BLE001 - a picture must never lose the story
            log.warning("media failed url=%s err=%s", article.url, exc)

    # -- body resolution --------------------------------------------------

    async def _resolve_bodies(
        self, items: list[RawItem], spec: SourceSpec
    ) -> list[tuple[ExtractedBody, str]]:
        if not items:
            return []

        # Per-source switch: a paywalled outlet (Economist, WSJ, FT) answers a
        # page request with a paywall stub, so fetching buys nothing and printing
        # what comes back would be a rights problem. Those sources are dek-only.
        allow_body_fetch = self.fetch_bodies and bool(spec.options.get("fetch_body", True))

        async def one(item: RawItem) -> tuple[ExtractedBody, str]:
            if item.url_status == "unresolved":
                # A Google News stub: the publisher URL was never recovered, so
                # there is nothing to fetch. Requesting it hits news.google.com's
                # JS shell, which robots.txt disallows, and yields no text.
                self._reject(None, item.url, item.title, "url_unresolved", "google news stub, publisher url never recovered")
                return self._summary_body(item), "skipped"
            # An adapter that already extracted the body (authed_web) hands it
            # over in extra, so we do not fetch the same page twice.
            pre_extracted = item.extra.get("body_text")
            if pre_extracted:
                text = str(pre_extracted)
                return (
                    ExtractedBody(
                        text=text,
                        word_count=int(item.extra.get("body_words") or len(text.split())),
                        char_count=len(text),
                        image_url=item.image_url,
                        image_credit=item.extra.get("image_credit"),
                        image_caption=item.extra.get("image_caption"),
                        image_width=item.extra.get("image_width"),
                        image_height=item.extra.get("image_height"),
                        method=str(item.extra.get("extraction") or "adapter"),
                    ),
                    "fetched",
                )

            feed_body: ExtractedBody | None = None
            if item.content_html:
                feed_body = extract_from_feed_html(item.content_html, item.url)
                if spec.preserve_body and feed_body.text:
                    return feed_body, "feed"
                if feed_body.word_count >= MIN_BODY_WORDS:
                    return feed_body, "feed"

            if not allow_body_fetch or not item.url.startswith("http"):
                if feed_body and feed_body.word_count >= MIN_BODY_WORDS:
                    return feed_body, "feed"
                # fetch_bodies off for the whole run means "defer": `paperd
                # bodies` will come back for this story later. A source that is
                # dek-only by rights is "skipped" - it will never be fetched.
                deferred = not self.fetch_bodies
                status = "deferred" if deferred else "skipped"
                if feed_body and feed_body.text:
                    # Dek-length text from the feed: usable as a brief, not as a
                    # column. Labelled honestly so stage 2 can tell them apart.
                    return feed_body, status
                return self._summary_body(item), status

            async with self._semaphore:
                try:
                    page = await self.fetcher.get(item.url, max_bytes=self.settings.body_max_bytes)
                except FetchError as exc:
                    log.debug("body fetch failed url=%s err=%s", item.url, exc)
                    if feed_body and feed_body.text:
                        return feed_body, "feed"
                    return self._summary_body(item), "unavailable"

            extracted = extract_from_page(page.text, item.url)
            if extracted.text and extracted.word_count >= 30:
                return extracted, "fetched"
            if feed_body and feed_body.text:
                return feed_body, "feed"
            return self._summary_body(item), "unavailable"

        # return_exceptions: one URL that loops, hangs or returns rubbish must not
        # take the other 200 sources with it. A redirect loop on a single CDN ended a
        # whole run at the body-fetch stage before this.
        results = await asyncio.gather(*(one(item) for item in items),
                                       return_exceptions=True)
        out: list[tuple[ExtractedBody, str]] = []
        for item, result in zip(items, results):
            if isinstance(result, BaseException):
                log.debug("body fetch failed %s: %s", item.url, result)
                out.append((self._summary_body(item), "unavailable"))
            else:
                out.append(result)
        return out

    @staticmethod
    def _summary_body(item: RawItem) -> ExtractedBody:
        text = (item.summary or "").strip()
        return ExtractedBody(
            text=text,
            word_count=len(text.split()),
            char_count=len(text),
            image_url=item.image_url,
            method="summary",
        )

    # -- persistence ------------------------------------------------------

    def _store_item(
        self,
        item: RawItem,
        spec: SourceSpec,
        source_row: Source,
        body: ExtractedBody,
        body_status: str,
    ) -> tuple[Article, bool]:
        canonical = canonicalize_url(item.url)
        now = dt.datetime.now(dt.timezone.utc)

        published = item.published_at or body.published_at
        if published and published.tzinfo is None:
            published = published.replace(tzinfo=dt.timezone.utc)
        if published and published - now > MAX_FUTURE_SKEW:
            published = now

        text = body.text or ""
        classification = self.taxonomy.classify(
            title=item.title,
            summary=item.summary,
            body=text,
            source_section=spec.section,
            source_key=spec.key,
            prior_strength=self._prior_strength(spec),
        )
        if spec.preserve_body and spec.section:
            # An authored piece belongs where its publication belongs: an op-ed
            # on state finances is still an op-ed. Keywords then only supply
            # topics, which the editorial stage uses for the page furniture.
            locked = self.taxonomy.canonical_section(spec.section)
            if locked:
                classification = Classification(
                    section=locked,
                    confidence=0.9,
                    topics=classification.topics,
                    scores=classification.scores,
                )

        digest = content_hash(item.title, text[:4000])
        fingerprint = to_signed(simhash64(f"{item.title} {text[:2000]}"))
        tokens = title_tokens(item.title)

        near_id = None
        near_hamming = 0
        # 1. Same headline (a wire story re-headed by another outlet, or an
        #    aggregator item we never got a body for).
        for candidate_tokens, candidate_id in self._recent_titles:
            if title_similarity(tokens, candidate_tokens) >= TITLE_DUPLICATE_THRESHOLD:
                near_id = candidate_id
                break
        # 2. Same story, edited headline: SimHash over title + lead.
        if near_id is None:
            for candidate_hash, candidate_id in self._recent:
                if is_near_duplicate(fingerprint, candidate_hash, self.settings.simhash_threshold):
                    near_id = candidate_id
                    near_hamming = 0
                    break

        article = Article(
            source_id=source_row.id,
            url=item.url,
            canonical_url=canonical,
            guid=item.guid,
            title=item.title,
            summary=item.summary,
            author=body.author or item.author,
            published_at=published,
            fetched_at=now,
            section=classification.section,
            section_confidence=classification.confidence,
            topics=classification.topics,
            # Not the feed's claim: the feed's language is a statement about the
            # channel, not about this article. A Finnish piece carried by an
            # English-configured source was stored as "en" and printed.
            language=language_of(item.title or "", item.summary or ""),
            rights=spec.rights,
            lane=spec.lane,
            personal_use=(spec.rights == "personal_only"),
            edition_date=self.edition_date,
            corroboration_count=1,
            word_count=body.word_count,
            char_count=body.char_count,
            body_html=item.content_html,
            body_text=text,
            image_url=body.image_url or item.image_url,
            image_width=body.image_width,
            image_height=body.image_height,
            image_credit=body.image_credit,
            image_caption=body.image_caption,
            content_hash=digest,
            simhash=fingerprint,
            duplicate_of_id=near_id,
            body_status=body_status,
            extraction=body.method,
            url_status=item.url_status,
            raw={
                "publisher": item.publisher,
                "feed_section": spec.section,
                "boilerplate_removed": body.boilerplate_removed,
                "extraction_method": body.method,
                **item.extra,
            },
        )

        if self.dry_run:
            return article, near_id is None

        self.session.add(article)
        self.session.flush()

        if near_id:
            self.session.add(
                DuplicateCandidate(article_id=article.id, duplicate_of_id=near_id, hamming=near_hamming)
            )
            self._reject(source_row, item.url, item.title, "duplicate_near", f"of article {near_id}")
        else:
            self._recent.append((fingerprint, article.id))
            self._recent_titles.append((tokens, article.id))

        return article, near_id is None

    @staticmethod
    def _prior_strength(spec: SourceSpec) -> float:
        """How strongly the feed's own section should win over keyword evidence."""
        if spec.preserve_body:
            return 7.0  # newsletter / authored column: form beats subject
        if spec.section in ("opinion", "editorial"):
            return 4.0
        return 2.5

    def _reject(
        self,
        source_row: Source | None,
        url: str | None,
        title: str | None,
        reason: str,
        detail: str = "",
    ) -> None:
        """Record why a candidate did not become an article (never silently)."""
        if self.dry_run:
            return
        self.session.add(
            RejectedItem(
                source_id=source_row.id if source_row is not None else None,
                url=url,
                title=title,
                reason=reason,
                detail=detail[:500],
            )
        )

    async def _resolve_shorteners(self, items: list[RawItem]) -> list[RawItem]:
        """Follow link shorteners so the canonical URL is the publisher's own.

        Only URLs whose host is a known shortener cost a request; everything else
        is returned untouched.
        """
        targets = [i for i in items if shorteners.is_shortener(i.url)]
        if not targets:
            return items
        for item in targets:
            try:
                resolved = await shorteners.resolve(item.url, self.fetcher)
            except Exception:  # a shortener must never break the run
                continue
            if resolved and resolved != item.url:
                item.extra["shortened_from"] = item.url
                item.url = resolved
        return items

    def _known_canonical_urls(self, urls: list[str]) -> set[str]:
        if not urls:
            return set()
        if self.dry_run:
            return set()
        known: set[str] = set()
        for chunk in _chunks(urls, 500):
            rows = self.session.scalars(
                select(Article.canonical_url).where(Article.canonical_url.in_(chunk))
            ).all()
            known.update(rows)
        return known

    def _load_recent_simhashes(self, since: dt.datetime | None) -> None:
        if self.dry_run:
            self._recent = []
            self._recent_titles = []
            return
        cutoff = (since or dt.datetime.now(dt.timezone.utc)) - NEAR_DUP_LOOKBACK
        rows = self.session.execute(
            select(Article.id, Article.simhash, Article.title)
            .where(Article.published_at >= cutoff)
            .order_by(Article.published_at.desc())
            .limit(NEAR_DUP_CANDIDATE_LIMIT)
        ).all()
        self._recent = [(int(h), int(i)) for i, h, _ in rows if h]
        self._recent_titles = [(title_tokens(t or ""), int(i)) for i, _, t in rows]

    # -- run bookkeeping --------------------------------------------------

    def _get_source_row(self, spec: SourceSpec) -> Source:
        row = self.session.scalars(select(Source).where(Source.key == spec.key)).one_or_none()
        if row is not None:
            row.rights = spec.rights
            row.lane = spec.lane
            row.authority = spec.authority
            return row
        row = Source(
            key=spec.key,
            name=spec.name,
            kind=spec.kind,
            url=spec.url,
            publisher=spec.publisher,
            section=spec.section,
            language=spec.language,
            enabled=spec.enabled,
            weight=spec.weight,
            preserve_body=spec.preserve_body,
            rights=spec.rights,
            lane=spec.lane,
            authority=spec.authority,
            notes=spec.notes,
            options=spec.options or {},
        )
        self.session.add(row)
        self.session.flush()
        return row

    def _get_state(self, source_id: int) -> FeedState | None:
        return self.session.get(FeedState, source_id)

    def _start_run(self, total: int) -> int | None:
        if self.dry_run:
            return None
        row = IngestRun(started_at=dt.datetime.now(dt.timezone.utc), sources_total=total)
        self.session.add(row)
        self.session.commit()
        return row.id

    def _finish_run(self, run_id: int | None, report: RunReport) -> None:
        if self.dry_run or run_id is None:
            return
        row = self.session.get(IngestRun, run_id)
        if row is None:
            return
        row.finished_at = report.finished_at
        row.status = report.status
        row.sources_total = report.sources_total
        row.sources_failed = report.sources_failed
        row.items_seen = report.items_seen
        row.articles_new = report.articles_new
        row.duplicates_skipped = report.duplicates_skipped
        row.bodies_fetched = report.bodies_fetched
        row.errors = [
            {"source": r.source_key, "errors": r.errors} for r in report.per_source if r.errors
        ]
        row.per_source = {
            r.source_key: {
                "status": r.status,
                "http": r.http_status,
                "seen": r.items_seen,
                "new": r.articles_new,
                "dups": r.duplicates,
                "bodies": r.bodies_fetched,
                "ms": r.duration_ms,
            }
            for r in report.per_source
        }
        self.session.commit()


def _chunks(values: list[str], size: int) -> list[list[str]]:
    return [values[i : i + size] for i in range(0, len(values), size)]
