"""Stage 9: draw the page model as an A3 newspaper.

Absolute positions, because the grid is ours: every box is placed at a known x, y
with a known width, and the type engine only breaks lines inside it. That is the
division of labour spec 9.3 describes - WeasyPrint or reportlab does line breaking
and hyphenation, and never decides where a box goes.

The look is Weekendavisen's discipline at an Indian measure: eight columns, a strict
baseline, a folio that names the edition, colour only in the folio rule, and at most
one decorative device on the page.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.lib.colors import HexColor, black

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Paragraph
from reportlab.lib.styles import ParagraphStyle

from paperd.layout.design import Design, load_design
from paperd.layout.templates import SECTION_TITLES
from paperd.layout.grid import DEFAULT_GRID
from paperd.render.fonts import fallback_report, register_all

MM = 72 / 25.4
#: An Indian broadsheet: 380 x 545 mm. Eight columns at 1.60 in need this width; on
#: A3 the same eight columns gave 13.8 characters a line and looked choppy.
PAGE_W, PAGE_H = 380 * MM, 545 * MM
MARGIN_SIDE = 15 * MM
MARGIN_TOP = 14 * MM
MARGIN_BOTTOM = 18 * MM
FOLIO_BAND = 17 * MM                     # reserved above the text frame
MASTHEAD_BAND = 30 * MM                  # page 1 only: the nameplate
#: Blackletter is set in mixed case on a real nameplate - all caps makes the tall
#: capitals fight the short lowercase, which is what made the first attempt lumpy.
MASTHEAD_TEXT = "The News"
MASTHEAD_PT = 76   # scaled with the page: a broadsheet nameplate is a large mark


@dataclass(slots=True)
class RenderReport:
    pages: int = 0
    boxes: int = 0
    drawn_boxes: int = 0
    overflow_boxes: list[str] = field(default_factory=list)
    #: the page being drawn, so a cut can be named exactly - slot ids repeat per page
    page: int = 0
    font_fallbacks: list[str] = field(default_factory=list)
    out: str = ""

    def summary(self) -> str:
        return (f"pages={self.pages} boxes={self.boxes} drawn={self.drawn_boxes} "
                f"overflow={len(self.overflow_boxes)}")


def _body_style(fonts: dict, design: Design) -> ParagraphStyle:
    body = design.type_scale.get("body", {})
    return ParagraphStyle(
        "body", fontName=fonts["serif_body"].name,
        fontSize=float(body.get("size", 9.5)), leading=float(body.get("leading", 11.5)),
        textColor=black, spaceAfter=0, allowWidows=1, allowOrphans=1,
    )


def _copy_height(paras: list[str], width: float, style: ParagraphStyle) -> float:
    """How tall this copy is when set at this width, in points."""
    total = 0.0
    for para in paras:
        try:
            _, h = Paragraph(para, style).wrap(width, 100_000)
        except Exception:
            continue
        total += h + getattr(style, "spaceAfter", 0)
    return total


def _draw_table(c, box: dict, x: float, y: float, width: float, height: float,
                design, fonts) -> float:
    """A list of facts drawn as rows with rules between them.

    A markets strip set as flowing prose is a paragraph, and a paragraph of numbers is
    unreadable. Rows, a rule between them, and the type left-aligned: the shape tells
    the reader it is a table before they read a word of it.
    """
    rows = [r.strip() for r in (box.get("text") or "").split("\n") if r.strip()]
    if not rows:
        return y
    row_h = min(16.0, height / max(1, len(rows)))
    c.setStrokeColor(HexColor("#cccccc"))
    c.setLineWidth(0.3)
    cursor = y
    for i, row in enumerate(rows):
        c.setFont(fonts["sans_label"].name, 7.2)
        c.setFillColor(HexColor("#222222"))
        text = _printable(row[:78], fonts["sans_label"])
        c.drawString(x, cursor - row_h * 0.68, text)
        cursor -= row_h
        if i < len(rows) - 1:
            c.line(x, cursor + 3, x + width, cursor + 3)
    c.setFillColor(black)
    return cursor


def _draw_sudoku(c, box: dict, x: float, y: float, width: float, height: float,
                 design, fonts) -> None:
    """A 9x9 grid with the given clues. Drawn, not typed.

    A puzzle set as running text is unreadable - the columns wander because a serif's
    digits are proportional. The grid is lines and placed digits, so every cell is the
    same size whatever the font does.
    """
    grid = box.get("grid") or []
    if len(grid) != 9:
        return y
    side = min(width, height)
    cell = side / 9.0
    x0 = x + (width - side) / 2.0
    top = y

    c.setStrokeColor(HexColor("#333333"))
    c.setLineWidth(0.4)
    for i in range(10):
        px = x0 + i * cell
        py = top - i * cell
        c.line(x0, py, x0 + side, py)
        c.line(px, top, px, top - side)
    # the box rules, heavier
    c.setLineWidth(1.2)
    for i in (0, 3, 6, 9):
        px = x0 + i * cell
        py = top - i * cell
        c.line(x0, py, x0 + side, py)
        c.line(px, top, px, top - side)

    c.setFillColor(black)
    c.setFont(fonts["sans_label"].name, max(6.0, cell * 0.62))
    for r in range(9):
        for col in range(9):
            value = grid[r][col]
            if not value:
                continue
            cx = x0 + col * cell + cell / 2.0
            cy = top - r * cell - cell / 2.0 - cell * 0.22
            c.drawCentredString(cx, cy, str(value))
    return top - side


def _draw_empty_page(c, page: dict, design, fonts) -> None:
    """A planned page with nothing on it: the folio, the section, and one honest line."""
    number = int(page.get("page", 1))
    section = page.get("section") or "news"
    colour = HexColor(page.get("colour") or "#111111")
    top = PAGE_H - MARGIN_TOP
    c.setFont(fonts["sans_bold"].name, 8)
    c.setFillColor(colour)
    c.drawString(MARGIN_SIDE, top, _printable(_folio_text(page), fonts["sans_bold"]))
    c.drawRightString(PAGE_W - MARGIN_SIDE, top, "THE NEWS")
    c.setStrokeColor(colour)
    c.setLineWidth(design.folio_rule_pt)
    c.line(MARGIN_SIDE, top - 5, PAGE_W - MARGIN_SIDE, top - 5)
    c.setFillColor(HexColor("#8a8a8a"))
    c.setFont(fonts["sans_label"].name, 9)
    c.drawString(MARGIN_SIDE, top - 40,
                 _printable(f"No {SECTION_TITLES.get(section, section).lower()} copy "
                            f"was filed for this page today.", fonts["sans_label"]))
    c.setFillColor(black)


def _folio_text(page: dict) -> str:
    """The folio. Nothing else.

    A short edition used to print "SHORT EDITION 77% of 90%" beside the page number on
    every page. It was honest and it was ugly: a reader wants the section and the page,
    not the production report. Whether the morning was thin is a fact about the run, and
    it stays in the run's own output where it belongs.
    """
    return page.get("folio", "") or ""


def _printable(text: str, face) -> str:
    """Make text drawable in `face`: unsupported characters become what a paper prints.

    "Rs 5 crore" rather than a blank, and a dropped emoji rather than a hole. The
    replacement table lives with the font registry so every stage agrees.
    """
    if not text:
        return text
    from paperd.render.fonts import sanitise

    return sanitise(text, getattr(face, "name", ""), getattr(face, "file", None))


def _flow_column(c, paras: list[str], x: float, y_top: float, width: float,
                 height: float, style: ParagraphStyle) -> tuple[list[str], bool]:
    """Fill one sub-column. Returns (paragraphs that did not fit, whether it filled)."""
    y = y_top
    remaining = list(paras)
    while remaining:
        item = remaining[0]
        # a split remainder is already a flowable; re-wrapping it in Paragraph()
        # hands reportlab an object where it expects a string
        para = Paragraph(item, style) if isinstance(item, str) else item
        avail_h = y - (y_top - height)
        if avail_h <= 0:
            return remaining, True
        _, used = para.wrap(width, avail_h)
        if used <= avail_h:
            para.drawOn(c, x, y - used)
            y -= used
            remaining.pop(0)
        else:
            # split: keep what fits, carry the rest into the next sub-column.
            # Paragraph.split returns flowables, not (fits, rest) tuples.
            parts = para.split(width, avail_h)
            fits = parts[0] if parts else None
            rest = parts[1] if len(parts) > 1 else None
            if fits is not None:
                _, used_fit = fits.wrap(width, avail_h)
                # reportlab's split can hand back a chunk that still does not fit,
                # especially with loosened leading. Drawing it pushed the last lines
                # of one story down into the next one - the overlap the operator saw.
                if 0 < used_fit <= avail_h:
                    fits.drawOn(c, x, y - used_fit)
                    y -= used_fit
            remaining = ([rest] if rest is not None else []) + remaining[1:]
            return remaining, True
    return remaining, False


#: A column may be set up to this much looser to reach the bottom margin, and no
#: further - past it the page looks padded rather than justified.
#: How far the leading may be loosened to lead the last story in a column out to the
#: foot. 1.75 rather than 1.45: at 1.45 a column whose last story is a short brief
#: still ended two inches above the margin, and on a picture-heavy edition that cost
#: 1.5 points of mean fill. Beyond about 1.8 the white between the lines starts to
#: read as a gap rather than as setting, so 1.75 is the ceiling.
MAX_JUSTIFY = 1.75

#: The room a "Continued on/from page N" line needs. It is furniture, so the box
#: reserves it and the body is set inside what is left - otherwise the label lands on
#: the first or last line of the copy.
POINTER_PT = 14.0
#: A photograph never shrinks below this; below it, the copy takes the room instead.
MIN_PICTURE_PT = 90.0


def _photo_aspect(path: str) -> float:
    """The picture's shape, clamped to what a newspaper can run."""
    if not path or path.startswith("held:"):
        return 1.5
    try:
        from PIL import Image as _Image

        with _Image.open(path) as im:
            if im.height:
                return min(2.4, max(1.2, im.width / im.height))
    except Exception:
        pass
    return 1.5


#: Room for the descender of the last line, so a story never touches the one below.
DESCENT_PAD = 6.0


def _box_geometry(box: dict) -> tuple[float, float]:
    """(height in points, picture height in points) for a box.

    The packer and the drawer MUST agree. When they did not - the packer reserving
    the copy's depth while the drawer added the picture's - each story overlapped the
    one below it by five to eight points, which is what "the stories run into each
    other" looked like.
    """
    cols = max(1, int(box.get("cols") or 1))
    ci = float(box.get("ci") or 0)
    image = (box.get("image_path") or "").strip()
    photo_pt = 0.0
    if image and image.startswith("held:"):
        # a strip, not a slot: there is no photograph to show
        return max(20.0, (ci / cols) * 72.0 + 14.0), 14.0
    if image:
        span = DEFAULT_GRID.span_width_pt(cols)
        photo_pt = max(span / _photo_aspect(image),
                       float(box.get("image_height_in") or 0) * 72.0)
    # the last line's descender sits below the line box, and it was reaching into the
    # next story by four to eight points. The box reserves room for it.
    return max(20.0, (ci / cols) * 72.0 + photo_pt + DESCENT_PAD), photo_pt


#: A photograph is printed, not archived. 300 dpi at the size it appears is the
#: standard for print; more is wasted bytes nobody can see.
TARGET_DPI = 300
#: JPEG quality for the embedded photograph. 82 is the point where compression
#: artefacts stop being visible on newsprint.
JPEG_QUALITY = 82


def _photo_reader(path: str, width: float, height: float):
    """Crop the picture to the slot's shape and return a reader for it.

    drawImage with preserveAspectRatio letterboxes: given a 366 pt slot and a height
    capped at 153 pt, it draws a 273 pt picture and leaves 93 pt of white beside it -
    which is exactly the "image does not fit the column" the operator saw. A newspaper
    crops to the slot instead, so this crops centrally and draws the result at the
    exact size.
    """
    from reportlab.lib.utils import ImageReader

    try:
        import io

        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGB")
            src_w, src_h = im.size
            target = width / height if height else src_w / src_h
            if src_w / src_h > target:            # too wide: trim the sides
                new_w = int(src_h * target)
                left = (src_w - new_w) // 2
                im = im.crop((left, 0, left + new_w, src_h))
            else:                                  # too tall: trim top and bottom
                new_h = int(src_w / target)
                top = (src_h - new_h) // 3         # keep the upper third: faces sit high
                im = im.crop((0, top, src_w, top + new_h))

            # Resample to the resolution it will actually be printed at, and hand
            # reportlab JPEG BYTES. A PIL image object is embedded losslessly, which
            # is how one five-inch photograph came to weigh 1.5 MB and the edition 22.
            want_px = max(1, int(round(width / 72.0 * TARGET_DPI)))
            if im.width > want_px:
                im = im.resize((want_px, max(1, int(round(want_px * im.height / im.width)))),
                               Image.LANCZOS)

            buffer = io.BytesIO()
            im.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True,
                    progressive=True)
            buffer.seek(0)
            return ImageReader(buffer)
    except Exception:
        return ImageReader(path)


def _justified_style(style: ParagraphStyle, paras: list[str], width: float,
                     height: float, cols: int) -> ParagraphStyle:
    """Loosen leading just enough that the copy fills the column to the margin.

    This is vertical justification: a newspaper sets the last line of a column on the
    baseline of the bottom margin, and takes up the slack in the leading rather than
    leaving a ragged gap. Without it every page ends in white.
    """
    if not paras or height <= 0:
        return style
    used = 0.0
    for para in paras:
        _, h = Paragraph(para, style).wrap(width, 100_000)
        used += h
    if used <= 0:
        return style
    # justify to 98 percent of the depth: aiming at the exact edge leaves no slack for
    # rounding, and a single spilled line reports the whole box as not fitting
    factor = (height * cols * 0.98) / used
    # Only loosen when there is real slack. Loosening by a couple of percent buys no
    # visible justification and can push the last line out of the box - which is how
    # a page reports "copy did not fit" while measuring 98 percent full.
    if factor < 1.05:
        return style
    factor = min(factor, MAX_JUSTIFY)
    return ParagraphStyle(
        "justified", parent=style,
        leading=round(style.leading * factor, 2),
    )


def _draw_box(c, box: dict, x: float, y_top: float, design: Design,
              fonts: dict, style: ParagraphStyle, report: RenderReport,
              *, bottom: float | None = None) -> float:
    cols = max(1, int(box.get("cols") or 1))
    ci = float(box.get("ci") or 0)
    grid = DEFAULT_GRID
    width = grid.span_width_pt(cols)
    # Whatever the layout believes, a box may not be drawn wider than the paper it sits
    # on. One was: eight columns wide starting at column seven, so seven columns of its
    # text ran past the right edge and every line ended mid-word. The layout is now
    # meant to prevent that; this makes it impossible.
    _x_in = float(box.get("x_in") or 0)
    _room = PAGE_W - 2 * MARGIN_SIDE - _x_in * 72
    if _x_in > 0 and width > _room:
        width = max(grid.span_width_pt(1) * 0.5, _room)
    # ci is the copy length in one column; a span of N columns is ci/N inches tall
    # The picture's shape decides its height, from the width it will be drawn at. The
    # box then grows to hold it: the copy is not squeezed to make room, which is what
    # turned photographs into 366 x 77 bands.
    height, picture_pt = _box_geometry(box)
    # a box can never be taller than the frame. The copy that does not fit is
    # reported rather than drawn off the page - continuing it onto the next page is
    # the composer's job, and the editorial stage already said how many pages the
    # edition needs.
    frame_height = (y_top - bottom) if bottom is not None else (y_top - MARGIN_BOTTOM)
    if bottom is not None and height < frame_height:
        # stretch to the margin, but never past what justification can absorb -
        # stretching further clipped the end of the story to fill the page
        height = min(frame_height, height * MAX_JUSTIFY)
    # The descent is already inside `height` - _box_geometry() adds DESCENT_PAD to it -
    # so subtracting it from the frame as well charged every box twice. The difference
    # was 0.1 in, and on a page of full-height boxes it reported every one of them as
    # needing 18.5 in of an 18.4 in frame, cutting the last line of each and calling it
    # an overflow. Fifty boxes of a real edition were reported this way.
    if height > frame_height:
        report.overflow_boxes.append(
            f"page={getattr(report, 'page', 0)} slot={box.get('slot')} "
            f"needs {height / 72:.3f} in, frame has "
            f"{frame_height / 72:.3f} in | {box.get('headline', '')[:40]}")
        height = frame_height

    # headline
    size = int(box.get("size") or 18)
    lines = box.get("lines") or [box.get("headline", "")]
    lead = size + 2
    y = y_top - size
    c.setFillColor(black)
    # The headline was FITTED with the display face for a page lead, whether it was
    # called "lead" or "inner_lead", and drawn with the serif for anything else - so
    # an inner lead was measured in one font and printed in another, and the width it
    # was fitted to was not the width it took.
    _kind = box.get("kind")
    _face = fonts["display"] if _kind in ("lead", "inner_lead") else fonts["serif_bold"]
    c.setFont(_face.name, size)
    for line in lines:
        c.drawString(x, y, _printable(line, _face))
        y -= lead

    # dateline, then byline - and never a byline on an unsigned editorial
    if box.get("dateline"):
        c.setFont(fonts["sans_bold"].name, 7)
        c.drawString(x, y - 2, _printable(box["dateline"], fonts["sans_bold"]))
        y -= 10
    if box.get("byline") and not box.get("signed") is False:
        c.setFont(fonts["serif_italic"].name, 8.5)
        c.drawString(x, y - 2, _printable(box["byline"], fonts["serif_italic"]))
        y -= 12

    # a picture sits under the headline and above the copy, at the top of the block
    photo_height = 0.0
    image_path = (box.get("image_path") or "").strip()
    if image_path:
        from pathlib import Path as _Path
        available_w = width
        # The height follows the width being drawn and the picture's own shape, never
        # a number computed earlier against a different column count. That mismatch is
        # what produced a 366 pt wide photograph 77 pt tall - a band across the slot.
        aspect = 1.5
        if not image_path.startswith("held:"):
            try:
                from PIL import Image as _Image

                with _Image.open(image_path) as _im:
                    if _im.height:
                        aspect = min(2.4, max(1.2, _im.width / _im.height))
            except Exception:
                aspect = 1.5
        photo_h = available_w / aspect
        # The packer reserved a height from the same shape this measures, capped by the
        # room the box has. Draw that height and crop to it, or a capped picture spills
        # over the story below - the overlap the operator reported.
        reserved_pt = float(box.get("image_height_in") or 0.0) * 72
        if reserved_pt > 0:
            photo_h = min(photo_h, reserved_pt)
        # A box at the foot of its column must reach the margin, and the copy alone
        # often cannot: justification stretches the leading to 1.45x and no further,
        # so the column ends short. A photograph can take that slack by being cropped
        # taller - it loses nothing a reader can name, where stretching the type
        # further would look padded and clipping the copy would lose words.
        if bottom is not None:
            copy_pt = (float(box.get("ci") or 0.0) / max(1, cols)) * 72
            room = y_top - bottom
            if room > copy_pt + MIN_PICTURE_PT:
                # 1.2 is the same floor the picture gate uses: a photograph may be cropped
                # squarer to fill the column, but not into a portrait of a landscape.
                #
                # Capped so the box never outgrows its frame. Growing the picture to
                # reach the margin is a good idea until the copy pays for it: on the
                # 22 December page 3 the photograph took 0.54 in that the story needed,
                # and the renderer cut its closing eleven words to make the column look
                # full. The picture may fill the room the copy leaves, and no more.
                photo_h = min(max(photo_h, min(room - copy_pt, available_w / 1.2)),
                              max(0.0, room - copy_pt - DESCENT_PAD))
                height = copy_pt + photo_h + DESCENT_PAD
        if not image_path.startswith("held:") and _Path(image_path).exists():
            try:
                # cropped to the slot, then drawn at exactly the slot's size
                c.drawImage(_photo_reader(image_path, available_w, photo_h),
                            x, y - photo_h, width=available_w, height=photo_h)
                photo_height = photo_h
            except Exception:                 # a corrupt file must not kill the page
                photo_height = 0.0
        if not photo_height:
            # nothing we are allowed to print: a one-line note, not a hole. A held
            # picture used to reserve a photograph's worth of white space, which is
            # what left pages ending two-thirds down.
            c.setFont(fonts["sans_label"].name, 6.5)
            c.setFillColor(HexColor("#8a8a8a"))
            # The box mark is DRAWN, not typed. No shipped face has U+25A1 WHITE
            # SQUARE, so setting it put a blank glyph on the page for every held
            # picture - 19 characters in one edition, reported as "drawn with no
            # glyph". A mark that is a shape should be a shape.
            c.setStrokeColor(HexColor("#8a8a8a"))
            c.setLineWidth(0.4)
            c.rect(x, y - 11.5, 5.5, 5.5, stroke=1, fill=0)
            c.drawString(x + 9, y - 9,
                         _printable("photograph not available", fonts["sans_label"]))
            c.setFillColor(black)
            y -= 14
            photo_height = 0.0
            photo_h = 0.0
        # a slot whose shape is not a photograph's shape is a bug upstream: refuse it
        # rather than printing a sliver
        if photo_height and not (1.2 <= available_w / photo_height <= 2.4):
            # a slot this shape is a bug upstream; draw the picture at a sane height
            # rather than a sliver
            photo_h = available_w / 1.5
            photo_height = photo_h

        credit = (box.get("image_credit") or "").strip()
        if credit:
            c.setFont(fonts["sans_label"].name, 6.5)
            c.setFillColor(HexColor("#666666"))
            c.drawString(x, y - photo_h - 7,
                         _printable(credit[:90], fonts["sans_label"]))
        c.setFillColor(black)
        y -= photo_h + (10 if credit else 4)

    y -= 4
    # The forward pointer is drawn at the box's foot. Reserve its line inside the box,
    # or it lands on the last line of copy - 37 collisions in a released edition.
    if box.get("continues_to"):
        height = max(0.0, height - POINTER_PT)
    body_height = y - (y_top - height)
    if body_height <= 10:
        report.overflow_boxes.append(f"p{box.get('slot')} {box.get('headline','')[:28]}")
        return y

    # "Continued from page N" is furniture: it sits under the headline, where the
    # reader looks. Drawn after the copy it landed on the first body line.
    if box.get("continues_from") is not None:
        c.setFont(fonts["sans_label"].name, 7)
        c.setFillColor(HexColor("#666666"))
        c.drawString(x, y - 7, f"Continued from page {box['continues_from']}")
        y -= POINTER_PT
        c.setFillColor(black)

    # body: flow the copy across the span's sub-columns. The text is made printable
    # in the font that will draw it first: a character the font has no glyph for is
    # drawn as nothing, and a story printed as white space reads as a design fault
    # rather than as missing type.
    if box.get("kind") in ("markets", "weather", "onthisday") and box.get("text"):
        return _draw_table(c, box, x, y, width, body_height, design, fonts)

    if box.get("kind") == "sudoku" and box.get("grid"):
        # the caller needs the lowest ink on this box, exactly as for a text box: the
        # row layout measures the page foot from it, and returning None crashed the
        # whole render on the first edition that carried a puzzle.
        return _draw_sudoku(c, box, x, y, width, body_height, design, fonts)

    text = _printable((box.get("text") or "").strip(), fonts["serif_body"])
    paras = [p.strip() for p in text.split("\n\n") if p.strip()] or (
        [text] if text else [])
    if not paras:
        # nothing to set: mark the slot so the page shows a hole, not a lie
        c.setStrokeColor(HexColor("#cccccc"))
        c.rect(x, y - body_height, width, body_height, stroke=1, fill=0)
        c.setFont(fonts["sans_label"].name, 7)
        c.setFillColor(HexColor("#999999"))
        c.drawString(x + 4, y - 12, "[ copy pending ]")
        return

    sub_w = (width - (cols - 1) * grid.gutter_pt) / cols

    # Balance the copy across the box's own columns.
    #
    # Flowing left to right until the copy runs out leaves the right-hand columns of a
    # wide box bare: measured on a real edition, a story spanning eight columns reached
    # only the sixth and two columns printed nothing at all. The copy is measured once,
    # then each column is given an equal share of it, so a box is as full on its right
    # as on its left.
    if cols > 1:
        needed = _copy_height(paras, sub_w, style)
        # Only when the copy is too short to reach the last column. A box whose copy
        # nearly fills its span is left alone and flows to the foot as before; shrinking
        # every wide box to its copy would leave white at the bottom of the page.
        # Justification loosens the leading to fill a column, so a copy that can be
        # stretched to reach the last column is left to it. Balancing is for the copy
        # that cannot: even at MAX_JUSTIFY it would stop short, and the right-hand
        # columns would print nothing at all.
        if 0 < needed * MAX_JUSTIFY < cols * body_height:
            body_height = min(body_height, needed / cols)

    if bottom is not None:
        style = _justified_style(style, paras, sub_w, body_height, cols)
    cursor_x = x
    remaining = paras
    for _ in range(cols):
        if not remaining:
            break
        # a hair of slack: aiming at the exact bottom leaves no room for rounding, and
        # one spilled line reports the whole box as clipped
        remaining, filled = _flow_column(c, remaining, cursor_x, y, sub_w,
                                         body_height - 2.0, style)
        cursor_x += sub_w + grid.gutter_pt
        if not filled:
            break
    lowest = y
    if remaining:
        report.overflow_boxes.append(
            f"page={getattr(report, 'page', 0)} slot={box.get('slot')} "
            f"short by {len(remaining)} paragraph(s) | "
            f"{box.get('headline', '')[:40]}")

    # Appendix A's quiet wit, drawn as a pull quote and only in a slot meant for one.
    # Over body copy a big quote mark just looks like a misprint.
    if box.get("shape") == "quote" or "pullquote" in (box.get("devices") or []):
        c.setFont(fonts["display"].name, 70)
        c.setFillColor(HexColor("#dcdcdc"))
        c.drawString(x, y - 56, "\u201d")
        c.setFont(fonts["serif_italic"].name, 15)
        c.setFillColor(black)
        snippet = (box.get("text") or "").strip().split(". ")[0][:90]
        c.drawString(x + 34, y - 40, _printable(snippet, fonts["serif_italic"]))
        c.setFillColor(black)
    # The forward pointer goes AFTER the copy, in the line reserved for it. Drawn
    # before the body it was printed on by the first line of the story.
    if box.get("continues_to"):
        c.setFont(fonts["sans_label"].name, 7)
        c.setFillColor(HexColor("#666666"))
        # _flow_column does not hand back where it stopped, so y here is still the
        # top of the copy. The box's content bottom is the honest position, and the
        # line was reserved there.
        c.drawString(x, (y_top - height) - 9, f"Continued on page {box['continues_to']}")
        c.setFillColor(black)

    if "spot_illustration" in (box.get("devices") or []):
        c.setStrokeColor(HexColor("#bbbbbb"))
        c.rect(x, y - body_height, 60, 60, stroke=1, fill=0)
        c.setFont(fonts["sans_label"].name, 6)
        c.setFillColor(HexColor("#999999"))
        c.drawString(x + 4, y - body_height + 4, "spot art")
    return min(lowest, y)


def render(model: dict, out: Path, design: Design | None = None) -> RenderReport:
    design = design or load_design()
    fonts = register_all()
    report = RenderReport()
    report.font_fallbacks = fallback_report(fonts)
    report.out = str(out)

    pages = model.get("pages") or []
    report.pages = len(pages)
    out.parent.mkdir(parents=True, exist_ok=True)

    c = rl_canvas.Canvas(str(out), pagesize=(PAGE_W, PAGE_H))
    c.setTitle("THE NEWS")
    style = _body_style(fonts, design)

    #: a story never ends flush against the next one's headline
    story_gap = float(getattr(design, "story_gap_pt", 20.0))

    for page in pages:
        number = int(page.get("page", 1))
        # the report must say WHICH page: slot ids are per page, so "s1" names a
        # different box on every page and matching by slot alone flags all of them
        report.page = number
        if not (page.get("boxes") or []) and model.get("fixed_pages"):
            # A planned page that no desk filed copy for. It keeps its place in the
            # paper, and it says so rather than printing as a blank sheet.
            _draw_empty_page(c, page, design, fonts)
            c.showPage()
            continue
        colour = HexColor(page.get("colour") or "#111111")
        frame_top = PAGE_H - MARGIN_TOP - FOLIO_BAND

        if number == 1:
            # A paper puts its name at the top and the folio beneath it. The
            # nameplate is the one ornamental piece of type in the paper.
            top = PAGE_H - MARGIN_TOP
            c.setFont(fonts["masthead"].name, MASTHEAD_PT)
            c.setFillColor(black)
            # blackletter capitals carry deep descenders, so sit the mark on its
            # baseline rather than centring its box - that is what left the gap
            c.drawCentredString(PAGE_W / 2, top - MASTHEAD_PT * 0.82, MASTHEAD_TEXT)
            rule_y = top - MASTHEAD_PT * 1.02
            c.setStrokeColor(black)
            c.setLineWidth(0.6)                      # thin over thick, the convention
            c.line(MARGIN_SIDE, rule_y + 2.6, PAGE_W - MARGIN_SIDE, rule_y + 2.6)
            c.setLineWidth(2.2)
            c.line(MARGIN_SIDE, rule_y, PAGE_W - MARGIN_SIDE, rule_y)

            c.setFont(fonts["sans_label"].name, 7.5)
            c.setFillColor(colour)
            c.drawString(MARGIN_SIDE, rule_y - 11,
                         _printable(_folio_text(page), fonts["sans_label"]))
            c.drawRightString(PAGE_W - MARGIN_SIDE, rule_y - 11,
                              _printable(f"{design.edition_city}, 18 December 2026",
                                         fonts["sans_label"]))
            c.setFillColor(black)
            frame_top = rule_y - FOLIO_BAND
        else:
            c.setFont(fonts["sans_bold"].name, 8)
            c.setFillColor(colour)
            c.drawString(MARGIN_SIDE, PAGE_H - MARGIN_TOP,
                         _printable(_folio_text(page), fonts["sans_bold"]))
            c.drawRightString(PAGE_W - MARGIN_SIDE, PAGE_H - MARGIN_TOP, "THE NEWS")
            c.setStrokeColor(colour)
            c.setLineWidth(design.folio_rule_pt)
            c.line(MARGIN_SIDE, PAGE_H - MARGIN_TOP - 5, PAGE_W - MARGIN_SIDE,
                   PAGE_H - MARGIN_TOP - 5)
            c.setFillColor(black)

        # column rules, faint: the grid is a promise the page keeps
        c.setStrokeColor(HexColor("#e2e2e2"))
        c.setLineWidth(0.3)
        x = MARGIN_SIDE + DEFAULT_GRID.measure_pt
        for _ in range(DEFAULT_GRID.columns - 1):
            c.line(x + DEFAULT_GRID.gutter_pt / 2, MARGIN_BOTTOM,
                   x + DEFAULT_GRID.gutter_pt / 2, frame_top)
            x += DEFAULT_GRID.measure_pt + DEFAULT_GRID.gutter_pt

        # boxes are packed in rows, left to right, wrapping when the span does not
        # fit - a shelf packer, which is what a page is. Stacking them vertically
        # instead pushed the second box off the bottom of the page.
        # Two phases: plan the rows, then draw. A box's depth is not its copy's
        # length - it runs to the next row, and the last row runs to the bottom
        # margin, with the leading loosened to land the copy there.
        content_right = PAGE_W - MARGIN_SIDE

        # A page the column-flow packer has placed carries an explicit x and y for
        # every box, in inches from the frame's top-left. Draw those where they were
        # put; there are no rows to reconcile.
        if any(float(b.get("x_in", -1)) >= 0 for b in (page.get("boxes") or [])):
            placed = [b for b in (page.get("boxes") or [])
                      if float(b.get("x_in", -1)) >= 0]
            for box in sorted(placed, key=lambda b: (float(b.get("y_in", 0)),
                                                     float(b.get("x_in", 0)))):
                bx = MARGIN_SIDE + float(box["x_in"]) * 72
                by = frame_top - float(box["y_in"]) * 72
                # A box may not be drawn wider than the room left of it. One was: the
                # Gangasagar box on page 2 of the 22 December edition had cols=8 and
                # x_in=10.433 - eight columns wide, starting at column seven - so seven
                # columns of its text were drawn past the right edge of the paper and
                # every line ended mid-word. Whatever the layout says, the page is the
                # last word on how wide a column can be.
                _room = PAGE_W - MARGIN_SIDE - bx
                _want = DEFAULT_GRID.span_width_pt(max(1, int(box.get("cols") or 1)))
                if _want > _room + 0.5:
                    report.overflow_boxes.append(
                        f"page={number} slot={box.get('slot')} is "
                        f"{int(box.get('cols') or 1)} columns "
                        f"wide at x={float(box['x_in']):.2f} in, only "
                        f"{_room / 72:.2f} in of paper left | "
                        f"{box.get('headline', '')[:40]}")
                report.boxes += 1
                # The last story in a column is led out to the foot, or the column
                # ends where its copy happened to stop and the page reads ragged.
                span_pt = DEFAULT_GRID.span_width_pt(max(1, int(box.get("cols") or 1)))
                def _overlaps(other: dict) -> bool:
                    ox = MARGIN_SIDE + float(other["x_in"]) * 72
                    ow = DEFAULT_GRID.span_width_pt(max(1, int(other.get("cols") or 1)))
                    return ox < bx + span_pt and ox + ow > bx

                below = [o for o in placed
                         if o is not box
                         and float(o.get("y_in", 0)) > float(box.get("y_in", 0))
                         and _overlaps(o)]
                # Where this box may stop: the higher of the story below it and the
                # room the packer allotted. Passing None here - which the code did
                # whenever another story sat underneath - drew the box at its natural
                # height and pushed it into that story.
                limit = MARGIN_BOTTOM
                if below:
                    # a story with another beneath it stops at the higher of that
                    # story's top and its own allotment
                    limit = min(frame_top - float(o.get("y_in", 0)) * 72 for o in below)
                    allotted = float(box.get("depth_in") or 0.0) * 72
                    if allotted > 0:
                        limit = max(limit, by - allotted)
                # else: nothing below it, so it is the last story in these columns.
                # Lead it out to the foot, as a compositor does, rather than letting
                # the column end where its copy happened to stop. Justification is
                # capped by MAX_JUSTIFY, so it reads as set, not as padded.
                _draw_box(c, box, bx, by, design, fonts, style, report, bottom=limit)
                report.drawn_boxes += 1
            c.showPage()
            continue

        # (box, x, row_top, row index). The row index is carried, not searched for:
        # looking it up by float value bound a box to the wrong row when two rows
        # shared a top, and that box then ran to the page foot over the stories below.
        placements: list[tuple[dict, float, float, int]] = []
        cursor_x, row_top, row_height = MARGIN_SIDE, frame_top, 0.0
        row_tops: list[float] = [frame_top]

        for box in page.get("boxes") or []:
            report.boxes += 1
            cols = max(1, int(box.get("cols") or 1))
            width = DEFAULT_GRID.span_width_pt(cols)
            # the row must be exactly as deep as the box it will hold
            height, _ = _box_geometry(box)

            if cursor_x + width > content_right + 1:      # next row
                row_top -= row_height + story_gap
                cursor_x, row_height = MARGIN_SIDE, 0.0
                row_tops.append(row_top)
            if row_top - MARGIN_BOTTOM < 40:               # page is full
                report.overflow_boxes.append(
                    f"p{number}: no room left for {box.get('headline', '')[:30]}")
                continue

            placements.append((box, cursor_x, row_top, len(row_tops) - 1))
            cursor_x += width + DEFAULT_GRID.gutter_pt
            row_height = max(row_height, min(height, row_top - MARGIN_BOTTOM))

        # Draw row by row and let each row's ACTUAL bottom place the next one. Rows
        # were being placed by predicting how tall the copy would be, and the
        # prediction was wrong often enough that stories ran into each other by up to
        # twelve points. Measuring where the ink stopped cannot be wrong.
        by_row: dict[int, list[tuple[dict, float]]] = {}
        for box, x, top, row_index in placements:
            by_row.setdefault(row_index, []).append((box, x))

        # Work out how much space the page has left after the rows and their gaps,
        # and spend it: first on wider gaps (up to a sane maximum), then on the last
        # row, so the page still reaches the bottom margin.
        row_heights = {}
        for row_index, entries in by_row.items():
            row_heights[row_index] = max(_box_geometry(b)[0] for b, _ in entries)
        order = sorted(by_row)
        used_depth = sum(row_heights.values()) + story_gap * max(0, len(order) - 1)
        spare = max(0.0, (frame_top - MARGIN_BOTTOM) - used_depth)
        # Spend the spare depth on the GAPS. Stretching the last row to the margin
        # pushed its copy below the margin instead - by up to 30 pt - because the
        # leading had already been loosened to fill the box.
        gap_extra = min(spare / max(1, len(order)), max(0.0, 72.0 - story_gap))
        gap_now = story_gap + gap_extra

        cursor = frame_top
        for row_index in order:
            entries = by_row[row_index]
            row_top = cursor
            deepest = row_top
            # a hairline across the page above every row after the first, sitting in
            # the middle of the gap: two stacked stories need a visible seam
            if row_index:
                c.setStrokeColor(HexColor("#9a9a9a"))
                c.setLineWidth(0.5)
                c.line(MARGIN_SIDE, row_top + story_gap * 0.55,
                       PAGE_W - MARGIN_SIDE, row_top + story_gap * 0.55)

            # the last row is stretched to the margin, so the page still reaches the
            # foot; the drawer clips the body to that frame rather than overflowing it
            is_last = row_index == order[-1]
            for box, x in entries:
                h, _ = _box_geometry(box)
                lowest = _draw_box(c, box, x, row_top, design, fonts, style, report,
                                   bottom=(MARGIN_BOTTOM if is_last else None))
                report.drawn_boxes += 1
                deepest = min(deepest, min(row_top - h, lowest))
            cursor = deepest - gap_now

        c.setFont(fonts["sans_label"].name, 7)
        c.setFillColor(HexColor("#777777"))
        c.drawCentredString(PAGE_W / 2, MARGIN_BOTTOM - 10, str(number))
        c.setFillColor(black)
        c.showPage()

    c.save()
    return report


def load_model(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
