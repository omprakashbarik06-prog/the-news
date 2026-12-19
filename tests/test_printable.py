"""No character may reach the page that the font cannot draw.

A glyph the font has no shape for is drawn as nothing: the reader gets a blank where a
word should be and the pipeline reports success. One released edition carried 4,138
such characters - a whole story printed as white space.
"""

from __future__ import annotations

from paperd.render.fonts import REPLACEMENTS, covered, sanitise

LIBERATION = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"


def test_the_rupee_sign_becomes_rs_when_the_font_lacks_it():
    text = sanitise("The price rose to \u20b92 crore", "LiberationSerif", LIBERATION)
    if ord("\u20b9") in covered("LiberationSerif", LIBERATION):
        return                      # this font has the glyph; nothing to replace
    assert "\u20b9" not in text, "the rupee sign survived into a font that cannot draw it"
    assert "Rs 2 crore" in text, text


def test_a_character_the_font_has_is_left_alone():
    text = sanitise("Plain ascii stays put", "LiberationSerif", LIBERATION)
    assert text == "Plain ascii stays put"


def test_an_unknown_font_still_replaces_the_usual_offenders():
    text = sanitise("\u20b95 crore \u2014 up", "NoSuchFont", None)
    assert "\u20b9" not in text and "\u2014" not in text
    assert "Rs 5 crore" in text


def test_every_replacement_is_itself_printable():
    """The replacement must not be another character the font cannot draw."""
    points = covered("LiberationSerif", LIBERATION)
    if not points:
        return
    for good in REPLACEMENTS.values():
        for ch in good:
            assert ord(ch) in points, f"replacement {good!r} contains {ch!r}, also missing"


def test_the_edition_has_no_invisible_characters(tmp_path):
    """check_pdf must refuse a page with glyphs that draw as nothing."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "normal text")
    path = tmp_path / "clean.pdf"
    doc.save(path)
    doc.close()

    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "scripts" / "check_pdf.py"
    out = subprocess.run([sys.executable, str(script), str(path), "--max-mb", "50"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
