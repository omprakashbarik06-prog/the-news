"""A story with a headline and no body must never reach a page.

A feed can publish a dek and no article body - 632 of 2,076 candidates in one real
database did. The editorial counted the feed's own word count and let them through;
the copydesk then skipped them silently, leaving a slot with a headline and no copy.
Two of those boxes blocked a release three stages later.
"""

from __future__ import annotations

import datetime as dt

from paperd.editorial.filters import Candidate, why_unprintable

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 19, 6, 0, tzinfo=UTC)


def _candidate(**extra) -> Candidate:
    base = dict(
        story_id=1, headline="Farm to fork", summary="A dek",
        body_words=400, published_at=NOW - dt.timedelta(hours=3),
        language="en", url="https://example.com/a", rights="excerpt",
        novelty="new", section="national",
    )
    base.update(extra)
    return Candidate(**base)


def test_a_story_with_no_body_is_refused():
    """The word count came from the feed; there is nothing to set."""
    reason = why_unprintable(_candidate(has_body=False))
    assert reason is not None
    assert reason[0] == "no_body_text", reason


def test_a_story_with_a_body_is_not_refused_for_that_reason():
    reason = why_unprintable(_candidate(has_body=True))
    assert reason is None or reason[0] != "no_body_text", reason


def test_the_body_check_runs_before_the_word_floor():
    """A body-less story is refused for having no body, not for being short.

    The reason is what the rejection report shows the operator; naming the wrong one
    sends them looking at word counts instead of at a failed body fetch.
    """
    reason = why_unprintable(_candidate(has_body=False, body_words=5))
    assert reason[0] == "no_body_text", reason


def test_a_slot_with_no_body_is_dropped_not_left_empty():
    """The copydesk must not leave a hole where it could not set copy."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from paperd.copydesk.build import build
    from paperd.store.models import Article, Base, PlanSlot, Source, Story

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        source = Source(key="hindu", name="The Hindu", kind="rss",
                        url="https://example.com/feed", section="national")
        session.add(source)
        session.flush()
        # a story whose article has a headline, a word count, and no body at all
        article = Article(source_id=source.id, url="https://example.com/x",
                          canonical_url="https://example.com/x", title="Farm to fork",
                          word_count=400, body_text=None, section="national",
                          rights="excerpt")
        session.add(article)
        session.flush()
        story = Story(headline="Farm to fork", representative_id=article.id,
                      novelty="new", corroboration=1, entities=[])
        session.add(story)
        session.flush()
        session.add(PlanSlot(edition_date=dt.date(2026, 12, 19), page=1, slot=1,
                             story_id=story.id, section="national", target_ci=20.0,
                             score=1.0))
        session.commit()

        report = build(session, edition_date=dt.date(2026, 12, 19))
        assert report.empty_slots, "the unsettable slot must be reported"
        remaining = session.execute(select(PlanSlot)).scalars().all()
        assert not remaining, "the slot must be dropped, not left with no copy"


def test_a_body_of_pure_furniture_is_dropped_too():
    """The second path to an empty box, and the one my first fix missed.

    "Subscribe to our newsletter" is body text, so it passes a has_body check. The
    cleaning rules then remove it, leaving nothing to set - and the box printed with a
    headline and no copy.
    """
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from paperd.copydesk.build import build
    from paperd.store.models import Article, Base, PlanSlot, Source, Story

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        source = Source(key="hindu", name="The Hindu", kind="rss",
                        url="https://example.com/feed", section="national")
        session.add(source)
        session.flush()
        article = Article(
            source_id=source.id, url="https://example.com/y",
            canonical_url="https://example.com/y", title="Farm to fork",
            word_count=8, body_text="Subscribe to our newsletter for more updates.",
            section="national", rights="excerpt")
        session.add(article)
        session.flush()
        story = Story(headline="Farm to fork", representative_id=article.id,
                      novelty="new", corroboration=1, entities=[])
        session.add(story)
        session.flush()
        session.add(PlanSlot(edition_date=dt.date(2026, 12, 19), page=5, slot=1,
                             story_id=story.id, section="national", target_ci=20.0,
                             score=1.0))
        session.commit()

        report = build(session, edition_date=dt.date(2026, 12, 19))
        assert report.empty_slots, "a body of pure furniture must be reported"
        assert not session.execute(select(PlanSlot)).scalars().all(), (
            "the slot must be dropped, not left with no copy")


def test_layout_refuses_to_make_a_box_with_no_copy():
    """The last line of defence: whatever happened upstream, no empty box on a page."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from paperd.layout.build import build as build_layout
    from paperd.store.models import Article, Base, PlanSlot, Source, Story

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        source = Source(key="hindu", name="The Hindu", kind="rss",
                        url="https://example.com/feed", section="national")
        session.add(source)
        session.flush()
        article = Article(source_id=source.id, url="https://example.com/z",
                          canonical_url="https://example.com/z", title="A story",
                          word_count=300, body_text="Real copy here.",
                          section="national", rights="excerpt")
        session.add(article)
        session.flush()
        story = Story(headline="A story", representative_id=article.id,
                      novelty="new", corroboration=1, entities=[])
        session.add(story)
        session.flush()
        # a slot that reached the composer with no copy at all
        session.add(PlanSlot(edition_date=dt.date(2026, 12, 19), page=3, slot=0,
                             story_id=story.id, section="national", target_ci=20.0,
                             score=1.0, copy_text=None))
        session.commit()

        report = build_layout(session, edition_date=dt.date(2026, 12, 19))
        assert report.empty_slots, "the slot must be reported as dropped"
        # the back page carries generated widgets, which are not stories; what must
        # hold is that the empty SLOT made no box
        made = [b for page in report.model for b in page["boxes"]
                if b["story_id"] >= 0]
        assert not made, f"{len(made)} boxes made from a slot with no copy"
