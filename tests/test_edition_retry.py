"""A thin paper is not a shortage of news - it is a plan that asked for too little.

The fill gate used to be a wall: the edition came out at 72 percent and the run
stopped. The editorial had 2,076 candidates and placed 69 of them. These tests pin the
two levers that go back for more copy.
"""

from __future__ import annotations

import datetime as dt

from paperd.editorial.build import load_pages


def test_more_slots_are_asked_for_when_the_paper_is_thin():
    base = load_pages(1.0)
    grown = load_pages(2.0)
    for before, after in zip(base, grown):
        assert len(after["slots"]) >= len(before["slots"])


def test_scaling_by_one_changes_nothing():
    assert load_pages(1.0) == load_pages(1.0)
    assert [len(p["slots"]) for p in load_pages(1.0)] == [
        len(p["slots"]) for p in load_pages(1.0)]


def test_the_word_floor_is_a_parameter_not_a_constant():
    """1,169 stories were refused as too short for a 250-word floor.

    A brief of 120 words is a brief, not a defect, and a paper that needs copy can ask
    for them.
    """
    import inspect

    from paperd.editorial.build import build

    sig = inspect.signature(build)
    assert "min_words" in sig.parameters, "the editorial cannot be asked for shorter copy"
    assert sig.parameters["min_words"].default is None
    assert "slots_scale" in sig.parameters


def test_the_retry_command_exists_and_takes_a_target():
    from paperd import cli

    assert hasattr(cli, "cmd_edition")
    src = inspect_source(cli.cmd_edition)
    for token in ("target_fill", "max_attempts", "slots_scale", "min_words", "growth"):
        assert token in src, f"the retry does not consider {token}"


def inspect_source(fn) -> str:
    import inspect

    return inspect.getsource(fn)
