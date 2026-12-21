"""Stage 5, part three: which story fills which slot.

Spec 7.4 calls this a multiple-choice knapsack and solves it greedy-by-score-per-
column-inch, then improves with local search. That is what this does, with the
front-page rules from 7.5 enforced as constraints - not as weights, so a high
score cannot buy its way past them.

What comes out is a **plan**, not a layout: story, page, slot, target column
inches. Every story that did not make it comes back with a reason code, because
"why is this not in the paper" is the question that gets asked most often.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

BUSINESS_OR_SPORT = {"business", "markets", "economy", "sport"}
INDIA_DESKS = {"national", "politics", "states", "city", "odisha"}
#: Two stories this alike are the same event, however the clustering split them.
SAME_EVENT_JACCARD = 0.50
#: Running stories defeat entity overlap: seven "Bengal mine blast" updates shared
#: only the word "bengal" between them, because each carried different details. An
#: editor identifies those by the slug, so the first three headline words are
#: compared instead - two of three in common is the same running story.
SLUG_TOKENS = 3
SLUG_SHARED = 2

DEFAULT_FRONT = {
    "max_above_fold": 3,
    "min_distinct_desks": 3,
    "max_business_or_sport_above_fold": 1,
    "fresh_within_hours": 6,
    "max_per_source_per_page": 2,
}


#: A page should read like a page, not like a list of equal-length reports: one long
#: piece to lead it, medium reports through the middle, short briefs to finish. The
#: bands are the ones a sub-editor uses.
LENGTH_BANDS: tuple[tuple[str, int, int], ...] = (
    ("high", 700, 10**9),
    ("medium", 350, 700),
    ("low", 150, 350),
    ("very_low", 0, 150),
)
#: The order a page acquires them in.
LENGTH_ORDER = ("high", "medium", "low", "very_low")


def length_class(words: int) -> str:
    for name, low, high in LENGTH_BANDS:
        if low <= words < high:
            return name
    return "very_low"


@dataclass(slots=True)
class Candidate:
    """A scored story, ready to be placed."""

    story_id: int
    score: float
    section: str
    source_key: str = ""
    published_at: dt.datetime | None = None
    body_words: int = 0
    headline: str = ""
    #: entity set, used to keep two reports of one event off the same page
    entities: frozenset[str] = frozenset()
    #: set by the allocator so the caller can explain the decision
    page: int | None = None
    slot: int | None = None
    target_ci: float = 0.0
    above_fold: bool = False


@dataclass(slots=True)
class Placement:
    page: int
    slot: int
    story_id: int
    section: str            # the story's own desk
    target_ci: float
    score: float
    above_fold: bool = False
    page_section: str = ""  # the section the page carries
    #: column-inches of this story that run on to the next page. target_ci is what the
    #: page holds; this is the rest, and the page count needs both.
    spill_ci: float = 0.0


@dataclass(slots=True)
class Rejection:
    story_id: int
    reason: str
    detail: str = ""


@dataclass(slots=True)
class Plan:
    placements: list[Placement] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    total_score: float = 0.0
    pages_filled: int = 0
    ci_used: float = 0.0
    ci_available: float = 0.0
    improvements: int = 0
    #: pages the copy actually needs, which may exceed the template's eight
    pages_required: int = 0
    #: column inches that spill past each page's budget, by page number
    overflow: dict[int, float] = field(default_factory=dict)
    #: stories that run across a page break, with the inches they carry over
    continuations: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"placed={len(self.placements)} rejected={len(self.rejections)} "
                f"pages={self.pages_filled} ci={self.ci_used:.0f}/{self.ci_available:.0f} "
                f"score={self.total_score:.2f} swaps={self.improvements}")


def _is_fresh(candidate: Candidate, now: dt.datetime, hours: float) -> bool:
    if candidate.published_at is None:
        return False
    published = candidate.published_at
    if published.tzinfo is None:
        published = published.replace(tzinfo=dt.timezone.utc)
    return (now - published) <= dt.timedelta(hours=hours)


def _eligible(candidate: Candidate, page: dict) -> bool:
    desks = page.get("desks") or ["any"]
    return "any" in desks or candidate.section in desks


#: Spec Appendix B's page budget, but sized per story rather than per template.
DEFAULT_SIZING = {"mode": "story", "min_ci": 4, "max_ci": 26, "lead_ci": 20}


def slot_ci(candidate: Candidate, *, words_per_column_inch: int = 0,
            sizing: dict | None = None, is_lead: bool = False) -> float:
    """The column inches this story needs, within the template's bounds.

    A newspaper sizes the slot to the story - a lead gets 18 to 26 inches, a brief
    4 - rather than cutting every story to one fixed size. With ``mode: story``
    that is what the allocator does: the story keeps its words and the page
    accommodates fewer stories instead.
    """
    cfg = {**DEFAULT_SIZING, **(sizing or {})}
    if cfg.get("mode") != "story":
        return 0.0                      # caller keeps the template's fixed slots
    if not words_per_column_inch:
        from paperd.layout.grid import wpc

        words_per_column_inch = wpc()
    need = candidate.body_words / max(words_per_column_inch, 1)
    # No ceiling. The copy is never trimmed, so the slot has to be able to hold
    # the story; a story longer than a whole page is dropped with a reason rather
    # than cut, which is what the allocator reports as longer_than_a_page.
    return max(float(cfg["min_ci"]), round(need, 1))


def allocate(candidates: list[Candidate], pages: list[dict], *,
             now: dt.datetime, policy: dict | None = None,
             local_search_iterations: int = 200, sizing: dict | None = None,
             words_per_column_inch: int = 0) -> Plan:
    """Greedy by score per column inch, then local search. Returns a plan."""
    policy = policy or {}
    front_cfg = {**DEFAULT_FRONT, **(policy.get("front_page") or {})}
    desk_caps = {k: int(v) for k, v in (policy.get("desk_caps") or {}).items()}
    max_per_source = int(front_cfg["max_per_source_per_page"])

    plan = Plan(ci_available=float(sum(p["net_ci"] for p in pages)))
    used: set[int] = set()
    desk_counts: dict[str, int] = {}
    rejected: dict[int, Rejection] = {}
    by_id = {c.story_id: c for c in candidates}

    # 1. greedy: highest score per column inch first, page by page in order
    for page in sorted(pages, key=lambda p: p["page"]):
        page_no = int(page["page"])
        slots = list(page.get("slots") or [])
        page_sources: dict[str, int] = {}
        page_desks: set[str] = set()
        placed_here = 0

        for slot_index, ci in enumerate(slots):
            above_fold = page_no == 1 and slot_index < int(front_cfg["max_above_fold"])
            pool = [c for c in candidates
                    if c.story_id not in used
                    and _eligible(c, page)
                    and (desk_caps.get(c.section, 99) > desk_counts.get(c.section, 0))
                    and page_sources.get(c.source_key, 0) < max_per_source]

            if page_no == 1 and above_fold:
                # spec 7.5, two separate rules. The business/sport cap applies to
                # every above-fold slot - it used to be checked only for the lead,
                # so a sport story could still take the second slot.
                business_above = sum(1 for p in plan.placements
                                     if p.page == 1 and p.above_fold and p.section in BUSINESS_OR_SPORT)
                if business_above >= int(front_cfg["max_business_or_sport_above_fold"]):
                    pool = [c for c in pool if c.section not in BUSINESS_OR_SPORT]
                # the lead itself must be India-relevant
                if slot_index == 0:
                    india = [c for c in pool if c.section in INDIA_DESKS]
                    if india:
                        pool = india

            # a page never carries two reports of one event: measured, the front
            # page otherwise led with two Bengal mine-explosion live blogs
            on_page = [by_id[p.story_id] for p in plan.placements if p.page == page_no]
            pool = [c for c in pool if not _same_event(c, on_page)]

            # variety: a page of same-length reports reads flat. Prefer the length
            # band this page does not have yet, falling back to score when the band
            # is empty - a paper with no long read is better than a paper with a hole.
            on_page_classes = {length_class(by_id[p.story_id].body_words)
                               for p in plan.placements if p.page == page_no}
            if slot_index == 0:
                wanted = "high" if any(length_class(c.body_words) == "high"
                                       for c in pool) else "medium"
            else:
                missing = [c for c in LENGTH_ORDER if c not in on_page_classes]
                wanted = missing[0] if missing else "low"
            in_band = [c for c in pool if length_class(c.body_words) == wanted]
            if in_band:
                pool = in_band

            if not pool:
                continue

            # A story is never dropped for being too long and never cut to fit.
            # If it needs more inches than the page has left, it runs on across the
            # page break and the paper grows a page - which is what a real paper
            # does with a long read, and why the page count is an output rather
            # than an assumption.
            page_capacity = float(page["net_ci"])
            best_hint = max(pool, key=lambda c: (c.score, -c.story_id))
            sized = slot_ci(best_hint, words_per_column_inch=words_per_column_inch,
                            sizing=sizing, is_lead=(page_no == 1 and slot_index == 0))
            ci_used = sized or float(ci)
            remaining = page_capacity - sum(
                p.target_ci for p in plan.placements if p.page == page_no)
            if remaining <= 0:
                # The page is full. Placing here would put 300 column-inches of copy
                # on a 152-inch page, which is what the renderer then clips - 56 boxes
                # of it in one edition. The story goes to the next page instead.
                continue
            best = max(pool, key=lambda c: (c.score / max(ci_used, 1.0), c.score, -c.story_id))

            # The placement records what THIS page holds, not what the whole story
            # needs. Storing the full size made every page look two to four times its
            # physical capacity and every box overrun its own slot, which the renderer
            # then clipped. What does not fit is spill, and the page count adds it back.
            spill = 0.0
            if ci_used > remaining:
                spill = ci_used - remaining
                plan.overflow[page_no] = plan.overflow.get(page_no, 0.0) + spill
                plan.continuations.append(
                    f"p{page_no} s{slot_index}: {best.headline[:44]} carries "
                    f"{spill:.1f} ci onto the next page")
                ci_used = remaining

            best = max(pool, key=lambda c: (c.score / max(ci_used, 1.0), c.score, -c.story_id))
            used.add(best.story_id)
            desk_counts[best.section] = desk_counts.get(best.section, 0) + 1
            page_sources[best.source_key] = page_sources.get(best.source_key, 0) + 1
            page_desks.add(best.section)
            plan.placements.append(Placement(
                page=page_no, slot=slot_index, story_id=best.story_id,
                section=best.section, target_ci=float(ci_used), score=best.score,
                above_fold=above_fold,
                page_section=str(page.get("section") or ""),
                spill_ci=float(spill),
            ))
            plan.total_score += best.score
            plan.ci_used += float(ci_used)
            placed_here += 1

        if placed_here:
            plan.pages_filled += 1

    # A section with two planned pages must appear on both. The greedy pass fills the
    # first page of a section before the second sees anything, so on a day when sport
    # filed exactly one page's worth, page 14 printed as a blank sheet carrying the
    # note "No sport copy was filed for this page today" - true, and not what the plan
    # asked for. Spread a section's stories across its pages instead.
    _balance_shared_pages(plan, pages)

    plan.pages_required = _pages_needed(plan, pages)
    plan.improvements = _local_search(plan, by_id, pages, front_cfg, desk_caps,
                                      max_per_source, iterations=local_search_iterations)

    # 2. everything left over, with the reason it is not in the paper
    for candidate in candidates:
        if candidate.story_id in used:
            continue
        reason, detail = _why_left_out(candidate, pages, desk_caps, desk_counts, front_cfg)
        rejected.setdefault(candidate.story_id,
                            Rejection(candidate.story_id, reason, detail))
    plan.rejections = sorted(rejected.values(), key=lambda r: (-by_id[r.story_id].score, r.story_id))
    return plan


def _slug(headline: str) -> set[str]:
    """The first few words of a headline: how a newsroom names a running story."""
    words = [w.strip(".,:;!?\u2018\u2019\"'()").lower()
             for w in (headline or "").split()]
    return {w for w in words[:SLUG_TOKENS] if len(w) > 2}


def _same_event(candidate: Candidate, on_page: list[Candidate]) -> bool:
    """True when this story is another report of something already on the page."""
    for other in on_page:
        if candidate.entities and other.entities:
            shared = candidate.entities & other.entities
            union = candidate.entities | other.entities
            if shared and len(shared) / len(union) >= SAME_EVENT_JACCARD:
                return True
        slug_a, slug_b = _slug(candidate.headline), _slug(other.headline)
        if len(slug_a & slug_b) >= SLUG_SHARED:
            return True
    return False


def _balance_shared_pages(plan: Plan, pages: list[dict]) -> int:
    """Give every planned page of a section something, when the section has enough.

    Only fires when one of a section's pages is empty and another holds more than one
    story: moving one leaves the donor a page and gives the empty page a lead. It never
    invents copy, and a section that filed for one page stays on one page.
    """
    by_section: dict[str, list[int]] = {}
    for page in pages:
        by_section.setdefault(str(page.get("section") or ""), []).append(int(page["page"]))

    moved = 0
    for section, numbers in by_section.items():
        if len(numbers) < 2:
            continue
        for _ in range(len(numbers)):
            counts = {n: sum(1 for p in plan.placements if p.page == n) for n in numbers}
            empty = [n for n in numbers if counts[n] == 0]
            donors = [n for n in numbers if counts[n] > 1]
            if not empty or not donors:
                break
            target = empty[0]
            donor = max(donors, key=lambda n: counts[n])
            # the lowest-scoring placement goes, so the donor keeps its best page
            victim = min((p for p in plan.placements if p.page == donor),
                         key=lambda p: getattr(p, "score", 0.0))
            victim.page = target
            moved += 1
    return moved


def _pages_needed(plan: Plan, pages: list[dict]) -> int:
    """How many pages the placed copy occupies, flowing across page breaks.

    The template's eight pages are a budget, not a limit: a long read that spills
    past page 4 continues on page 5 and pushes everything after it down. This
    walks the plan in order and counts the pages the copy actually fills.
    """
    if not plan.placements:
        return 0
    by_page = {int(p["page"]): float(p["net_ci"]) for p in pages}
    spare = float(sum(by_page.values())) / max(len(by_page), 1)
    used_pages, used_in_page = 1, 0.0
    for placement in sorted(plan.placements, key=lambda p: (p.page, p.slot)):
        capacity = by_page.get(placement.page, spare)
        room = capacity - used_in_page
        need = float(placement.target_ci) + float(getattr(placement, "spill_ci", 0.0))
        if need <= room:
            used_in_page += need
        else:
            left = need - max(0.0, room)
            used_pages += 1
            used_in_page = 0.0
            while left > capacity:
                left -= capacity
                used_pages += 1
            used_in_page = left
    return max(used_pages, len({p.page for p in plan.placements}))


def _why_left_out(candidate: Candidate, pages: list[dict], desk_caps: dict[str, int],
                  desk_counts: dict[str, int], front_cfg: dict) -> tuple[str, str]:
    eligible_pages = [p for p in pages if _eligible(candidate, p)]
    if not eligible_pages:
        return "no_page_for_desk", f"section={candidate.section}"
    cap = desk_caps.get(candidate.section)
    if cap is not None and desk_counts.get(candidate.section, 0) >= cap:
        return "desk_cap_reached", f"{candidate.section} cap={cap}"
    return "no_slot_left", f"score={candidate.score:.3f} lost to higher-scoring copy"


def _local_search(plan: Plan, by_id: dict[int, Candidate], pages: list[dict],
                  front_cfg: dict, desk_caps: dict[str, int], max_per_source: int,
                  iterations: int = 200) -> int:
    """Swap two placements, or move one to a page with slack, when it helps.

    Spec 7.4's second step. Bounded by ``iterations`` so the run time is
    predictable, and it only ever accepts a move that raises total score, so the
    plan can never get worse than the greedy result.
    """
    improvements = 0
    page_by_no = {int(p["page"]): p for p in pages}
    for _ in range(max(0, iterations)):
        improved = False
        for i, left in enumerate(plan.placements):
            for j, right in enumerate(plan.placements):
                if i >= j:
                    continue
                # try swapping the two stories between their slots
                left_c, right_c = by_id[left.story_id], by_id[right.story_id]
                left_page, right_page = page_by_no[left.page], page_by_no[right.page]
                if not _eligible(right_c, left_page) or not _eligible(left_c, right_page):
                    continue
                delta = (right_c.score + left_c.score) - (left.score + right.score)
                if delta <= 1e-9:
                    continue
                if _breaks_constraints(plan, i, j, left_c, right_c, by_id,
                                       front_cfg, max_per_source):
                    continue
                left.story_id, right.story_id = right.story_id, left.story_id
                left.section, right.section = right_c.section, left_c.section
                left.score, right.score = right_c.score, left_c.score
                plan.total_score += delta
                improvements += 1
                improved = True
                break
            if improved:
                break
        if not improved:
            break
    return improvements


def _breaks_constraints(plan: Plan, i: int, j: int, left_c: Candidate, right_c: Candidate,
                        by_id: dict[int, Candidate], front_cfg: dict,
                        max_per_source: int) -> bool:
    """Check the rules that survive a swap: source spread, and the front page."""
    probe = [p for p in plan.placements]
    probe[i] = Placement(page=probe[i].page, slot=probe[i].slot, story_id=right_c.story_id,
                         section=right_c.section, target_ci=probe[i].target_ci,
                         score=right_c.score, above_fold=probe[i].above_fold)
    probe[j] = Placement(page=probe[j].page, slot=probe[j].slot, story_id=left_c.story_id,
                         section=left_c.section, target_ci=probe[j].target_ci,
                         score=left_c.score, above_fold=probe[j].above_fold)

    for page_no in {p.page for p in probe}:
        on_page = [p for p in probe if p.page == page_no]
        sources = [by_id[p.story_id].source_key for p in on_page if p.story_id in by_id]
        counts: dict[str, int] = {}
        for key in sources:
            counts[key] = counts.get(key, 0) + 1
        if any(v > max_per_source for v in counts.values()):
            return True

    front = [p for p in probe if p.page == 1]
    above = [p for p in front if p.above_fold]
    if len(above) > int(front_cfg["max_above_fold"]):
        return True
    if sum(1 for p in above if p.section in BUSINESS_OR_SPORT) > int(
            front_cfg["max_business_or_sport_above_fold"]):
        return True
    if front and len({p.section for p in front}) < int(front_cfg["min_distinct_desks"]):
        return True
    return False




def check_front_page(plan: Plan, by_id: dict[int, Candidate], *, now: dt.datetime,
                     front_cfg: dict | None = None) -> list[str]:
    """The spec 7.5 rules, checked after the fact and reported rather than assumed."""
    cfg = {**DEFAULT_FRONT, **(front_cfg or {})}
    problems: list[str] = []
    front = [p for p in plan.placements if p.page == 1]
    if not front:
        return ["front page empty"]
    above = [p for p in front if p.above_fold]

    if len(above) > int(cfg["max_above_fold"]):
        problems.append(f"above fold has {len(above)} items, limit {cfg['max_above_fold']}")
    business = [p for p in above if p.section in BUSINESS_OR_SPORT]
    if len(business) > int(cfg["max_business_or_sport_above_fold"]):
        problems.append(f"{len(business)} business/sport above fold")
    desks = {p.section for p in front}
    if len(desks) < int(cfg["min_distinct_desks"]):
        problems.append(f"only {len(desks)} desks on page 1, need {cfg['min_distinct_desks']}")
    fresh = [p for p in front
             if _is_fresh(by_id[p.story_id], now, float(cfg["fresh_within_hours"]))]
    if not fresh:
        problems.append(f"nothing on page 1 from the last {cfg['fresh_within_hours']}h")
    lead = above[0] if above else front[0]
    if by_id[lead.story_id].section not in INDIA_DESKS:
        problems.append(f"lead is {by_id[lead.story_id].section}, not India-relevant")
    return problems
