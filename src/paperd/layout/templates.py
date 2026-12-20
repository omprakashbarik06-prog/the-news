"""The template library, and the mismatch test that picks one.

Spec 9.2: do not let the composer invent a page. Give it a library of page
templates, each a slot tree with fixed geometry and named slots, then choose the
template whose slot sizes best fit the stories the allocator chose. That is a
twelve-by-eight comparison, not a layout search, and it always terminates.

Appendix A shapes the choice: the front page is where the paper takes its biggest
creative risks (four variants, one of them art-led), inner pages stay disciplined,
and the density varies by section so a reader can feel the move from news to
feature to opinion.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class TemplateSlot:
    id: str
    shape: str
    cols: int
    rows_in: float
    min_ci: float = 0.0
    max_ci: float = 0.0
    visual: bool = False
    count: int = 1

    @property
    def capacity(self) -> float:
        return self.max_ci or (self.cols * self.rows_in)


@dataclass(slots=True)
class PageTemplate:
    name: str
    page_kind: str                 # front | news | opinion | feature | back
    slots: list[TemplateSlot] = field(default_factory=list)
    #: Appendix A: front pages and openers may carry an illustration
    art_led: bool = False

    @property
    def copy_slots(self) -> list[TemplateSlot]:
        return [s for s in self.slots if not s.visual]

    @property
    def total_capacity(self) -> float:
        return sum(s.capacity for s in self.copy_slots)


def _slot(id, shape, cols, rows_in, min_ci=0.0, max_ci=0.0, visual=False, count=1):
    return TemplateSlot(id=id, shape=shape, cols=cols, rows_in=rows_in,
                        min_ci=min_ci, max_ci=max_ci, visual=visual, count=count)


#: Four front-page variants, per spec 9.2.
FRONT_TEMPLATES = [
    PageTemplate("front_single_lead", "front", art_led=True, slots=[
        _slot("s1", "lead6", 6, 8.0, 39, 60),
        _slot("s2", "col2", 2, 8.0, 18, 27),
        _slot("s3", "col1", 1, 8.0, 9, 15),
        _slot("s4", "photo", 3, 4.2, visual=True),
        _slot("s5", "brief", 1, 1.4, 1, 2, count=3),
    ]),
    PageTemplate("front_twin_lead", "front", art_led=True, slots=[
        _slot("s1", "lead6", 6, 6.0, 39, 51),
        _slot("s2", "col2", 2, 8.0, 18, 27),
        _slot("s3", "photo", 3, 4.2, visual=True),
        _slot("s4", "brief", 1, 1.4, 1, 2, count=4),
    ]),
    PageTemplate("front_lead_sidebar", "front", slots=[
        _slot("s1", "lead5", 5, 9.0, 33, 51),
        _slot("s2", "col2", 2, 9.0, 18, 30),
        _slot("s3", "photo", 3, 4.0, visual=True),
        _slot("s4", "brief", 1, 1.4, 1, 2, count=3),
    ]),
    PageTemplate("front_all_briefs", "front", slots=[
        _slot("s1", "col2", 2, 10.0, 18, 30),
        _slot("s2", "brief", 1, 1.4, 1, 2, count=6),
    ]),
]

#: Inner-page variants. Opinion keeps editorial and Op-Ed on separate pages,
#: which is The Hindu's rule and not negotiable (Appendix B, section 6).
INNER_TEMPLATES = [
    PageTemplate("news_lead_2col", "news", slots=[
        _slot("s1", "lead5", 5, 8.0, 33, 51),
        _slot("s2", "col2", 2, 8.0, 18, 27),
        _slot("s3", "photo", 3, 4.0, visual=True),
        _slot("s4", "brief", 1, 1.4, 1, 2, count=4),
    ]),
    PageTemplate("news_three_col", "news", slots=[
        _slot("s1", "col3", 3, 10.0, 24, 39),
        _slot("s2", "col2", 2, 10.0, 18, 30),
        _slot("s3", "col1", 1, 10.0, 9, 18),
        _slot("s4", "brief", 1, 1.4, 1, 2, count=3),
    ]),
    PageTemplate("news_brief_stack", "news", slots=[
        _slot("s1", "col2", 2, 9.0, 18, 30),
        _slot("s2", "brief", 1, 1.4, 1, 2, count=8),
    ]),
    PageTemplate("opinion_editorial", "opinion", slots=[
        _slot("s1", "col2", 2, 12.0, 21, 36),
        _slot("s2", "col2", 2, 12.0, 21, 36),
        _slot("s3", "brief", 1, 1.4, 1, 2, count=3),
    ]),
    PageTemplate("opinion_op_ed", "opinion", slots=[
        _slot("s1", "col3", 3, 10.0, 27, 45),
        _slot("s2", "col2", 2, 10.0, 21, 33),
        _slot("s3", "quote", 2, 3.0, visual=True),
    ]),
    PageTemplate("feature_spread", "feature", art_led=True, slots=[
        _slot("s1", "lead6", 6, 9.0, 42, 66),
        _slot("s2", "photo", 8, 5.0, visual=True),
        _slot("s3", "brief", 1, 1.4, 1, 2, count=2),
    ]),
    PageTemplate("back_sport", "back", slots=[
        _slot("s1", "col3", 3, 9.0, 24, 39),
        _slot("s2", "col2", 2, 9.0, 18, 30),
        _slot("s3", "photo", 3, 4.0, visual=True),
        _slot("s4", "brief", 1, 1.4, 1, 2, count=4),
    ]),
]

ALL_TEMPLATES = FRONT_TEMPLATES + INNER_TEMPLATES

#: Appendix B: the paper's running order, and which template family serves it.
#: The Hindu's weekday sequence, which this paper follows: the front page, then the
#: nation, the states, the world, business, sport, and only then the editorial and
#: opinion pages. Editorial before the news is not a newspaper, it is a magazine.
#: The order the pages appear in, which is the order of the page plan in
#: config/pages.yaml. A fixed 15-page paper reads in this sequence.
SECTION_ORDER = ["front", "national", "states", "editorial", "opinion", "city",
                 "courts", "world", "analysis", "business", "markets", "sport",
                 "science", "technology", "back"]

#: What each section is called in the folio and in the page plan. The keys are what
#: the classifier and the desk config use; these are what a reader sees.
SECTION_TITLES = {
    "front": "Front",
    "national": "Nation",
    "states": "States",
    "world": "World",
    "business": "Business",
    "sport": "Sport",
    "editorial": "Editorial & Opinion",
    "opinion": "Opinion",
    "science": "Science",
    "technology": "Science & Technology",
    "city": "City",
    "courts": "Courts",
    "markets": "Markets",
    "analysis": "Analysis",
    "back": "Back",
}

SECTION_TEMPLATE = {
    "front": "front_single_lead",
    "city": "news_three_col",
    "states": "news_three_col",
    "national": "news_lead_2col",
    "editorial": "opinion_editorial",
    "opinion": "opinion_op_ed",
    "world": "news_lead_2col",
    "business": "news_lead_2col",
    "courts": "news_lead_2col",
    "markets": "news_lead_2col",
    "analysis": "news_lead_2col",
    "sport": "back_sport",
    "back": "back_sport",
}


def mismatch(template: PageTemplate, ci_needs: list[float]) -> float:
    """Total inches by which a template's slots miss the copy it must hold.

    Spec 9.2's assignment test: for each slot, pair the largest needs with the
    largest slots, and add up how far each one misses. A story smaller than its
    slot wastes space; a story larger cannot be set without cutting, which this
    project does not do - so the miss is counted either way.
    """
    slots = sorted(template.copy_slots, key=lambda s: -s.capacity)
    needs = sorted(ci_needs, reverse=True)
    total = 0.0
    for index, slot in enumerate(slots):
        need = needs[index] if index < len(needs) else 0.0
        total += abs(slot.capacity - need)
    # copy with nowhere to go is a complete miss
    for need in needs[len(slots):]:
        total += need
    return total


def choose_template(candidates: list[PageTemplate], ci_needs: list[float]) -> PageTemplate:
    """The template with the smallest total mismatch. Deterministic on ties."""
    return min(candidates, key=lambda t: (mismatch(t, ci_needs), t.name))


def templates_for(kind: str) -> list[PageTemplate]:
    pool = [t for t in ALL_TEMPLATES if t.page_kind == kind]
    return pool or INNER_TEMPLATES
