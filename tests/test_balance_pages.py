"""A section with two planned pages must appear on both.

The greedy pass fills a section's first page before its second sees anything. On a day
when sport filed exactly one page's worth, page 14 printed as a blank sheet carrying
"No sport copy was filed for this page today" - true, and not what the plan asked for.
"""

from __future__ import annotations

from paperd.editorial.allocate import Placement, Plan, _balance_shared_pages


def _plan(placements: list[Placement]) -> Plan:
    plan = Plan()
    plan.placements = placements
    return plan


def _p(page: int, story: int, score: float = 1.0, section: str = "sport") -> Placement:
    return Placement(page=page, slot=0, story_id=story, section=section,
                     target_ci=10.0, score=score)


def test_a_thin_section_still_reaches_its_second_page():
    plan = _plan([_p(13, 1, 0.9), _p(13, 2, 0.8), _p(13, 3, 0.7), _p(13, 4, 0.6)])
    pages = [{"page": 13, "section": "sport"}, {"page": 14, "section": "sport"}]

    moved = _balance_shared_pages(plan, pages)

    assert moved == 1
    on_14 = [p for p in plan.placements if p.page == 14]
    assert len(on_14) == 1, "the empty page got nothing"
    assert on_14[0].story_id == 4, "the lowest-scoring story moved, not the lead"
    assert len([p for p in plan.placements if p.page == 13]) == 3


def test_a_section_with_one_page_is_left_alone():
    plan = _plan([_p(9, 1), _p(9, 2)])
    pages = [{"page": 9, "section": "world"}]
    assert _balance_shared_pages(plan, pages) == 0


def test_it_never_empties_the_donor_page():
    """One story cannot fill two pages. It stays where it is."""
    plan = _plan([_p(13, 1, 0.9)])
    pages = [{"page": 13, "section": "sport"}, {"page": 14, "section": "sport"}]
    assert _balance_shared_pages(plan, pages) == 0
    assert [p.page for p in plan.placements] == [13]


def test_both_pages_of_a_full_section_are_untouched():
    plan = _plan([_p(13, i) for i in range(1, 9)] + [_p(14, i) for i in range(9, 13)])
    pages = [{"page": 13, "section": "sport"}, {"page": 14, "section": "sport"}]
    assert _balance_shared_pages(plan, pages) == 0
