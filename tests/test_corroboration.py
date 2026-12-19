"""Three newspapers running one wire are ONE account of the event.

The story's `corroboration` counts distinct publishers, which is the right signal for
prominence - how many mastheads carried it. It is the wrong signal for confidence: a
syndicated wire story republished five times tells the paper an event is better
verified than it is. `independent` counts the accounts, not the mastheads.
"""

from __future__ import annotations

from paperd.cluster.stories import ArticleView, independent_origins

WIRE = 0b1010101010101010
OTHER = 0b1111000011110000


def _view(i: int, publisher: str, simhash: int, title: str = "Centre approves scheme",
          authority: float = 0.8) -> ArticleView:
    return ArticleView(id=i, title=title, publisher=publisher, authority=authority,
                       simhash=simhash, tokens=frozenset(title.lower().split()))


def test_one_wire_republished_is_one_account():
    members = [_view(1, "Reuters", WIRE, authority=0.9),
               _view(2, "The Hindu", WIRE),
               _view(3, "Mint", WIRE)]
    assert independent_origins(members) == 1


def test_an_original_report_is_a_second_account():
    members = [_view(1, "Reuters", WIRE, authority=0.9),
               _view(2, "The Hindu", WIRE),
               _view(3, "Indian Express", OTHER, title="Cabinet clears the scheme")]
    assert independent_origins(members) == 2


def test_two_pieces_from_one_newsroom_are_not_two_accounts():
    """The same publisher talking twice is not independent corroboration."""
    members = [_view(1, "The Hindu", WIRE),
               _view(2, "The Hindu", OTHER, title="Cabinet clears the scheme")]
    assert independent_origins(members) == 1


def test_it_never_exceeds_the_number_of_publishers():
    """Guards the accounting: confidence cannot be higher than coverage."""
    members = [_view(1, "A", WIRE), _view(2, "A", OTHER), _view(3, "A", 0b1)]
    assert independent_origins(members) <= 1


def test_a_story_with_no_publisher_still_counts_as_one():
    assert independent_origins([_view(1, "", WIRE)]) == 1
    assert independent_origins([]) == 0
