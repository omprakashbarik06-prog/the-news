"""Stage 10: the gate that says no."""

from __future__ import annotations

from paperd.layout.design import load_design
from paperd.qa.gate import BLOCKER, QUALITY, gate

DESIGN = load_design()


def box(**kw) -> dict:
    base = {"slot": "s1", "story_id": 1, "cols": 2, "ci": 20.0, "kind": "standard",
            "headline": "A headline", "size": 21, "lines": ["A headline"],
            "text": " ".join(["word"] * 200), "devices": []}
    base.update(kw)
    return base


def page(number: int = 1, section: str = "front", boxes: list | None = None) -> dict:
    return {"page": number, "section": section, "folio": f"F · {number}",
            "colour": "#111", "boxes": boxes if boxes is not None else [box()]}


def test_a_clean_page_passes():
    report = gate({"pages": [page()]}, DESIGN)
    assert report.passed, report.summary()
    assert not report.blockers


def test_the_same_story_twice_on_a_page_is_refused():
    report = gate({"pages": [page(boxes=[box(story_id=7), box(story_id=7)])]}, DESIGN)
    assert not report.passed
    assert any(f.check == "duplicate story" and f.severity == BLOCKER
               for f in report.findings)


def test_an_uncredited_picture_is_refused():
    report = gate({"pages": [page(boxes=[box(image_path="/x/photo.jpg")])]}, DESIGN)
    assert not report.passed
    assert any(f.check == "uncredited picture" for f in report.blockers)


def test_a_credited_picture_passes():
    report = gate({"pages": [page(boxes=[
        box(image_path="/x/photo.jpg", image_credit="Photo: The Hindu")])]}, DESIGN)
    assert report.passed


def test_a_signed_editorial_is_refused():
    report = gate({"pages": [page(section="editorial", boxes=[
        box(section="editorial", signed=True, byline="By Someone")])]}, DESIGN)
    assert not report.passed
    assert any(f.check == "signed editorial" for f in report.blockers)


def test_an_unsigned_editorial_passes():
    report = gate({"pages": [page(section="editorial", boxes=[
        box(section="editorial", signed=False, byline="")])]}, DESIGN)
    assert report.passed


def test_an_empty_box_is_refused():
    report = gate({"pages": [page(boxes=[box(text="")])]}, DESIGN)
    assert not report.passed
    assert any(f.check == "empty box" for f in report.blockers)


def test_an_empty_page_is_refused():
    report = gate({"pages": [page(boxes=[])]}, DESIGN)
    assert not report.passed
    assert any(f.check == "empty page" for f in report.blockers)


def test_clipped_copy_blocks_publication():
    """A story the reader cannot finish is not a quality note.

    It was one, and one edition shipped 103 boxes of it. Worse, a page can look full
    precisely BECAUSE the renderer set more type than the box holds - so clipping was
    flattering the fill figure it was being judged by.
    """
    report = gate({"pages": [page(boxes=[box(ci=4.0, cols=2)])]}, DESIGN)
    assert any(f.check == "clipped copy" and f.severity == BLOCKER
               for f in report.findings)
    assert not report.passed, "clipped copy must stop the edition"


def test_a_brief_headline_is_judged_against_its_own_ladder():
    """13 pt is correct for a brief; judging it against the standard floor was wrong."""
    report = gate({"pages": [page(boxes=[box(kind="brief", size=13)])]}, DESIGN)
    assert not any(f.check == "headline too small" for f in report.findings)


def test_a_headline_below_its_ladder_is_flagged():
    report = gate({"pages": [page(boxes=[box(kind="standard", size=11)])]}, DESIGN)
    assert any(f.check == "headline too small" for f in report.findings)


def test_the_summary_says_refused_when_a_blocker_exists():
    report = gate({"pages": [page(boxes=[box(text="")])]}, DESIGN)
    assert "REFUSED" in report.summary()


def test_two_boxes_on_top_of_each_other_are_a_blocker():
    """Geometric overlap is the check that would have caught the picture bug.

    A released edition carried 131 overlapping text elements and every other check we
    had passed it: fill was high, no story was missing, nothing was uncredited. Text
    printed on text is a blocker.
    """
    from paperd.layout.design import load_design
    from paperd.qa.gate import BLOCKER, gate

    body = " ".join(["word"] * 120)

    def box(n: int, y: float) -> dict:
        return {"story_id": n, "slot": f"s{n}", "cols": 4, "ci": 10.0,
                "kind": "standard", "headline": f"Story {n}", "size": 20,
                "lines": [f"Story {n}"], "devices": [], "words": 120, "text": body,
                "x_in": 0.0, "y_in": y, "depth_in": 10.0,
                "continues_from": None, "continues_to": None}

    stacked = {"pages": [{"page": 1, "section": "front", "folio": "F 1",
                          "colour": "#111", "boxes": [box(1, 0.0), box(2, 4.0)]}]}
    report = gate(stacked, load_design())
    blockers = [f for f in report.findings if f.severity == BLOCKER]
    assert any("overlap" in f.check for f in blockers), [f.check for f in report.findings]

    # the same two boxes stacked cleanly are not a blocker
    clean = {"pages": [{"page": 1, "section": "front", "folio": "F 1",
                        "colour": "#111", "boxes": [box(1, 0.0), box(2, 10.4)]}]}
    report = gate(clean, load_design())
    assert not [f for f in report.findings if "overlap" in f.check]


def test_boxes_in_different_columns_do_not_overlap():
    from paperd.qa.gate import _boxes_overlap

    left = {"x_in": 0.0, "y_in": 0.0, "depth_in": 10.0, "cols": 4}
    right = {"x_in": 7.0, "y_in": 0.0, "depth_in": 10.0, "cols": 4}
    assert _boxes_overlap(left, right, side_pt=115.2, gutter_pt=10.0) == 0.0
    assert _boxes_overlap(left, dict(left, y_in=5.0), side_pt=115.2, gutter_pt=10.0) > 0
