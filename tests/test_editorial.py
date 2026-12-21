"""Stage 5: filters, the score, the allocator and its front-page rules."""

from __future__ import annotations

import datetime as dt

import pytest

from paperd.editorial.allocate import Candidate, allocate, check_front_page
from paperd.editorial.filters import Candidate as FilterCandidate, why_unprintable
from paperd.editorial.score import (
    Scorable, prominence, recency, score_story,
)

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 18, 9, 0, tzinfo=UTC)

PAGES = [
    {"page": 1, "name": "Front", "desks": ["any"], "net_ci": 60, "items": 3, "slots": [18, 9, 9]},
    {"page": 2, "name": "National", "desks": ["national"], "net_ci": 40, "items": 2, "slots": [20, 20]},
    {"page": 3, "name": "Business", "desks": ["business"], "net_ci": 20, "items": 1, "slots": [20]},
]


def cand(id, score, section="national", source="thehindu", hours=1, headline="", entities=()):
    return Candidate(story_id=id, score=score, section=section, source_key=source,
                     published_at=NOW - dt.timedelta(hours=hours),
                     headline=headline or f"Story {id}",
                     entities=frozenset(entities))


# ------------------------------------------------------------------- filters

def test_repeats_and_short_bodies_are_dropped_with_a_reason():
    base = dict(headline="Odisha passes land Bill", summary="", body_words=400,
                published_at=NOW, language="en", url="https://example.in/a")
    assert why_unprintable(FilterCandidate(story_id=1, **base)) is None

    reason, _ = why_unprintable(FilterCandidate(story_id=2, **{**base, "novelty": "repeat"}))
    assert reason == "repeat_of_previous_edition"

    reason, detail = why_unprintable(FilterCandidate(story_id=3, **{**base, "body_words": 90}))
    assert reason == "body_too_short" and "90" in detail

    assert why_unprintable(FilterCandidate(story_id=4, **{**base, "published_at": None}))[0] \
        == "no_publication_date"
    assert why_unprintable(FilterCandidate(story_id=5, **{**base, "language": "hi"}))[0] \
        == "language_not_english"


def test_clickbait_and_press_releases_are_dropped():
    base = dict(summary="", body_words=400, published_at=NOW, language="en", url="u")
    assert why_unprintable(FilterCandidate(
        story_id=1, headline="You won't believe what this MLA did", **base))[0] == "clickbait_headline"
    assert why_unprintable(FilterCandidate(
        story_id=2, headline="Company announces results", summary="Press release from the firm",
        body_words=400, published_at=NOW, language="en", url="u"))[0] == "commercial_content"


def test_suppressed_urls_are_dropped():
    c = FilterCandidate(story_id=1, headline="x", body_words=400, published_at=NOW,
                        url="https://blocked.example/story")
    assert why_unprintable(c, suppressed=["blocked.example"])[0] == "suppressed"


# --------------------------------------------------------------------- score

def test_recency_decays_and_prominence_saturates():
    assert recency(NOW, NOW, 8) == pytest.approx(1.0)
    assert recency(NOW - dt.timedelta(hours=8), NOW, 8) == pytest.approx(0.3679, abs=1e-3)
    assert recency(NOW - dt.timedelta(days=2), NOW, 8) < 0.01
    # log(1+1)/log(41): a single-outlet story still scores above zero, which is
    # the spec's formula - it is only *far* below a 40-outlet story
    assert prominence(1) == pytest.approx(0.1867, abs=1e-3)
    assert prominence(40) == pytest.approx(1.0, abs=1e-6)
    assert prominence(400) == pytest.approx(1.0, abs=1e-6)


def test_the_spec_example_scores_as_the_spec_says():
    """Spec 7.2: a Parliament story, 3h old, 12 outlets, high authority, India
    national, unseen, cleanly on the national desk scores about 0.895."""
    s = score_story(Scorable(
        story_id=1, headline="Parliament passes the Bill", section="national",
        authority=0.90, outlets=12, body_words=600,
        published_at=NOW - dt.timedelta(hours=3), novelty="new",
        section_confidence=0.95, rights="full_text",
    ), now=NOW)
    assert 0.83 < s.total < 0.93, s.total
    assert set(s.parts) == {"authority", "recency", "prominence", "locale", "novelty", "desk_fit"}


def test_penalties_are_subtracted_and_reported_separately():
    clean = score_story(Scorable(story_id=1, section="national", authority=0.9, outlets=5,
                                 body_words=600, published_at=NOW, novelty="new",
                                 section_confidence=0.9), now=NOW)
    paywalled = score_story(Scorable(story_id=2, section="national", authority=0.9, outlets=5,
                                     body_words=600, published_at=NOW, novelty="new",
                                     section_confidence=0.9, rights="headline_link"), now=NOW)
    assert paywalled.total < clean.total
    assert "paywalled_full_text" in paywalled.penalties
    assert "paywalled_full_text" not in clean.penalties


def test_a_repeat_scores_zero_on_novelty():
    repeat = score_story(Scorable(story_id=1, section="national", novelty="repeat"), now=NOW)
    assert repeat.parts["novelty"] == 0.0


# ---------------------------------------------------------------- allocation

def test_greedy_places_the_best_story_per_column_inch_first():
    plan = allocate([cand(1, 0.9), cand(2, 0.8, source="toi"), cand(3, 0.7, source="mint")],
                    PAGES, now=NOW, sizing={"mode": "fixed"})
    first = plan.placements[0]
    assert first.page == 1 and first.slot == 0 and first.story_id == 1
    assert first.target_ci == 18


def test_a_desk_cap_stops_one_desk_flooding_the_paper():
    candidates = [cand(i, 0.9, section="national", source=f"s{i}") for i in range(1, 9)]
    plan = allocate(candidates, PAGES, now=NOW, policy={"desk_caps": {"national": 2}})
    assert sum(1 for p in plan.placements if p.section == "national") <= 2
    assert any(r.reason == "desk_cap_reached" for r in plan.rejections)


def test_one_page_never_carries_two_reports_of_the_same_event():
    """The measured defect: page 1 led with two Bengal mine-explosion live blogs."""
    plan = allocate([
        cand(1, 0.9, headline="Bengal mine explosion HIGHLIGHTS: 18 bodies recovered"),
        cand(2, 0.88, headline="Bengal mine explosion LIVE updates: PM holds meeting"),
        cand(3, 0.5, section="world", source="bbc", headline="EU agrees new budget"),
    ], PAGES, now=NOW)
    front = [p.story_id for p in plan.placements if p.page == 1]
    assert not (1 in front and 2 in front), "the same event cannot fill two slots"


def test_at_most_one_business_or_sport_story_above_the_fold():
    plan = allocate([
        cand(1, 0.95, section="business", headline="Sensex closes 480 points higher"),
        cand(2, 0.94, section="sport", headline="India win the series"),
        cand(3, 0.60, section="national", source="toi", headline="Parliament passes Bill"),
    ], PAGES, now=NOW)
    above = [p for p in plan.placements if p.page == 1 and p.above_fold]
    assert sum(1 for p in above if p.section in {"business", "sport"}) <= 1


def test_a_story_is_placed_at_most_once():
    plan = allocate([cand(i, 0.9 - i / 100, source=f"s{i}") for i in range(1, 10)],
                    PAGES, now=NOW)
    ids = [p.story_id for p in plan.placements]
    assert len(ids) == len(set(ids))


def test_every_unplaced_story_comes_back_with_a_reason():
    candidates = [cand(i, 0.5, section="national", source=f"s{i}") for i in range(1, 12)]
    plan = allocate(candidates, PAGES, now=NOW)
    placed = {p.story_id for p in plan.placements}
    rejected = {r.story_id for r in plan.rejections}
    assert placed | rejected == {c.story_id for c in candidates}
    assert all(r.reason for r in plan.rejections)


def test_front_page_rules_are_checked_not_assumed():
    plan = allocate([cand(1, 0.9, section="business", headline="Sensex ends higher"),
                     cand(2, 0.8, section="business", source="toi", headline="Rupee slips")],
                    PAGES, now=NOW)
    by_id = {1: cand(1, 0.9, section="business", headline="Sensex ends higher"),
             2: cand(2, 0.8, section="business", source="toi", headline="Rupee slips")}
    problems = check_front_page(plan, by_id, now=NOW)
    assert any("desks on page 1" in p for p in problems)


def test_slots_are_sized_to_the_story_not_the_template():
    """A 1,400-word story gets the inches it needs; a 200-word one gets a brief."""
    from paperd.editorial.allocate import slot_ci

    long_story = cand(1, 0.9)
    long_story.body_words = 1400
    brief = cand(2, 0.8, source="toi")
    brief.body_words = 180

    # no ceiling: the copy is never trimmed, so the slot must hold the story - and it
    # must be measured with the words a column-inch actually holds, not the 35 this
    # test used to pin. 1400 words at 35 was 40 inches; at the measured 23 it is 61.
    from paperd.layout.grid import wpc

    assert slot_ci(long_story, sizing={"mode": "story"}) == round(1400 / wpc(), 1)
    assert slot_ci(brief, sizing={"mode": "story", "min_ci": 4}) == round(180 / wpc(), 1)


def test_a_story_longer_than_a_page_is_placed_not_rejected():
    """The operator's rule: carry it over to the next page and grow the paper.

    A 3,900-word live blog needs 113 column inches and an A3 page holds about 84.
    It is placed anyway, marked as continuing, and the page count rises - it is
    neither cut nor thrown away.
    """
    long_story = cand(1, 0.9, headline="Bengal mine explosion HIGHLIGHTS")
    long_story.body_words = 3900
    plan = allocate([long_story], PAGES, now=NOW)

    assert [p.story_id for p in plan.placements] == [1], "the story must run"
    # The page holds what it holds; the rest is spill, carried to the next page.
    # This used to assert target_ci > net_ci - the whole story's size recorded against
    # a page that cannot hold it, which is what the renderer then clipped.
    first = plan.placements[0]
    assert first.target_ci <= PAGES[0]["net_ci"], "a page cannot hold more than it has"
    assert first.spill_ci > 0, "the rest of the story must be carried, not dropped"
    assert first.target_ci + first.spill_ci > PAGES[0]["net_ci"]
    assert not any(r.reason == "longer_than_a_page" for r in plan.rejections)
    assert plan.continuations, "the spill must be reported"
    assert plan.pages_required > 1, "a 113-inch story cannot fit on one page"


def test_the_page_count_is_an_output_not_an_assumption():
    """Eight pages is a template. Copy that needs more grows the paper."""
    stories = []
    for i in range(1, 7):
        story = cand(i, 0.9 - i / 100, source=f"s{i}", headline=f"Story {i}")
        story.body_words = 1400            # 40 ci each
        stories.append(story)
    plan = allocate(stories, PAGES, now=NOW)
    assert plan.pages_required >= 3, f"240 ci of copy needs 3+ pages, got {plan.pages_required}"


def test_a_live_blog_is_not_a_story():
    """Twelve running files came to 36,000 words; the largest was 17,687.

    A live blog carries every timestamped update of the day end to end. One of them
    needs six pages of a fixed sixteen-page paper and blocked twenty other stories from
    finding a place. It is a file that is still being written, not an article.
    """
    import datetime as dt

    from paperd.editorial.filters import Candidate, why_unprintable

    def cand(headline: str, words: int, url: str = "https://example.invalid/a"):
        return Candidate(story_id=1, headline=headline, summary="", body_words=words,
                         has_body=True, language="en", url=url,
                         published_at=dt.datetime.now(dt.timezone.utc))

    reason = why_unprintable(cand("Sensex today | Stock Market Live Updates", 10209))
    assert reason and reason[0] == "live_blog"

    # a report called "highlights" is a report
    assert why_unprintable(cand("Match highlights: India beat Australia", 320)) is None

    # a long piece that is not a live blog is left alone
    assert why_unprintable(cand("The long read: how a city ran dry", 4000)) is None

    # the marker alone is not enough: a short live-update note still prints
    assert why_unprintable(cand("Live updates: cyclone warning issued", 400)) is None
