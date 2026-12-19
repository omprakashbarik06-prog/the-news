"""Stage 3 orchestration: load a window of articles, cluster them, persist stories.

Idempotent by design: building the same edition twice deletes the stories it
wrote last time and rewrites them, rather than accumulating duplicates. That
matters because clustering is the stage most likely to be re-run while its
thresholds are being tuned.

Articles already flagged as near-duplicates are excluded from clustering. They
are the same article twice, and letting them in would inflate ``corroboration`` -
the count that tells the editorial stage how many newsrooms judged an event
important.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from paperd.cluster.stories import MAX_CLUSTER_MEMBERS, ArticleView, build_clusters
from paperd.store.models import Article, Source, Story


@dataclass(slots=True)
class ClusterReport:
    stories: int = 0
    members: int = 0
    singletons: int = 0
    multi_source: int = 0
    #: stories with two or more INDEPENDENT accounts, not two mastheads on one wire
    independently_verified: int = 0
    capped: int = 0
    largest: int = 0
    dry_run: bool = False
    examples: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"stories={self.stories} members={self.members} singletons={self.singletons} "
                f"multi-source={self.multi_source} "
                f"independently-verified={self.independently_verified} "
                f"capped={self.capped} largest={self.largest}")


def load_views(session: Session, since: dt.datetime | None,
               until: dt.datetime | None = None) -> list[ArticleView]:
    query = (
        select(Article, Source.authority)
        .join(Source, Source.id == Article.source_id, isouter=True)
        .where(Article.duplicate_of_id.is_(None))
        .order_by(Article.published_at.asc(), Article.id.asc())
    )
    if since is not None:
        query = query.where(Article.published_at >= since)
    if until is not None:
        query = query.where(Article.published_at < until)
    views: list[ArticleView] = []
    for article, authority in session.execute(query).all():
        views.append(ArticleView(
            id=article.id,
            title=article.title or "",
            summary=article.summary or "",
            body=article.body_text or "",
            published_at=article.published_at,
            authority=float(authority) if authority is not None else 0.75,
            word_count=article.word_count or 0,
            publisher=(article.raw or {}).get("publisher") or "",
        ))
    return views


def _ensure_independent_column(session) -> None:
    """Add ``stories.independent`` to a database restored from an earlier run.

    The workflow caches the database between editions, so a column added today is
    missing from the file tomorrow's run starts with.
    """
    from sqlalchemy import text

    try:
        session.execute(text(
            "ALTER TABLE stories ADD COLUMN independent INTEGER DEFAULT 0"))
        session.commit()
    except Exception:
        session.rollback()


def build(session: Session, *, since: dt.datetime | None = None,
          until: dt.datetime | None = None,
          edition_date: dt.date | None = None, max_members: int = MAX_CLUSTER_MEMBERS,
          dry_run: bool = False) -> ClusterReport:
    _ensure_independent_column(session)
    if isinstance(edition_date, str):                 # be forgiving at the boundary
        edition_date = dt.date.fromisoformat(edition_date)
    report = ClusterReport(dry_run=dry_run)
    views = load_views(session, since, until)
    if not views:
        return report

    stories = build_clusters(views, max_members=max_members)
    report.stories = len(stories)
    report.members = sum(len(s.members) for s in stories)
    report.singletons = sum(1 for s in stories if len(s.members) == 1)
    report.multi_source = sum(1 for s in stories if s.corroboration > 1)
    #: stories where at least two outlets printed DIFFERENT accounts of the event,
    #: rather than the same wire twice
    report.independently_verified = sum(1 for s in stories if s.independent > 1)
    report.capped = sum(1 for s in stories if len(s.members) >= max_members)
    report.largest = max((len(s.members) for s in stories), default=0)
    report.examples = [f"{s.corroboration} outlets: {s.headline[:70]}"
                       for s in stories if s.corroboration > 1][:5]

    if dry_run:
        return report

    # rebuild the edition's stories from scratch: idempotent, and cheap at this size
    if edition_date is not None:
        session.execute(delete(Story).where(Story.edition_date == edition_date))
    else:
        session.execute(delete(Story))

    article_ids = [v.id for v in views]
    for article_id in article_ids:                     # clear the old links first
        session.execute(
            Article.__table__.update().where(Article.id == article_id).values(story_id=None)
        )
    session.flush()

    for story in stories:
        row = Story(
            edition_date=edition_date,
            headline=story.headline[:500],
            representative_id=story.representative.id,
            member_count=len(story.members),
            corroboration=story.corroboration,
            independent=story.independent,
            joined_by=story.joined_by or None,
        )
        session.add(row)
        session.flush()                                # need the id for the members
        session.execute(
            Article.__table__.update()
            .where(Article.id.in_([m.id for m in story.members]))
            .values(story_id=row.id)
        )

    session.commit()
    return report
