"""Stage 3: entities, similarity, single-linkage, representative choice, persistence."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from paperd.cluster.build import build as build_stories
from paperd.cluster.entities import extract_entities
from paperd.cluster.stories import (
    MAX_CLUSTER_MEMBERS,
    ArticleView,
    build_clusters,
    jaccard,
    same_story,
)
from paperd.store.models import Article, Source, Story

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 17, 6, 0, tzinfo=UTC)


def view(id, title, body="", summary="", publisher="p", authority=0.75, hours=0):
    return ArticleView(
        id=id, title=title, summary=summary, body=body,
        published_at=T0 + dt.timedelta(hours=hours),
        authority=authority, word_count=len(body.split()), publisher=publisher,
    )


# ------------------------------------------------------------------ entities

def test_entities_pick_names_acronyms_and_figures():
    found = extract_entities(
        "Odisha Assembly passed the Bill on Thursday. Chief Minister Mohan Majhi said "
        "the RBI and the Supreme Court were told, and 1.74 MAF of water is involved."
    )
    assert "odisha assembly" in found or "odisha" in found
    assert "mohan majhi" in found
    assert "rbi" in found
    assert "supreme court" in found
    assert "#1.74" in found


def test_entities_drop_stopwords_and_weekdays():
    found = extract_entities("On Monday, The Government said this. Today it changed.")
    assert "monday" not in found
    assert "the" not in found
    assert "today" not in found


# ---------------------------------------------------------------- similarity

def test_two_shared_entities_make_one_story():
    a = view(1, "Mahanadi tribunal hears Odisha and Chhattisgarh on December 20").prepare()
    b = view(2, "Mahanadi water dispute: Odisha, Chhattisgarh await tribunal order").prepare()
    linked, why = same_story(a, b)
    assert linked and why in ("entities", "jaccard", "simhash")


def test_unrelated_stories_do_not_link():
    a = view(1, "Sensex closes 480 points higher as banks rally").prepare()
    b = view(2, "Odisha Assembly passes Bill on urban land records").prepare()
    linked, _ = same_story(a, b)
    assert not linked


def test_jaccard_is_symmetric_and_bounded():
    a = frozenset("a b c".split())
    b = frozenset("a b c d".split())
    assert jaccard(a, b) == jaccard(b, a)
    assert 0 < jaccard(a, b) < 1
    assert jaccard(frozenset(), b) == 0.0


# ----------------------------------------------------------------- clustering

def test_single_linkage_joins_through_a_bridge():
    """A~B and B~C must put all three in one story, even if A and C look unalike."""
    a = view(1, "Mahanadi tribunal reserves order on Odisha water sharing")
    b = view(2, "Mahanadi tribunal order reserved; Odisha awaits verdict")
    c = view(3, "Odisha awaits verdict as Mahanadi tribunal reserves its order")
    stories = build_clusters([a, b, c])
    assert len(stories) == 1
    assert len(stories[0].members) == 3


def test_corroboration_counts_distinct_publishers():
    a = view(1, "Mahanadi tribunal reserves order on Odisha water sharing", publisher="thehindu")
    b = view(2, "Mahanadi tribunal order reserved for Odisha dispute", publisher="toi")
    c = view(3, "Mahanadi tribunal reserves order in Odisha water case", publisher="thehindu")
    stories = build_clusters([a, b, c])
    assert len(stories) == 1
    assert stories[0].corroboration == 2, "two publishers, not three articles"


def test_cluster_is_capped_and_the_rest_become_singletons():
    """The cap is a safety net: with the rarity guard in place a cluster can only
    reach it on a small window, so the cap is exercised here with max_members=2."""
    base = "Mahanadi tribunal reserves order on Odisha water sharing"
    articles = [view(i, base, publisher=f"p{i}") for i in range(1, 4)]
    stories = build_clusters(articles, max_members=2)
    assert max(len(s.members) for s in stories) == 2
    assert sum(len(s.members) for s in stories) == 3, "every article lands somewhere"
    assert sum(1 for s in stories if len(s.members) == 1) == 1


def test_a_common_entity_alone_does_not_link_two_stories():
    """Measured defect: 'china' appears in dozens of a day's articles, and sharing
    it bridged a car-tariff story to a box-office story. Rarity is the guard."""
    common = [view(i, f"China and US trade tension report number {i}") for i in range(1, 21)]
    a = view(21, "China car ban: US Senate backs tariff until 2042")
    b = view(22, "Avengers Doomsday box office: MCU film opens in China")
    stories = build_clusters(common + [a, b])
    a_story = next(s for s in stories if any(m.id == 21 for m in s.members))
    assert not any(m.id == 22 for m in a_story.members), "two different stories, not one"


def test_representative_prefers_authority_then_length_then_earliest():
    short = view(1, "Mahanadi tribunal reserves order on Odisha water sharing",
                 body="short", authority=0.9, hours=0)
    long = view(2, "Mahanadi tribunal reserves order on Odisha water sharing",
                body="word " * 300, authority=0.9, hours=1)
    low = view(3, "Mahanadi tribunal reserves order on Odisha water sharing",
               body="word " * 500, authority=0.5, hours=2)
    story = build_clusters([short, long, low])[0]
    assert story.representative.id == 2, "equal authority: the longer body wins over the earlier one"


def test_build_is_order_independent():
    a = view(1, "Mahanadi tribunal reserves order on Odisha water sharing")
    b = view(2, "Odisha water sharing: Mahanadi tribunal reserves its order")
    c = view(3, "Sensex closes 480 points higher as banks rally")
    one = build_clusters([a, b, c])
    two = build_clusters([c, b, a])
    assert sorted(len(s.members) for s in one) == sorted(len(s.members) for s in two)


# ---------------------------------------------------------------- persistence

def _seed(session, rows):
    source = Source(key="thehindu", name="The Hindu", kind="rss", weight=1.4,
                    authority=0.92, section="national")
    session.add(source)
    session.flush()
    for i, (title, publisher) in enumerate(rows, start=1):
        session.add(Article(
            source_id=source.id, url=f"https://example.in/{i}", canonical_url=f"https://example.in/{i}",
            title=title, summary="", body_text="word " * 120, word_count=120,
            published_at=T0 + dt.timedelta(minutes=i), section="national",
            raw={"publisher": publisher}, body_status="fetched",
        ))
    session.commit()


def test_clustering_persists_stories_and_is_idempotent(db_url):
    from paperd.store.db import session_scope

    with session_scope(db_url) as session:
        _seed(session, [
            ("Mahanadi tribunal reserves order on Odisha water sharing", "thehindu"),
            ("Odisha water sharing: Mahanadi tribunal reserves its order", "toi"),
            ("Sensex closes 480 points higher as banks rally", "thehindu"),
        ])
        first = build_stories(session, since=T0 - dt.timedelta(hours=1), edition_date=T0.date())
        assert first.stories == 2
        assert first.members == 3

        second = build_stories(session, since=T0 - dt.timedelta(hours=1), edition_date=T0.date())
        assert second.stories == 2, "a re-run must not accumulate clusters"

        rows = session.scalars(select(Story)).all()
        assert len(rows) == 2
        linked = session.scalars(select(Article).where(Article.story_id.is_not(None))).all()
        assert len(linked) == 3


def test_export_carries_the_story_fields(db_url):
    from paperd.export import collect_records
    from paperd.store.db import session_scope

    with session_scope(db_url) as session:
        _seed(session, [
            ("Mahanadi tribunal reserves order on Odisha water sharing", "thehindu"),
            ("Odisha water sharing: Mahanadi tribunal reserves its order", "toi"),
        ])
        build_stories(session, since=T0 - dt.timedelta(hours=1), edition_date=T0.date())
        records = collect_records(session)
        assert records, "expected at least one record"
        assert all(r.story_id is not None for r in records)
        assert max(r.corroboration for r in records) == 2


def test_export_reports_records_without_a_story():
    """The check that would have caught the 6h-cluster / 48h-export mismatch."""
    from paperd.export import EditorialRecord, story_coverage

    def record(i, story_id):
        return EditorialRecord(
            id=i, title="t", summary="", body_text="b" * 200, word_count=120,
            section="national", section_confidence=0.9, topics=[], publisher="p",
            author=None, url=f"https://example.in/{i}", canonical_url=f"https://example.in/{i}",
            image_url=None, published_at=None, fetched_at="2026-12-18T00:00:00+00:00",
            language="en", source_key="k", source_weight=1.0, duplicate_of_id=None,
            body_status="fetched", story_id=story_id,
        )

    assert story_coverage([record(1, 5), record(2, 5)]) == (2, 2)
    linked, total = story_coverage([record(1, 5), record(2, None)])
    assert (linked, total) == (1, 2), "a record with no story must be counted as such"
