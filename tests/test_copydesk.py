"""Stage 6: boilerplate removal, structure, house style and the cut ladder."""

from __future__ import annotations

import datetime as dt

from paperd.copydesk.clean import clean_paragraphs
from paperd.copydesk.fit import fit, keep_priority
from paperd.copydesk.structure import cut_safe, is_quoted, structure
from paperd.copydesk.style import apply_style

UTC = dt.timezone.utc
DAY = dt.date(2026, 12, 18)


# ------------------------------------------------------------------- cleaning

def test_each_boilerplate_category_is_dropped_with_its_own_reason():
    raw = [
        "NEW DELHI: The Centre approved the scheme.",
        "Officials said the money would reach districts by March.",
        "Also read | Why the scheme matters",
        "Subscribe to our newsletter for more",
        "Follow us on X and share this story",
        "Copyright 2026 The Hindu. All rights reserved.",
        "This article was originally published on 17 December.",
        "Subscribe to continue reading this premium story",
    ]
    cleaned = clean_paragraphs(raw)
    assert cleaned.removed["related_links"] == 1
    assert cleaned.removed["newsletter_cta"] == 1
    assert cleaned.removed["social_furniture"] == 1
    assert cleaned.removed["copyright"] == 1
    assert cleaned.removed["republish_notice"] == 1
    assert cleaned.removed["paywall_teaser"] == 1
    assert cleaned.paywall_teaser is True
    assert len(cleaned.paragraphs) == 2


def test_an_author_bio_needs_both_position_and_affiliation():
    """Spec 8.2's warning: dropping on affiliation alone deletes real copy."""
    story = ["NEW DELHI: The scheme was approved.", "It covers 14 districts.",
             "The outlay is Rs 1,200 crore.", "Work starts in March.",
             "The author is a senior fellow at the Centre for Policy Research."]
    cleaned = clean_paragraphs(story)
    assert cleaned.removed.get("author_bio") == 1
    assert len(cleaned.paragraphs) == 4

    # the same words in the middle are a mention, not a biography
    middle = ["NEW DELHI: The scheme was approved.",
              "The author is a senior fellow at the Centre, said officials.",
              "It covers 14 districts.", "Work starts in March.", "More follows."]
    kept = clean_paragraphs(middle)
    assert "author_bio" not in kept.removed


def test_a_wire_credit_is_compressed_not_deleted():
    """Newspapers credit the agency: '- PTI' at the end is the convention."""
    cleaned = clean_paragraphs([
        "NEW DELHI: The scheme was approved.", "It covers 14 districts.",
        "Reporting by Ramesh; Editing by Suresh. PTI",
    ])
    assert cleaned.credit == "- PTI"
    assert cleaned.removed["wire_credit"] == 1


def test_a_duplicated_lead_is_dropped():
    first = "The Centre approved a scheme covering 14 districts on Thursday."
    cleaned = clean_paragraphs([first, first, "Work starts in March."])
    assert cleaned.removed.get("duplicated_lead") == 1
    assert len(cleaned.paragraphs) == 2


# ------------------------------------------------------------------ structure

def test_dateline_is_lifted_and_byline_is_cleaned():
    out = structure([
        "NEW DELHI: The Centre approved the scheme.",
        "By Ramesh Kumar, senior correspondent, ramesh@example.com",
        "Officials said the money would reach districts by March.",
    ])
    assert out.dateline == "NEW DELHI"
    assert out.paragraphs[0].startswith("The Centre approved")
    assert out.byline == "By Ramesh Kumar"
    assert "@" not in out.byline


def test_first_two_paragraphs_are_always_protected():
    out = structure(["One.", "Two.", "Three.", "Four."])
    assert {0, 1} <= out.protected


def test_a_long_paragraph_is_split_at_a_sentence_boundary():
    long_para = " ".join(f"Sentence number {i} about the scheme and its districts."
                         for i in range(1, 14))
    out = structure([long_para], max_paragraph_words=40)
    assert len(out.paragraphs) > 1
    assert all(len(p.split()) <= 60 for p in out.paragraphs)
    assert out.notes.get("paragraph_split")


def test_an_unbalanced_quotation_is_not_cuttable():
    assert cut_safe('"We will not retreat," she said.') is True
    assert cut_safe('"We will not retreat, she said.') is False
    assert is_quoted('"We will not retreat," the minister said.')


# ---------------------------------------------------------------------- style

def test_style_applies_the_indian_conventions():
    text, changes = apply_style(
        "He claimed 12% of the Rs 120000 crore was spent between 2014-2024 on 17/12/2026.",
        {"percent": {"use_word": True}, "currency": {"symbol": "Rs"},
         "dates": {"format": "%d %B %Y"}},
    )
    assert "12 percent" in text
    assert "Rs 1,20,000 crore" in text, text
    assert "2014\u20132024" in text
    assert "17 December 2026" in text
    assert "said" in text and "claimed" not in text


def test_crore_is_not_rewritten_twice():
    """The first version turned 'crore' into 'croreore'."""
    text, _ = apply_style("A budget of Rs 1.2 crore.", {"currency": {"symbol": "Rs"}})
    assert "croreore" not in text and "1.2 crore" in text


# ------------------------------------------------------------------------ fit

def test_copy_is_cut_to_the_slot_and_keeps_its_ends():
    base = ["NEW DELHI: The Centre approved the scheme on Thursday, clearing Rs 1,200 crore.",
            "Officials said the money would reach districts by March."]
    middle = [f"Background paragraph {i} sets out the history of the scheme, the "
              f"districts it covers and the figures attached to each stage of it."
              for i in range(3, 20)]
    tail = ["The ministry will review progress in March and publish a scorecard."]
    body = base + middle + tail

    from paperd.layout.grid import wpc

    out = fit(body, 8, preserve=False)   # 8 ci at the measured words-per-inch
    assert out.target_words == 8 * wpc()
    assert abs(out.words - out.target_words) / out.target_words <= 0.15
    assert out.paragraphs[0] == base[0]
    assert out.paragraphs[-1] == tail[0], "a closing decision must survive the cuts"
    assert "paragraph" in out.cuts


def test_a_short_slot_pulls_from_the_same_story():
    out = fit(["One short paragraph about the scheme."], 20, preserve=False,
              reserve=["A second paragraph from another outlet covering the same event.",
                       "A third paragraph from the same story."])
    assert "filled_from_cluster" in out.cuts
    assert len(out.paragraphs) > 1


def test_an_uncuttable_body_does_not_spin_and_is_reported():
    """One paragraph with unbalanced quotes cannot be trimmed: say so, do not loop."""
    out = fit(['"An unbalanced quotation that never closes, with many words in it. ' * 30],
              2, preserve=False)
    assert out.words > out.target_words
    assert out.composer_notes, "the composer must be told the slot overflows"


def test_first_paragraph_outranks_a_middle_one():
    first = keep_priority(0, 6, "NEW DELHI: The scheme was approved.")
    middle = keep_priority(3, 6, "Background about the scheme.")
    assert first > middle


def test_the_copy_is_left_whole_by_default():
    """The operator's rule: keep the words, size the slot to the story.

    Preserving is the default, so a 900-word story in a 200-word slot keeps all
    900 words and asks the composer for more room instead of losing paragraphs.
    """
    body = [f"Paragraph {i} of the story, with its own details and figures."
            for i in range(1, 40)]
    words = sum(len(p.split()) for p in body)

    out = fit(body, 6)                  # 210 words of space for a ~400 word story
    assert out.words == words, "nothing may be dropped in preserve mode"
    assert not out.cuts
    assert out.need_space if hasattr(out, "need_space") else True
    assert out.composer_notes and "grow the slot" in out.composer_notes[0]


def test_a_story_longer_than_its_slot_is_never_trimmed():
    """The operator's rule: the article is set as written, whatever the slot says.

    A 900-word story in a 200-word slot keeps all 900 words and the run reports
    that the slot must grow. Nothing is dropped, ever.
    """
    body = [f"Paragraph {i} of the story with its own facts and figures."
            for i in range(1, 50)]
    words = sum(len(p.split()) for p in body)

    out = fit(body, 6)                      # 210 words of space, ~470 of copy
    assert out.words == words
    assert out.cuts == []
    assert out.composer_notes and "grow the slot" in out.composer_notes[0]


def test_a_credit_glued_to_a_sentence_is_stripped_not_kept():
    """'…in West Bengal. Photo Credit: Coal Ministry' survived the anchored rule."""
    cleaned = clean_paragraphs([
        "Rescuers reached the mine in West Bengal. Photo Credit: Coal Ministry",
        "7c5adc01-0418-414e-a9c9-40bcd9f1511e.jpg",
        "Real copy follows here.",
    ])
    assert cleaned.paragraphs == [
        "Rescuers reached the mine in West Bengal.", "Real copy follows here."]
    assert cleaned.removed["image_credit"] == 1
    assert cleaned.removed["asset_url"] == 1
