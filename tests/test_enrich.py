"""Stage 4: entities per story, and the novelty verdict against past editions."""

from __future__ import annotations

import datetime as dt

import pytest

from paperd.enrich.novelty import FOLLOWUP, NEW, REPEAT, StoryFacts, classify
from paperd.store.models import Article, Source, Story

UTC = dt.timezone.utc
DAY = dt.date(2026, 12, 18)
T0 = dt.datetime(2026, 12, 18, 6, 0, tzinfo=UTC)


def facts(id, entities, hours=0, day=DAY):
    return StoryFacts(id=id, entities=set(entities),
                      published_at=T0 + dt.timedelta(hours=hours), edition_date=day)


# ------------------------------------------------------------------ verdicts

def test_a_story_never_seen_before_is_new():
    verdict, previous, _, why = classify(facts(1, ["odisha", "mahanadi"]), [])
    assert verdict == NEW and previous is None
    assert "no prior coverage" in why


def test_the_same_event_with_nothing_new_is_a_repeat():
    today = facts(2, ["odisha", "mahanadi", "tribunal"])
    yesterday = facts(1, ["odisha", "mahanadi", "tribunal"], hours=-20)
    verdict, previous, score, _ = classify(today, [yesterday])
    assert verdict == REPEAT, "yesterday's story must not run again unchanged"
    assert previous == 1 and score >= 0.5


def test_a_changed_figure_makes_it_a_followup():
    """A rising toll or a revised rate is new information, not a repeat."""
    today = facts(2, ["odisha", "mahanadi", "tribunal", "#18"])
    yesterday = facts(1, ["odisha", "mahanadi", "tribunal", "#11"], hours=-20)
    verdict, previous, _, why = classify(today, [yesterday])
    assert verdict == FOLLOWUP
    assert "#18" in why


def test_one_new_party_hours_later_is_a_followup():
    """Time alone is not news: it only counts alongside something new."""
    today = facts(2, ["odisha", "mahanadi", "tribunal", "verdict"], hours=0)
    earlier = facts(1, ["odisha", "mahanadi", "tribunal"], hours=-8)
    verdict, _, _, why = classify(today, [earlier])
    assert verdict == FOLLOWUP
    assert "after the last report" in why


def test_the_same_story_a_day_later_is_still_a_repeat():
    """The guard against over-firing: no new information means no new story."""
    today = facts(2, ["odisha", "mahanadi", "tribunal"], hours=0)
    yesterday = facts(1, ["odisha", "mahanadi", "tribunal"], hours=-30)
    verdict, _, _, why = classify(today, [yesterday])
    assert verdict == REPEAT, "a 30-hour gap with nothing new is yesterday's paper"
    assert "nothing new" in why


def test_unrelated_entities_do_not_match():
    today = facts(2, ["sensex", "banking", "rbi"])
    yesterday = facts(1, ["odisha", "mahanadi", "tribunal"], hours=-20)
    verdict, previous, _, _ = classify(today, [yesterday])
    assert verdict == NEW and previous is None


def test_the_best_matching_prior_story_wins():
    today = facts(9, ["mahanadi", "odisha", "tribunal", "verdict"])
    weak = facts(1, ["mahanadi", "odisha"], hours=-30)
    strong = facts(2, ["mahanadi", "odisha", "tribunal", "verdict"], hours=-10)
    verdict, previous, score, _ = classify(today, [weak, strong])
    assert previous == 2 and score == 1.0


# ---------------------------------------------------------------- persistence

def _seed_edition(session, day, rows):
    source = session.scalars(
        __import__("sqlalchemy").select(Source).where(Source.key == "thehindu")
    ).first()
    if source is None:
        source = Source(key="thehindu", name="The Hindu", kind="rss", weight=1.4,
                        authority=0.92, section="national")
        session.add(source); session.flush()
    for i, (title, summary) in enumerate(rows, start=1):
        session.add(Article(
            source_id=source.id, url=f"https://example.in/{day}/{i}",
            canonical_url=f"https://example.in/{day}/{i}", title=title, summary=summary,
            body_text="word " * 120, word_count=120, published_at=T0,
            section="national", raw={"publisher": "thehindu"}, body_status="fetched",
        ))
    session.commit()


def test_enrichment_marks_todays_repeat_of_yesterdays_story(db_url):
    from paperd.cluster.build import build as build_stories
    from paperd.enrich.build import build as build_enrichment
    from paperd.store.db import session_scope

    yesterday = DAY - dt.timedelta(days=1)
    with session_scope(db_url) as session:
        _seed_edition(session, yesterday, [
            ("Mahanadi tribunal reserves order on Odisha water sharing", "Mahanadi Odisha tribunal"),
        ])
        build_stories(session, edition_date=yesterday)
        build_enrichment(session, edition_date=yesterday)

        _seed_edition(session, DAY, [
            ("Mahanadi tribunal reserves order on Odisha water sharing", "Mahanadi Odisha tribunal"),
            ("Sensex closes 480 points higher as banks rally", "Sensex banking RBI"),
        ])
        build_stories(session, edition_date=DAY)
        report = build_enrichment(session, edition_date=DAY)

        assert report.stories == 2
        assert report.repeat == 1, "the Mahanadi story ran yesterday unchanged"
        assert report.new == 1, "the Sensex story is new"
        rows = session.scalars(
            __import__("sqlalchemy").select(Story).where(Story.edition_date == DAY)
        ).all()
        repeat = next(s for s in rows if s.novelty == REPEAT)
        assert repeat.previous_story_id is not None
        assert repeat.entities, "entities must be stored for the editorial stage"


def test_enrichment_is_idempotent(db_url):
    from paperd.cluster.build import build as build_stories
    from paperd.enrich.build import build as build_enrichment
    from paperd.store.db import session_scope

    with session_scope(db_url) as session:
        _seed_edition(session, DAY, [("Odisha assembly passes land records Bill", "Odisha assembly Bill")])
        build_stories(session, edition_date=DAY)
        first = build_enrichment(session, edition_date=DAY)
        second = build_enrichment(session, edition_date=DAY)
        assert (first.new, first.repeat) == (second.new, second.repeat)
