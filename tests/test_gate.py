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


def test_clipped_copy_is_quality_not_a_blocker():
    """A page that loses the end of a story is poor, not wrong: it still ships."""
    report = gate({"pages": [page(boxes=[box(ci=4.0, cols=2)])]}, DESIGN)
    assert any(f.check == "clipped copy" and f.severity == QUALITY
               for f in report.findings)
    assert report.passed, "quality findings must not block an experimental edition"
    assert not gate({"pages": [page(boxes=[box(ci=4.0, cols=2)])]}, DESIGN,
                    strict=True).passed, "but --strict must refuse it"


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
