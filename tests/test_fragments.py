"""A headline with nothing under it is not a story.

One edition printed seven of them in a row across the foot of page 1: a bold headline,
white space, the next headline. The copy had been cleaned down to feed furniture - "K &
K - / - 51 -", "photograph held" - which survived the paragraph split because it looks
like prose, and the copydesk's guard only asked whether ANYTHING had survived. Eight
words is not empty, so the slot was kept, sized to half a column-inch, and set.
"""

from __future__ import annotations

from paperd.copydesk.clean import clean_paragraphs


def test_page_furniture_is_stripped():
    for line in ("K & K - / - 51 -", "photograph held", "photograph not available",
                 "- / - 51 -"):
        cleaned = clean_paragraphs([line], total=1)
        assert cleaned.paragraphs == [], f"{line!r} survived as copy"
        assert cleaned.removed.get("page_furniture")


def test_real_copy_is_not_mistaken_for_furniture():
    line = "The ministry said on Friday that the scheme will cover twelve districts."
    cleaned = clean_paragraphs([line], total=1)
    assert cleaned.paragraphs == [line]


def test_a_fragment_under_the_minimum_is_not_a_story():
    """The rule the copydesk applies after cleaning."""
    from paperd.copydesk.build import MIN_SETTABLE_WORDS

    assert MIN_SETTABLE_WORDS >= 20, "a headline is not a settable body"
    fragment = "Trump says to meet North Korea's Kim Jong Un sometime next year"
    assert len(fragment.split()) < MIN_SETTABLE_WORDS
    real = " ".join(["word"] * 40)
    assert len(real.split()) >= MIN_SETTABLE_WORDS
