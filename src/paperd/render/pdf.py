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
                if used_fit > 0:
                    fits.drawOn(c, x, y - used_fit)
                    y -= used_fit
            remaining = ([rest] if rest is not None else []) + remaining[1:]
            return remaining, True
    return remaining, False


#: A column may be set up to this much looser to reach the bottom margin, and no
#: further - past it the page looks padded rather than justified.
MAX_JUSTIFY = 1.45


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
              *, bottom: float | None = None) -> None:
    cols = max(1, int(box.get("cols") or 1))
    ci = float(box.get("ci") or 0)
    grid = DEFAULT_GRID
    width = grid.span_width_pt(cols)
    # ci is the copy length in one column; a span of N columns is ci/N inches tall
    picture_pt = float(box.get("image_height_in") or 0) * 72.0
    height = max(20.0, (ci / cols) * 72.0 + picture_pt)
    # a box can never be taller than the frame. The copy that does not fit is
    # reported rather than drawn off the page - continuing it onto the next page is
    # the composer's job, and the editorial stage already said how many pages the
    # edition needs.
    frame_height = (y_top - bottom) if bottom is not None else (y_top - MARGIN_BOTTOM)
    if bottom is not None and height < frame_height:
        # stretch to the margin, but never past what justification can absorb -
        # stretching further clipped the end of the story to fill the page
        height = min(frame_height, height * MAX_JUSTIFY)
    if height > frame_height:
        report.overflow_boxes.append(
            f"{box.get('headline', '')[:30]} needs {height / 72:.1f} in, frame has "
            f"{frame_height / 72:.1f} in")
        height = frame_height

    # headline
    size = int(box.get("size") or 18)
    lines = box.get("lines") or [box.get("headline", "")]
    lead = size + 2
    y = y_top - size
    c.setFillColor(black)
    c.setFont(fonts["display"].name if box.get("kind") == "lead" else fonts["serif_bold"].name, size)
    for line in lines:
        c.drawString(x, y, line)
        y -= lead

    # dateline, then byline - and never a byline on an unsigned editorial
    if box.get("dateline"):
        c.setFont(fonts["sans_bold"].name, 7)
        c.drawString(x, y - 2, box["dateline"])
        y -= 10
    if box.get("byline") and not box.get("signed") is False:
        c.setFont(fonts["serif_italic"].name, 8.5)
        c.drawString(x, y - 2, box["byline"])
        y -= 12

    # a picture sits under the headline and above the copy, at the top of the block
    photo_height = 0.0
    image_path = (box.get("image_path") or "").strip()
    if image_path:
        from pathlib import Path as _Path
        available_w = width
        chosen = float(box.get("image_height_in") or 0)
        photo_h = (chosen * 72.0) if chosen else min(available_w / 1.6,
                                                     max(60.0, height * 0.45))
        if not image_path.startswith("held:") and _Path(image_path).exists():
            try:
                c.drawImage(image_path, x, y - photo_h, width=available_w,
                            height=photo_h, preserveAspectRatio=True, anchor="n")
                photo_height = photo_h
            except Exception:                 # a corrupt file must not kill the page
                photo_height = 0.0
        if not photo_height:
            # nothing we are allowed to print: say so in the space, do not fake it
            c.setStrokeColor(HexColor("#cfcfcf"))
            c.setLineWidth(0.6)
            c.rect(x, y - photo_h, available_w, photo_h, stroke=1, fill=0)
            c.setFont(fonts["sans_label"].name, 7)
            c.setFillColor(HexColor("#8a8a8a"))
            c.drawString(x + 6, y - 12,
                         "photograph held - the source image host did not answer")
        credit = (box.get("image_credit") or "").strip()
        if credit:
            c.setFont(fonts["sans_label"].name, 6.5)
            c.setFillColor(HexColor("#666666"))
            c.drawString(x, y - photo_h - 7, credit[:90])
        c.setFillColor(black)
        y -= photo_h + (10 if credit else 4)

    y -= 4
    body_height = y - (y_top - height)
    if body_height <= 10:
        report.overflow_boxes.append(f"p{box.get('slot')} {box.get('headline','')[:28]}")
        return

    # body: flow the copy across the span's sub-columns
    text = (box.get("text") or "").strip()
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
    if remaining:
        import os
        if os.environ.get("PAPERD_DEBUG_BOX") and len(report.overflow_boxes) < 2:
            print(f"    BOX {box.get('headline','')[:30]!r} cols={cols} ci={ci:.1f} "
                  f"pic={float(box.get('image_height_in') or 0):.1f} height={height:.0f} "
                  f"body_height={body_height:.0f} leftover={len(remaining)}")
        report.overflow_boxes.append(f"{box.get('headline', '')[:28]} ({len(remaining)} paras)")

    # Appendix A's quiet wit, drawn as a pull quote and only in a slot meant for one.
    # Over body copy a big quote mark just looks like a misprint.
    if box.get("shape") == "quote" or "pullquote" in (box.get("devices") or []):
        c.setFont(fonts["display"].name, 70)
        c.setFillColor(HexColor("#dcdcdc"))
        c.drawString(x, y - 56, "\u201d")
        c.setFont(fonts["serif_italic"].name, 15)
        c.setFillColor(black)
        snippet = (box.get("text") or "").strip().split(". ")[0][:90]
        c.drawString(x + 34, y - 40, snippet)
        c.setFillColor(black)
    if "spot_illustration" in (box.get("devices") or []):
        c.setStrokeColor(HexColor("#bbbbbb"))
        c.rect(x, y - body_height, 60, 60, stroke=1, fill=0)
        c.setFont(fonts["sans_label"].name, 6)
        c.setFillColor(HexColor("#999999"))
        c.drawString(x + 4, y - body_height + 4, "spot art")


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

    for page in pages:
        number = int(page.get("page", 1))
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
            c.drawString(MARGIN_SIDE, rule_y - 11, page.get("folio", ""))
            c.drawRightString(PAGE_W - MARGIN_SIDE, rule_y - 11,
                              f"{design.edition_city}, 18 December 2026")
            c.setFillColor(black)
            frame_top = rule_y - FOLIO_BAND
        else:
            c.setFont(fonts["sans_bold"].name, 8)
            c.setFillColor(colour)
            c.drawString(MARGIN_SIDE, PAGE_H - MARGIN_TOP, page.get("folio", ""))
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
        placements: list[tuple[dict, float, float]] = []   # box, x, row_top
        cursor_x, row_top, row_height = MARGIN_SIDE, frame_top, 0.0
        row_tops: list[float] = [frame_top]

        for box in page.get("boxes") or []:
            report.boxes += 1
            cols = max(1, int(box.get("cols") or 1))
            width = DEFAULT_GRID.span_width_pt(cols)
            ci = float(box.get("ci") or 0)
            # the row must be as deep as the box it holds, picture included, or the
            # clamp below cuts the bottom off the story
            height = max(20.0, (ci / cols) * 72.0
                         + float(box.get("image_height_in") or 0) * 72.0)

            if cursor_x + width > content_right + 1:      # next row
                row_top -= row_height + 10
                cursor_x, row_height = MARGIN_SIDE, 0.0
                row_tops.append(row_top)
            if row_top - MARGIN_BOTTOM < 40:               # page is full
                report.overflow_boxes.append(
                    f"p{number}: no room left for {box.get('headline', '')[:30]}")
                continue

            placements.append((box, cursor_x, row_top))
            cursor_x += width + DEFAULT_GRID.gutter_pt
            row_height = max(row_height, min(height, row_top - MARGIN_BOTTOM))

        for order, (box, x, top) in enumerate(placements):
            index = row_tops.index(top) if top in row_tops else len(row_tops) - 1
            bottom = (row_tops[index + 1] - 10) if index + 1 < len(row_tops) else MARGIN_BOTTOM
            # a hairline above every block after the first: two stories stacked need a
            # seam, or the reader cannot see where one ends
            if order and int(box.get("cols") or 1) >= DEFAULT_GRID.columns:
                c.setStrokeColor(HexColor("#9a9a9a"))
                c.setLineWidth(0.5)
                c.line(MARGIN_SIDE, top + 3, PAGE_W - MARGIN_SIDE, top + 3)
            _draw_box(c, box, x, top, design, fonts, style, report, bottom=bottom)
            report.drawn_boxes += 1

        c.setFont(fonts["sans_label"].name, 7)
        c.setFillColor(HexColor("#777777"))
        c.drawCentredString(PAGE_W / 2, MARGIN_BOTTOM - 10, str(number))
        c.setFillColor(black)
        c.showPage()

    c.save()
    return report


def load_model(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
