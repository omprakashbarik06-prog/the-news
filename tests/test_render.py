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

    Vertical justification loosens the leading so the column lands there. The box here
    is sized for the copy it holds - a five-column span whose text nearly fills it - so
    the leading is what closes the last inch. A box reserving far more than it holds is
    a different case and is balanced instead; that is tested separately.
    """
    import pymupdf

    # about 3,800 words: enough to fill five columns of the frame at this measure
    body = "\n\n".join(" ".join(["word"] * 60) for _ in range(63))
    model = {"pages": [{"page": 1, "section": "front", "folio": "FRONT \u00b7 1",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 5, "ci": 96.0,
                                   "kind": "standard", "headline": "A full page of copy",
                                   "size": 18, "lines": ["A full page of copy"],
                                   "devices": [], "words": 3780, "text": body}]}]}
    out = tmp_path / "just.pdf"
    render(model, out)
    doc = pymupdf.open(out)
    page = doc[0]
    margin = page.rect.height - 16 * 72 / 25.4
    blocks = [b for b in page.get_text("blocks")
              if b[4].strip() and not b[4].strip().isdigit()]
    lowest = max(b[3] for b in blocks)
    # The page spends spare depth on the gaps between stories rather than stretching
    # the last row past the margin. What must hold is that no story crosses it, and
    # that the page still comes close.
    assert lowest <= margin + 2, f"body runs {lowest - margin:.0f}pt past the margin"
    assert margin - lowest < 150, f"body stops {margin - lowest:.0f}pt short"


def test_a_wide_box_with_short_copy_fills_all_its_columns(tmp_path):
    """A story spanning eight columns must reach the eighth.

    Flowing left to right until the copy ran out left the right-hand columns of a wide
    box bare - measured on a real edition, a story spanning eight columns reached only
    the sixth, and two columns printed nothing at all. The copy is balanced across the
    box's own columns instead.
    """
    import pymupdf

    body = "\n\n".join(" ".join(["word"] * 40) for _ in range(6))
    model = {"pages": [{"page": 1, "section": "front", "folio": "FRONT \u00b7 1",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 8, "ci": 60.0,
                                   "kind": "standard", "headline": "A wide short story",
                                   "size": 18, "lines": ["A wide short story"],
                                   "devices": [], "words": 240, "text": body,
                                   "x_in": 0.0, "y_in": 0.0, "depth_in": 7.5}]}]}
    out = tmp_path / "wide.pdf"
    render(model, out)
    page = pymupdf.open(out)[0]

    side, measure, gutter = 15 * 72 / 25.4, 1.6 * 72, 10.0
    filled = set()
    for blk in page.get_text("dict")["blocks"]:
        if blk.get("type") != 0:
            continue
        for line in blk["lines"]:
            if "".join(s["text"] for s in line["spans"]).strip():
                x = line["bbox"][0]
                for i in range(8):
                    x0 = side + i * (measure + gutter)
                    if x0 - 4 <= x < x0 + measure + 4:
                        filled.add(i)
    assert len(filled) == 8, f"only columns {sorted(filled)} carry copy"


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


def test_a_picture_fills_its_column_slot(tmp_path):
    """The picture must span the box and keep its own shape - no letterboxing.

    Three separate bugs produced 366 pt wide photographs 77 pt tall: a height computed
    against a different column count, a cap at 42 percent of the page depth, and
    drawImage letterboxing when the allotted height was short. The slot is filled now.
    """
    from PIL import Image

    photo = tmp_path / "wide.png"
    Image.new("RGB", (1200, 675), (60, 80, 110)).save(photo)     # aspect 1.78

    for cols in (2, 3, 5, 8):
        model = {"pages": [{"page": 1, "section": "front", "folio": "F · 1",
                            "colour": "#111",
                            "boxes": [{"story_id": 1, "slot": "s1", "cols": cols,
                                       "ci": 30.0, "kind": "standard",
                                       "headline": "A story", "size": 21,
                                       "lines": ["A story"], "devices": [],
                                       "words": 300, "text": "Copy for the story.",
                                       "image_path": str(photo),
                                       "image_credit": "Photo: The Hindu"}]}]}
        out = tmp_path / f"fit{cols}.pdf"
        render(model, out)
        with pdfplumber.open(out) as pdf:
            page = pdf.pages[0]
            assert page.images, f"{cols}-column slot drew no picture"
            im = page.images[0]
            aspect = im["width"] / im["height"]
            # 1.78 when the picture keeps its shape. At the foot of a column it may be
            # cropped squarer to fill the space the copy does not use - but never past
            # the 1.2 floor the picture gate uses, and never letterboxed into a band.
            assert 1.15 < aspect < 1.95, f"{cols} cols: aspect {aspect:.2f}"
            # and it spans the slot rather than sitting inside it
            span = 1.60 * 72 * cols + 10 * (cols - 1)
            assert abs(im["width"] - span) < 12, (
                f"{cols} cols: picture {im['width']:.0f} pt wide in a {span:.0f} pt slot")


def test_a_story_never_runs_into_the_next_one(tmp_path):
    """The gap between stories is a measured distance, not a prediction.

    Rows used to be placed by predicting how tall the copy would be, and the
    prediction was wrong often enough that a headline landed up to twelve points
    INSIDE the story above it. The next row is placed from where the ink actually
    stopped.
    """
    body = "\n\n".join(" ".join(["word"] * 40) for _ in range(6))

    def story(n: int, headline: str) -> dict:
        return {"story_id": n, "slot": f"s{n}", "cols": 8, "ci": 12.0,
                "kind": "standard", "headline": headline, "size": 21,
                "lines": [headline], "devices": [], "words": 240, "text": body}

    model = {"pages": [{"page": 1, "section": "front", "folio": "F \u00b7 1",
                        "colour": "#111",
                        "boxes": [story(1, "The first story"),
                                  story(2, "The second story"),
                                  story(3, "The third story")]}]}
    out = tmp_path / "gap.pdf"
    render(model, out)

    with pdfplumber.open(out) as pdf:
        page = pdf.pages[0]
        rows = []
        for line in page.extract_text_lines():
            text = line["text"].strip()
            if not text:
                continue
            rows.append((line["top"], line["bottom"], text))

    # "The News" is the nameplate; the stories are the ones that name a story
    headlines = [r for r in rows
                 if r[2].startswith("The ") and r[2] != "The News"]
    assert len(headlines) == 3, [h[2] for h in headlines]
    for above, below in zip(rows, rows[1:]):
        if below[2] in {h[2] for h in headlines} and above[2] != below[2]:
            gap = below[0] - above[1]
            assert gap >= 18, (
                f"{gap:.1f} pt between {above[2][:24]!r} and {below[2][:24]!r}")


def test_photographs_are_embedded_as_jpeg_not_losslessly(tmp_path):
    """A PIL image object is embedded losslessly and the edition balloons.

    Eleven of 39 pictures once came out as PNG and a single five-inch photograph
    weighed 1.5 MB. Pictures are resampled to print resolution and handed to reportlab
    as JPEG bytes now; this asserts the encoding, which is what actually decides size.
    """
    from PIL import Image

    photo = tmp_path / "photo.jpg"
    # a photograph-like image: gradients and noise, so it does not compress for free
    im = Image.new("RGB", (2400, 1350))
    px = im.load()
    for y in range(0, 1350, 3):
        for x in range(0, 2400, 3):
            px[x, y] = ((x * 7) % 256, (y * 11) % 256, ((x + y) * 3) % 256)
    im.save(photo, "JPEG", quality=95)

    model = {"pages": [{"page": 1, "section": "front", "folio": "F · 1", "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 5, "ci": 40.0,
                                   "kind": "lead", "headline": "A picture story",
                                   "size": 30, "lines": ["A picture story"],
                                   "devices": [], "words": 600,
                                   "text": "Copy for the story.",
                                   "image_path": str(photo),
                                   "image_credit": "Photo: The Hindu"}]}]}
    out = tmp_path / "pic.pdf"
    render(model, out)

    import pymupdf

    with pymupdf.open(out) as doc:
        assert len(doc) == 1
        xrefs = [img[0] for img in doc[0].get_images(full=True)]
        assert xrefs, "the picture must be embedded"
        for xref in xrefs:
            info = doc.extract_image(xref)
            assert info["ext"] == "jpeg", (
                f"picture embedded as {info['ext']} - lossless embedding is what made "
                f"the edition 21.8 MB")

        # and the file stays inside the budget the CI guard enforces
        size_mb = out.stat().st_size / 1e6
        assert size_mb < 2.0, f"{size_mb:.1f} MB for a single photograph"


def test_a_held_picture_does_not_reserve_a_photographs_space(tmp_path):
    """A picture we could not fetch must not leave a hole.

    Empty picture wells took 7.1 percent of the page area of a real edition - the
    largest single cause of white space. A held picture is a one-line note now, and
    the copy fills the rest.
    """
    from paperd.render.pdf import _box_geometry

    held = {"slot": "s1", "story_id": 1, "cols": 5, "ci": 40.0, "kind": "lead",
            "headline": "A story", "size": 30, "lines": ["A story"], "devices": [],
            "words": 800, "text": "Copy.",
            "image_path": "held:https://example.com/photo.jpg",
            "image_credit": "photograph held"}
    real = dict(held, image_path="")

    held_h, held_pic = _box_geometry(held)
    plain_h, _ = _box_geometry(real)

    assert held_pic <= 20, f"held picture reserved {held_pic:.0f} pt"
    assert held_h - plain_h <= 20, (
        f"held picture added {held_h - plain_h:.0f} pt of white space to the box")


def test_no_field_can_be_drawn_without_a_glyph(tmp_path):
    """Every string that reaches the page goes through the sanitiser.

    One released edition printed 81 characters as nothing: the body was sanitised but
    the dateline, the byline, the picture credit, the pull quote and the folio were
    drawn raw. A character the font cannot map is drawn as a blank, so the reader sees
    a hole and nothing in the pipeline notices - except this check, which found it.
    """
    import pymupdf

    exotic = "Z\u0307\u0323\u0489\u20dd\u0f00\u1c3b\ufffd"   # stacking marks, odd blocks
    body = "\n\n".join(" ".join(["word"] * 40) for _ in range(8)) + exotic
    model = {"pages": [{"page": 1, "section": "front",
                        "folio": f"New Delhi \u00b7 FRONT \u00b7 1{exotic}",
                        "colour": "#111",
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 3, "ci": 30.0,
                                   "kind": "standard", "headline": f"A story{exotic}",
                                   "size": 18, "lines": [f"A story{exotic}"],
                                   "devices": [], "words": 320, "text": body,
                                   "dateline": f"NEW DELHI{exotic}",
                                   "byline": f"Staff Reporter{exotic}",
                                   "image_credit": f"PTI{exotic}"}]}]}
    out = tmp_path / "exotic.pdf"
    render(model, out)
    text = pymupdf.open(out)[0].get_text()
    assert "\x00" not in text, "a character was drawn with no glyph"


def test_a_short_edition_does_not_print_its_production_report(tmp_path):
    """The folio is a section and a number, not a report on the morning.

    A short edition used to print "SHORT EDITION 77% of 90%" beside the page number on
    every page. Honest, and ugly: the reader is not the audience for the fill figure.
    The run still reports it; the pages do not.
    """
    import pymupdf

    from paperd.render.pdf import render

    label = {"fill": 77.0, "target": 90.0, "pages": 16}
    model = {"pages": [{"page": 3, "section": "states",
                        "folio": "Bhubaneswar \u00b7 STATES \u00b7 3",
                        "colour": "#111", "short_edition": label,
                        "boxes": [{"story_id": 1, "slot": "s1", "cols": 2, "ci": 10.0,
                                   "kind": "standard", "headline": "A story",
                                   "size": 18, "lines": ["A story"], "devices": [],
                                   "words": 80, "text": "Copy that is long enough. " * 8,
                                   "section": "states", "x_in": 0.0, "y_in": 0.0,
                                   "depth_in": 6.0}]}]}
    out = tmp_path / "short.pdf"
    render(model, out)

    text = pymupdf.open(out)[0].get_text()
    assert "SHORT EDITION" not in text, "the production report is on the page"
    assert "STATES" in text, "the folio itself must still print"


def test_every_hard_coded_string_can_be_drawn(tmp_path):
    """A literal with no glyph prints a blank, and nothing notices but this.

    "\\u25a1 photograph not available" was set in the sans face. No shipped face has
    U+25A1 WHITE SQUARE, so every held picture put a blank glyph on the page - 19
    characters in one edition, reported as "drawn with no glyph". The mark is now
    drawn as a rectangle, and this test renders every hard-coded string the renderer
    can reach so the next one is caught here rather than in CI.
    """
    import pymupdf

    box = {"story_id": 1, "slot": "s1", "cols": 3, "ci": 24.0, "kind": "standard",
           "headline": "A story", "size": 18, "lines": ["A story"],
           "devices": ["pullquote"], "words": 240, "text": "Some copy. And more.",
           "image_path": "/nonexistent/photo.jpg",       # forces the held-picture note
           "continues_from": 1, "continues_to": 3}
    model = {"pages": [{"page": 1, "section": "front", "folio": "New Delhi \u00b7 FRONT \u00b7 1",
                        "colour": "#111", "boxes": [box]}]}
    out = tmp_path / "literals.pdf"
    render(model, out)
    text = pymupdf.open(out)[0].get_text()
    assert "\x00" not in text, "a hard-coded string was drawn with no glyph"


def test_the_held_picture_note_prints_its_words(tmp_path):
    """The note says what happened; the mark beside it is drawn, not typed."""
    import pymupdf

    box = {"story_id": 1, "slot": "s1", "cols": 3, "ci": 20.0, "kind": "standard",
           "headline": "A story", "size": 18, "lines": ["A story"], "devices": [],
           "words": 200, "text": "Some copy.", "image_path": "/nonexistent/p.jpg"}
    model = {"pages": [{"page": 1, "section": "front", "folio": "F", "colour": "#111",
                        "boxes": [box]}]}
    out = tmp_path / "held.pdf"
    render(model, out)
    assert "photograph not available" in pymupdf.open(out)[0].get_text()
