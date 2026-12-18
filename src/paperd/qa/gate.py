"""Stage 10: the quality gate.

The last stage is the one that says no. Everything before it produces a page; this
decides whether the page is fit to print, and it is deliberately the only part of the
pipeline whose job is refusal.

Checks are split by what a failure MEANS:

  blocker  the page is wrong - copy missing, a picture uncredited, a story on the
           page twice, an unsigned editorial carrying a byline. These fail the build.
  quality  the page is legal but poor - a column at 62 percent, a box clipping its
           last paragraph, a headline squeezed under the readable size. Reported on
           every run; they fail the build only with --strict.

That split is the difference between a gate that gets switched off in week one and one
that survives: an experimental paper should still ship while it is being built, but it
should never ship something false.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from paperd.qa.measure import DEFECT_BELOW, measure_box

BLOCKER = "blocker"
QUALITY = "quality"

#: A headline below this cannot be read in a broadsheet column.
MIN_HEADLINE_PT = 14
#: The gate's idea of a full page.
FULL_PAGE = DEFECT_BELOW


@dataclass(slots=True)
class Finding:
    check: str
    severity: str
    detail: str
    page: int | None = None

    def line(self) -> str:
        where = f"p{self.page} " if self.page else ""
        return f"[{self.severity}] {where}{self.check}: {self.detail}"


@dataclass(slots=True)
class GateReport:
    findings: list[Finding] = field(default_factory=list)
    pages: int = 0
    boxes: int = 0
    strict: bool = False

    def add(self, check: str, severity: str, detail: str, page: int | None = None) -> None:
        self.findings.append(Finding(check, severity, detail, page))

    @property
    def blockers(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == BLOCKER]

    @property
    def quality(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == QUALITY]

    @property
    def passed(self) -> bool:
        if self.blockers:
            return False
        return not (self.strict and self.quality)

    def summary(self) -> str:
        verdict = "PASS" if self.passed else "REFUSED"
        return (f"{verdict} pages={self.pages} boxes={self.boxes} "
                f"blockers={len(self.blockers)} quality={len(self.quality)}")


def gate(model: dict, design, *, strict: bool = False) -> GateReport:
    """Decide whether this edition may print."""
    report = GateReport(strict=strict)
    pages = model.get("pages") or []
    report.pages = len(pages)

    seen_stories: dict[int, int] = {}

    for page in pages:
        number = int(page.get("page", 1))
        section = page.get("section", "")
        boxes = page.get("boxes") or []
        report.boxes += len(boxes)

        if not boxes:
            report.add("empty page", BLOCKER, "a page with no boxes", number)
            continue

        fills: list[float] = []
        for box in boxes:
            m = measure_box(box, design)
            fills.append(m.fill)

            # copy that did not fit is a story the reader does not get to finish
            if m.overflow_pt > 2:
                report.add("clipped copy", QUALITY,
                           f"{box.get('headline', '')[:40]!r} loses "
                           f"{m.overflow_pt / 72:.1f} in of type", number)

            # a story may not appear twice on one page
            story = box.get("story_id")
            if story:
                key = int(story)
                if seen_stories.get(key) == number:
                    report.add("duplicate story", BLOCKER,
                               f"story {key} appears twice on the page", number)
                seen_stories[key] = number

            # a picture without a credit cannot run
            if box.get("image_path") and not (box.get("image_credit") or "").strip():
                report.add("uncredited picture", BLOCKER,
                           f"{box.get('headline', '')[:40]!r}", number)

            # a headline set below its OWN ladder's floor. Judging every box against
            # one number flagged 13 pt briefs, which are correctly 13 pt - the check
            # has to know which ladder the box was fitted to.
            size = int(box.get("size") or 0)
            floor = min(design.ladder(box.get("kind") or "standard"))
            if size and size < floor:
                report.add("headline too small", QUALITY,
                           f"{size} pt against a {floor} pt floor on "
                           f"{box.get('headline', '')[:34]!r}", number)

            # an editorial is unsigned: a byline on one is a factual error
            if section == "editorial":
                if box.get("signed") or (box.get("byline") or "").strip():
                    report.add("signed editorial", BLOCKER,
                               f"editorial carries a byline: {box.get('byline')!r}", number)

            # no copy at all
            if not (box.get("text") or "").strip():
                report.add("empty box", BLOCKER,
                           f"{box.get('headline', '')[:40]!r} has no copy", number)

        worst = min(fills)
        if worst < FULL_PAGE:
            report.add("underfull page", QUALITY,
                       f"{worst:.0%} at the emptiest column", number)

    return report
