"""Persistence schema for the ingest stage.

Design notes
------------
* SQLite by default (single file, zero ops, WAL) but every column type and
  index is portable to PostgreSQL; switching is one env var
  (``THENEWS_DATABASE_URL=postgresql+psycopg://...``). No SQLite-only SQL is
  used in the application layer.
* ``Article.canonical_url`` is UNIQUE: the primary duplicate key.
* ``Article.content_hash`` (exact-text) and ``Article.simhash`` (near-dup)
  catch syndicated copies across sources (PTI copy that appears on 6 sites).
* ``Article.body_text`` is the *cleaned* text; ``body_html`` is kept so the
  later column-truncation stage can re-derive markup if needed.
* ``FeedState`` stores ETag/Last-Modified so a scheduled run is a conditional
  GET and most sources answer 304.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    pass


class Source(Base):
    """One fetchable origin: an RSS feed, a Google News query, a GDELT query, a newsletter."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), index=True)  # rss|google_news|gdelt|substack|opml
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    section: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)  # editorial prior for later stages
    preserve_body: Mapped[bool] = mapped_column(Boolean, default=False)
    #: full_text | excerpt | headline_link | personal_only
    rights: Mapped[str] = mapped_column(String(16), default="excerpt")
    #: verbatim_newsletter (Lane A) | aggregator (Lane B)
    lane: Mapped[str] = mapped_column(String(24), default="aggregator", index=True)
    #: 0..1 editorial authority, the A term in the score
    authority: Mapped[float] = mapped_column(Float, default=0.75)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    articles: Mapped[list["Article"]] = relationship(back_populates="source")
    state: Mapped["FeedState | None"] = relationship(back_populates="source", uselist=False)

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"<Source {self.key} kind={self.kind}>"


class Article(Base):
    """A single normalised story, ready for editorial selection."""

    __tablename__ = "articles"
    __table_args__ = (
        Index("ix_articles_published_at", "published_at"),
        Index("ix_articles_section_published", "section", "published_at"),
        Index("ix_articles_source_published", "source_id", "published_at"),
        Index("ix_articles_content_hash", "content_hash"),
        Index("ix_articles_simhash", "simhash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)

    url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text, unique=True)
    guid: Mapped[str | None] = mapped_column(String(512), nullable=True)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    author: Mapped[str | None] = mapped_column(String(300), nullable=True)
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    section: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    section_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    language: Mapped[str] = mapped_column(String(16), default="en")

    #: full_text | excerpt | headline_link | personal_only - what we may do with it.
    rights: Mapped[str] = mapped_column(String(16), default="excerpt", index=True)
    lane: Mapped[str] = mapped_column(String(24), default="aggregator", index=True)
    #: True when the text may only appear in a personal edition, never distributed
    personal_use: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    #: the 06:00 IST press cycle this item belongs to
    edition_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True, index=True)
    #: distinct independent outlets known to carry this story (prominence signal)
    corroboration_count: Mapped[int] = mapped_column(Integer, default=1)
    #: the story this article belongs to (stage 3); null until clustered
    story_id: Mapped[int | None] = mapped_column(
        ForeignKey("stories.id", ondelete="SET NULL"), index=True, default=None
    )


    word_count: Mapped[int] = mapped_column(Integer, default=0)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_credit: Mapped[str | None] = mapped_column(String(200), nullable=True)
    image_caption: Mapped[str | None] = mapped_column(Text, nullable=True)

    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    simhash: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )

    body_status: Mapped[str] = mapped_column(String(24), default="feed")  # feed|fetched|deferred|unavailable|skipped
    #: which extraction path produced body_text: jsonld|trafilatura|readability|heuristic|feed
    extraction: Mapped[str | None] = mapped_column(String(24), nullable=True)
    url_status: Mapped[str] = mapped_column(String(24), default="direct")  # direct|resolved|unresolved
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    source: Mapped[Source] = relationship(back_populates="articles")

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"<Article {self.id} {self.title[:40]!r}>"


class FeedState(Base):
    """Conditional-GET bookkeeping, one row per source."""

    __tablename__ = "feed_state"

    source_id: Mapped[int] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    etag: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    items_seen_total: Mapped[int] = mapped_column(Integer, default=0)
    articles_new_total: Mapped[int] = mapped_column(Integer, default=0)

    source: Mapped[Source] = relationship(back_populates="state")


class IngestRun(Base):
    """One CLI/scheduled execution; the audit trail for the ingest stage."""

    __tablename__ = "ingest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="running")  # running|ok|partial|failed
    sources_total: Mapped[int] = mapped_column(Integer, default=0)
    sources_failed: Mapped[int] = mapped_column(Integer, default=0)
    items_seen: Mapped[int] = mapped_column(Integer, default=0)
    articles_new: Mapped[int] = mapped_column(Integer, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, default=0)
    bodies_fetched: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    per_source: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class DuplicateCandidate(Base):
    """Near-duplicate links found by SimHash, kept for the editorial stage.

    Two outlets covering one wire story are *useful* to the editor (pick the
    better copy, or build a "Also reported by" line), so we record the relation
    instead of deleting rows.
    """

    __tablename__ = "duplicate_candidates"
    __table_args__ = (UniqueConstraint("article_id", "duplicate_of_id", name="uq_dup_pair"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"), index=True)
    duplicate_of_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"))
    hamming: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RejectedItem(Base):
    """A candidate that did not become an article, and why.

    The editorial stage keeps a rejection reason for every story that missed the
    paper, because that is the only way to argue with a ranking. Ingest needs the
    same record for the earlier decisions: a duplicate URL, a robots.txt
    disallow, a suppressed domain, a body that came back too short.
    """

    __tablename__ = "rejected_items"
    __table_args__ = (Index("ix_rejected_reason", "reason"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PageFill(Base):
    """How full each page of a published edition actually was.

    Stored rather than printed: a number that only exists in a CI log is gone when the
    log rotates, and the question that matters is whether the paper is getting emptier
    over time, not how today compares to nothing.
    """

    __tablename__ = "page_fills"
    __table_args__ = (
        UniqueConstraint("edition_date", "page", name="uq_page_fill_date_page"),
        Index("ix_page_fill_date", "edition_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    edition_date: Mapped[dt.date] = mapped_column(Date, index=True)
    page: Mapped[int] = mapped_column(Integer)
    fill: Mapped[float] = mapped_column(Float)
    empty_columns: Mapped[int] = mapped_column(Integer, default=0)
    pdf_size_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(dt.timezone.utc))


class Media(Base):
    """A downloaded asset belonging to an article (the media manifest).

    Publisher CDNs move and hotlinks rot, so every image is fetched at ingest and
    served from local storage. ``credit`` and ``licence`` are not optional in a
    newspaper: an uncredited photo cannot run, and agency images carry terms.
    """

    __tablename__ = "media"
    __table_args__ = (Index("ix_media_article", "article_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    article_id: Mapped[int | None] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), nullable=True
    )
    orig_url: Mapped[str] = mapped_column(Text)
    local_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    credit: Mapped[str | None] = mapped_column(String(200), nullable=True)
    licence: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_chart: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="stored")  # stored|failed|skipped
    downloaded_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Story(Base):
    """A story: one event, however many articles reported it (stage 3).

    ``corroboration`` is the count of distinct publishers - the prominence signal
    the editorial stage ranks on, and the reason twelve copies of a wire story are
    one story rather than twelve candidates.
    """

    __tablename__ = "stories"

    id: Mapped[int] = mapped_column(primary_key=True)
    edition_date: Mapped[dt.date | None] = mapped_column(Date, index=True, default=None)
    headline: Mapped[str] = mapped_column(Text, default="")
    representative_id: Mapped[int | None] = mapped_column(
        ForeignKey("articles.id", ondelete="SET NULL"), default=None
    )
    member_count: Mapped[int] = mapped_column(Integer, default=1)
    corroboration: Mapped[int] = mapped_column(Integer, default=1)
    #: distinct independently gathered accounts. Lower than ``corroboration`` when
    #: outlets are republishing one wire - the two must not be read as the same thing.
    independent: Mapped[int] = mapped_column(Integer, default=0)
    joined_by: Mapped[str | None] = mapped_column(String(16), default=None)
    #: stage 4: rare-first entity list, and the novelty verdict against the last
    #: seven editions - new | followup | repeat
    entities: Mapped[list[str] | None] = mapped_column(JSON, default=None)
    novelty: Mapped[str | None] = mapped_column(String(16), default=None, index=True)
    novelty_score: Mapped[float] = mapped_column(Float, default=0.0)
    novelty_why: Mapped[str | None] = mapped_column(Text, default=None)
    previous_story_id: Mapped[int | None] = mapped_column(
        ForeignKey("stories.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: dt.datetime.now(dt.timezone.utc)
    )

    __table_args__ = (Index("ix_stories_edition_corr", "edition_date", "corroboration"),)


class PlanSlot(Base):
    """One slot in the edition plan: which story fills it, at what length (stage 5)."""

    __tablename__ = "plan_slots"

    id: Mapped[int] = mapped_column(primary_key=True)
    edition_date: Mapped[dt.date | None] = mapped_column(Date, index=True, default=None)
    page: Mapped[int] = mapped_column(Integer, default=1)
    slot: Mapped[int] = mapped_column(Integer, default=0)
    story_id: Mapped[int | None] = mapped_column(
        ForeignKey("stories.id", ondelete="SET NULL"), default=None
    )
    #: the story's own desk - what it IS
    section: Mapped[str] = mapped_column(String(64), default="")
    #: the section the page carries - where it is SET. A Nation page keeps this
    #: whatever the stories on it are called, so the folio never lies.
    page_section: Mapped[str] = mapped_column(String(64), default="")
    target_ci: Mapped[float] = mapped_column(Float, default=0.0)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    above_fold: Mapped[bool] = mapped_column(Boolean, default=False)
    #: stage 6: the printable copy for this slot
    copy_text: Mapped[str | None] = mapped_column(Text, default=None)
    copy_words: Mapped[int] = mapped_column(Integer, default=0)
    copy_dateline: Mapped[str | None] = mapped_column(String(64), default=None)
    copy_byline: Mapped[str | None] = mapped_column(String(200), default=None)
    copy_credit: Mapped[str | None] = mapped_column(String(64), default=None)
    cut_notes: Mapped[dict | None] = mapped_column(JSON, default=None)

    __table_args__ = (Index("ix_plan_page_slot", "edition_date", "page", "slot"),)


class PlanRejection(Base):
    """Why a story is not in the paper (stage 5)."""

    __tablename__ = "plan_rejections"

    id: Mapped[int] = mapped_column(primary_key=True)
    edition_date: Mapped[dt.date | None] = mapped_column(Date, index=True, default=None)
    story_id: Mapped[int | None] = mapped_column(
        ForeignKey("stories.id", ondelete="SET NULL"), default=None
    )
    stage: Mapped[str] = mapped_column(String(24), default="")
    reason: Mapped[str] = mapped_column(String(64), default="")

    __table_args__ = (Index("ix_plan_rejection_reason", "edition_date", "reason"),)
