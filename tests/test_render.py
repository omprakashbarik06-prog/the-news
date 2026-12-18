"""Stage 9: the page model drawn as an A3 PDF."""

from __future__ import annotations

import pdfplumber

from paperd.render.fonts import register_all
from paperd.render.pdf import render

MODEL = {
    "edition": "2026-12-18",
    "pages": [
        {
            "page": 1, "section": "front", "template": "front_single_lead",
            "folio": "Bengaluru \u00b7 FRONT \u00b7 1", "colour": "#111111",
            "boxes": [{
                "story_id": 1, "slot": "s1", "shape": "lead5", "cols": 5,
                "rows_in": 6.0, "ci": 20.0, "kind": "lead",
                "headline": "Bengal mine blast: toll rises to 36",
                "size": 34, "lines": ["Bengal mine blast:", "toll rises to 36"],
                "byline": "", "signed": False, "dateline": "ASANSOL",
                "devices": ["oversized_quote_mark"], "words": 700,
                "text": "The first paragraph of the story, set in a column.\n\n"
                        "The second paragraph follows it down the column.",
            }],
        },
        {
            "page": 2, "section": "national", "template": "news_three_col",
            "folio": "Bengaluru \u00b7 NATIONAL \u00b7 2", "colour": "#1f3a5f",
            "boxes": [{
                "story_id": 2, "slot": "s1", "shape": "col3", "cols": 3,
                "rows_in": 5.0, "ci": 12.0, "kind": "standard",
                "headline": "Parliament passes the Bill",
                "size": 18, "lines": ["Parliament passes the Bill"],
                "byline": "By R. Kumar", "signed": True, "dateline": "",
                "devices": [], "words": 420,
                "text": "Copy for the second page story, also in a column.",
            }],
        },
    ],
}


def test_the_edition_renders_as_a_broadsheet_pdf(tmp_path):
    out = tmp_path / "edition.pdf"
    report = render(MODEL, out)

    assert out.exists() and out.stat().st_size > 1000
    assert report.pages == 2
    assert report.drawn_boxes == 2

    with pdfplumber.open(out) as pdf:
        assert len(pdf.pages) == 2
        # an Indian broadsheet: 380 x 545 mm = 1077 x 1545 pt
        assert round(pdf.pages[0].width) == 1077
        assert round(pdf.pages[0].height) == 1545
        first = pdf.pages[0].extract_text() or ""
        assert "Bengaluru" in first and "FRONT" in first
        assert "toll rises to 36" in first
        assert "ASANSOL" in first, "the dateline must be set"
        second = pdf.pages[1].extract_text() or ""
        assert "By R. Kumar" in second, "an op-ed style byline must be set"


def test_an_unsigned_editorial_sets_no_byline(tmp_path):
    model = {"pages": [{
        "page": 9, "section": "editorial", "folio": "Bengaluru \u00b7 EDITORIAL \u00b7 9",
        "colour": "#5c3a2e",
        "boxes": [{
            "story_id": 3, "slot": "s1", "cols": 2, "ci": 18.0, "kind": "standard",
            "headline": "The cost of delay", "size": 18, "lines": ["The cost of delay"],
            "byline": "", "signed": False, "dateline": "", "devices": ["no_byline"],
            "words": 600, "text": "An unsigned editorial runs without a byline.",
        }],
    }]}
    out = tmp_path / "ed.pdf"
    render(model, out)
    with pdfplumber.open(out) as pdf:
        text = pdf.pages[0].extract_text() or ""
        assert "The cost of delay" in text
        assert "By " not in text


def test_a_box_taller_than_the_page_is_reported_not_drawn_off_it(tmp_path):
    model = {"pages": [{
        "page": 1, "section": "front", "folio": "FRONT \u00b7 1", "colour": "#111",
        "boxes": [{
            "story_id": 1, "slot": "s1", "cols": 1, "ci": 120.0, "kind": "lead",
            "headline": "A very long live blog", "size": 34,
            "lines": ["A very long live blog"], "devices": [], "words": 4000,
            "text": "Copy.",
        }],
    }]}
    out = tmp_path / "tall.pdf"
    report = render(model, out)
    assert report.overflow_boxes, "an unprintable box must be reported"
    assert "frame has" in report.overflow_boxes[0]


def test_every_role_resolves_to_a_font():
    resolved = register_all()
    assert set(resolved) == {"serif_body", "serif_bold", "serif_italic",
                             "display", "sans_label", "sans_bold", "masthead"}
    assert all(r.name for r in resolved.values())


def test_the_masthead_is_set_in_the_blackletter_face(tmp_path):
    """The nameplate is the one ornamental piece of type in the paper."""
    out = tmp_path / "mast.pdf"
    render(MODEL, out)
    with pdfplumber.open(out) as pdf:
        chars = pdf.pages[0].chars
        assert chars, "the page must have type on it"
        # Select by SIZE, which the renderer sets and no font can change.
        # Matching on the face broke on the CI runner, where the headlines fall back to
        # Times-Bold and matched the same filter - the test then read the headline and
        # the nameplate interleaved. Matching on position caught the headline instead,
        # because a blackletter's glyph box sits lower than a serif headline's.
        biggest = max(c["size"] for c in chars)
        masthead = [c for c in chars if abs(c["size"] - biggest) < 0.5]
        assert masthead, "the masthead must be drawn on page 1"
        text = "".join(c["text"] for c in sorted(masthead, key=lambda c: c["x0"]))
        assert text.replace(" ", "").upper() == "THENEWS", text


def test_the_masthead_appears_only_on_page_one(tmp_path):
    out = tmp_path / "mast2.pdf"
    render(MODEL, out)
    with pdfplumber.open(out) as pdf:
        big_on_two = [c for c in pdf.pages[1].chars
                      if any(f in c["fontname"] for f in ("Pirata", "Unifraktur"))]
        assert not big_on_two, "a masthead belongs on page 1 only"


def test_a_licensed_masthead_drops_in_without_a_code_change():
    """Engravers' Old English BT is commercial, so the chain looks for it first.

    The point of the test is that buying the font is a file drop: the paths are
    already wired, and the resolver falls through to the OFL stand-in until then.
    """
    from paperd.render.fonts import CHAINS

    chain = [name for name, path in CHAINS["masthead"] if path]
    assert any("EngraversOldEnglishBT" in path for path in chain), chain
    assert any("PirataOne" in path for path in chain), "the stand-in must still be there"


def test_the_copy_runs_to_the_bottom_margin(tmp_path):
    """A newspaper sets the last line on the bottom margin, not in white space.

    Vertical justification loosens the leading so the column lands there. Before it,
    every page ended in a gap of several inches.
    """
    import pymupdf

    # enough copy to reach the margin: a box far shorter than its frame cannot be
    # justified without absurd leading, and that limit is deliberate
    body = "\n\n".join(" ".join(["word"] * 60) for _ in range(24))
    model = {"pages": [{"page": 1, "section": "front", "folio": "FRONT \u00b7 1",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 5, "ci": 70.0,
                                   "kind": "standard", "headline": "A full page of copy",
                                   "size": 18, "lines": ["A full page of copy"],
                                   "devices": [], "words": 1440, "text": body}]}]}
    out = tmp_path / "just.pdf"
    render(model, out)
    doc = pymupdf.open(out)
    page = doc[0]
    margin = page.rect.height - 16 * 72 / 25.4
    blocks = [b for b in page.get_text("blocks")
              if b[4].strip() and not b[4].strip().isdigit()]
    lowest = max(b[3] for b in blocks)
    assert abs(margin - lowest) < 30, (
        f"body ends {margin - lowest:.0f}pt from the bottom margin")


def test_a_story_with_a_picture_draws_it(tmp_path):
    """The picture sits under the headline, with its credit beneath."""
    from PIL import Image

    photo = tmp_path / "photo.png"
    Image.new("RGB", (800, 500), (70, 90, 120)).save(photo)

    model = {"pages": [{"page": 1, "section": "front", "folio": "FRONT \u00b7 1",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 6, "ci": 60.0,
                                   "kind": "lead", "headline": "A story with a picture",
                                   "size": 34, "lines": ["A story with a picture"],
                                   "devices": ["photo"], "words": 900,
                                   "text": "Body copy for the story.",
                                   "image_path": str(photo),
                                   "image_credit": "Photo: The Hindu",
                                   "image_caption": ""}]}]}
    out = tmp_path / "pic.pdf"
    render(model, out)
    with pdfplumber.open(out) as pdf:
        page = pdf.pages[0]
        assert page.images, "the picture must be placed on the page"
        text = page.extract_text() or ""
        assert "Photo: The Hindu" in text, "an uncredited photo cannot run"


def test_a_held_picture_says_so_rather_than_showing_a_stock_photo(tmp_path):
    model = {"pages": [{"page": 1, "section": "front", "folio": "FRONT \u00b7 1",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 4, "ci": 40.0,
                                   "kind": "standard", "headline": "Held picture",
                                   "size": 21, "lines": ["Held picture"],
                                   "devices": ["photo"], "words": 500,
                                   "text": "Body copy.",
                                   "image_path": "/nope/missing.jpg",
                                   "image_credit": "Photo: Agencies"}]}]}
    out = tmp_path / "held.pdf"
    render(model, out)
    with pdfplumber.open(out) as pdf:
        text = pdf.pages[0].extract_text() or ""
        assert "held" in text.lower(), "a missing picture must be declared, not faked"
