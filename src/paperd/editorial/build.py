"""Stage 5 orchestration: filter, score, allocate, persist the plan.

Reads what stages 1 to 4 produced and writes a plan: which story fills which slot
on which page, at what target length. The copy desk then fits text to those
targets, so the plan fixes length before any copy is trimmed.

Two records come out, and both matter:

* ``plan_slots``  - the paper, page by page.
* ``plan_rejections`` - everything that did not make it, with a reason code.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import yaml
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from paperd.settings import settings
from paperd.editorial import allocate as al
from paperd.editorial.filters import Candidate as FilterCandidate, MIN_BODY_WORDS
from paperd.editorial.filters import why_unprintable
from paperd.editorial.score import Scorable, score_story
from paperd.store.models import Article, PlanRejection, PlanSlot, Source, Story


@dataclass(slots=True)
class EditorialReport:
    candidates: int = 0
    filtered_out: int = 0
    placed: int = 0
    pages_filled: int = 0
    ci_used: float = 0.0
    ci_available: float = 0.0
    #: pages the copy needs, which may exceed the template's eight
    pages_required: int = 0
    template_pages: int = 0
    continuations: list[str] = field(default_factory=list)
    total_score: float = 0.0
    improvements: int = 0
    rejections: dict[str, int] = field(default_factory=dict)
    front_page_problems: list[str] = field(default_factory=list)
    dry_run: bool = False
    plan: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"candidates={self.candidates} filtered={self.filtered_out} "
                f"placed={self.placed} pages={self.pages_filled} "
                f"ci={self.ci_used:.0f}/{self.ci_available:.0f} score={self.total_score:.2f}")


#: Columns added after the first release. A database cached between runs predates
#: them, and a SELECT that names a missing column takes the whole stage down.
LATE_COLUMNS = (
    ("plan_slots", "page_section", "VARCHAR(64) DEFAULT ''"),
    ("stories", "independent", "INTEGER DEFAULT 0"),
)


def _ensure_page_section_column(session) -> None:
    """Add the columns a cached database from an earlier run is missing.

    The workflow caches the database between editions, so a column added today is
    absent from the file tomorrow's run starts with. This runs first in the editorial
    because that is the first stage to SELECT a Story - the cluster stage heals itself
    too, but it never gets the chance if the editorial has already died on the query.
    """
    from sqlalchemy import text

    for table, column, ddl in LATE_COLUMNS:
        try:
            session.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            session.commit()
        except Exception:
            session.rollback()


def load_pages(slots_scale: float | dict[str, float] = 1.0) -> list[dict]:
    """The page plan, asking each page for more slots.

    ``slots_scale`` is either one number for the whole paper or a mapping of section
    to number. The mapping is what the refill loop uses: only the sections whose pages
    came out thin are asked for more, so a page that is already full is not disturbed.
    """
    if isinstance(slots_scale, dict):
        out = []
        for page in (yaml.safe_load(
                (settings.config_dir / "pages.yaml").read_text(encoding="utf-8")) or {}
                ).get("pages") or []:
            scale = float(slots_scale.get(str(page.get("section") or ""), 1.0))
            slots = list(page.get("slots") or [])
            if not slots or scale <= 1.0:
                out.append(page)
                continue
            want = max(len(slots), int(round(len(slots) * scale)))
            out.append({**page, "slots": [slots[i % len(slots)] for i in range(want)]})
        return out
    return _load_pages_flat(slots_scale)


def _load_pages_flat(slots_scale: float = 1.0) -> list[dict]:
    """The page plan, optionally asking each page for more slots.

    A plan sized for one edition cannot fill a paper that has grown, and the fill gate
    is what notices. Rather than print a thin paper, the run asks for more slots and
    goes back to the editorial: the copy is already in the database, it simply was not
    called up.
    """
    path = settings.config_dir / "pages.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    pages = data.get("pages") or []
    if slots_scale <= 1.0:
        return pages
    out = []
    for page in pages:
        slots = list(page.get("slots") or [])
        if not slots:
            out.append(page)
            continue
        want = max(len(slots), int(round(len(slots) * slots_scale)))
        out.append({**page, "slots": [slots[i % len(slots)] for i in range(want)]})
    return out


def load_sizing() -> tuple[dict, int]:
    """The slot-sizing policy and the words-per-column-inch figure."""
    path = settings.config_dir / "pages.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    # the config may override, but the fallback is measured, never assumed
    from paperd.layout.grid import wpc

    return data.get("sizing") or {}, int(data.get("words_per_column_inch") or wpc())


def load_policy() -> dict:
    path = settings.config_dir / "desks.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("editorial") or {}


def _load_rows(session: Session, edition_date: dt.date | None,
               window_days: int = 1):
    """Stories available to this edition: today's, and the recent ones not yet printed.

    Only today's stories used to be considered, and a single morning does not produce a
    newspaper. Measured on a real run:

        194 sources, 3,298 items seen, 3,031 already stored, 267 new
        267 new articles -> 84 stories -> a paper at 54.8 per cent

    The paper needs ~150-200 stories for sixteen pages. A day's new items are one third
    of that, and no amount of layout work invents the rest - which is why the fill has
    been stuck in the fifties while every other stage measured honestly.

    A real paper draws on the last few days and does not reprint what it has already
    run. That is the rule the operator set: keep a memory of previous editions, ignore
    what was covered yesterday unless it has moved on. So: a window of days, minus the
    stories already placed in an earlier edition. The novelty score still demotes
    yesterday's news; this only stops the pool being a single morning wide.
    """
    query = (
        select(Story, Article, Source)
        .join(Article, Article.id == Story.representative_id, isouter=True)
        .join(Source, Source.id == Article.source_id, isouter=True)
    )
    if edition_date is not None:
        if window_days > 1:
            start = edition_date - dt.timedelta(days=window_days - 1)
            query = query.where(Story.edition_date >= start)
            query = query.where(Story.edition_date <= edition_date)
            # never reprint a story an earlier edition already carried
            printed = select(PlanSlot.story_id).where(
                PlanSlot.edition_date < edition_date,
                PlanSlot.story_id.isnot(None))
            query = query.where(Story.id.notin_(printed))
        else:
            query = query.where(Story.edition_date == edition_date)
    return session.execute(query.order_by(Story.id)).all()


def build(session: Session, *, edition_date: dt.date | None = None,
          now: dt.datetime | None = None, dry_run: bool = False,
          slots_scale: float | dict[str, float] = 1.0,
          min_words: int | None = None,
          window_days: int = 1) -> EditorialReport:
    _ensure_page_section_column(session)
    if isinstance(edition_date, str):
        edition_date = dt.date.fromisoformat(edition_date)
    now = now or dt.datetime.now(dt.timezone.utc)
    report = EditorialReport(dry_run=dry_run)

    pages = load_pages(slots_scale)
    policy = load_policy()
    biggest = (max(slots_scale.values()) if isinstance(slots_scale, dict)
               else float(slots_scale))
    if biggest > 1.0 and policy.get("desk_caps"):
        # A cap of eight sport stories is right for an eight-page paper and starves a
        # twenty-eight page one. Asking for more slots is asking for a bigger paper, so
        # the caps grow with it - otherwise the extra slots stay empty because the
        # desks are not allowed to fill them.
        policy = {**policy, "desk_caps": {
            k: max(int(v), int(round(int(v) * (
                float(slots_scale.get(k, 1.0)) if isinstance(slots_scale, dict)
                else biggest))))
            for k, v in policy["desk_caps"].items()}}
    sizing, wpc = load_sizing()
    if not pages:
        return report

    rows = _load_rows(session, edition_date, window_days=window_days)
    report.candidates = len(rows)
    if not rows:
        return report

    scorable: list[al.Candidate] = []
    rejections: list[tuple[int, str, str, str]] = []

    for story, article, source in rows:
        body_words = (article.word_count if article else 0) or 0
        section = (article.section if article else None) or "national"
        filtered = FilterCandidate(
            story_id=story.id,
            headline=story.headline or "",
            summary=(article.summary if article else "") or "",
            body_text=((article.body_text if article else "") or "")[:1500],
            body_words=body_words,
            has_body=bool((article.body_text or "").strip()) if article else False,
            published_at=article.published_at if article else None,
            language=(article.language if article else "en") or "en",
            url=(article.canonical_url if article else "") or "",
            rights=(article.rights if article else "excerpt") or "excerpt",
            novelty=story.novelty,
            section=section,
        )
        blocked = why_unprintable(
            filtered,
            min_words=min_words if min_words is not None else MIN_BODY_WORDS)
        if blocked:
            reason, detail = blocked
            report.filtered_out += 1
            rejections.append((story.id, "filtered", reason, detail))
            continue

        scored = score_story(
            Scorable(
                story_id=story.id,
                headline=story.headline or "",
                section=section,
                authority=float(source.authority) if source is not None else 0.75,
                outlets=story.corroboration or 1,
                body_words=body_words,
                published_at=article.published_at if article else None,
                novelty=story.novelty,
                novelty_score=story.novelty_score or 0.0,
                section_confidence=(article.section_confidence if article else 0.0) or 0.0,
                rights=(article.rights if article else "excerpt") or "excerpt",
                summary=(article.summary if article else "") or "",
                source_key=(source.key if source else "") or "",
                entities=list(story.entities or []),
            ),
            now=now,
            policy=policy,
        )
        scorable.append(al.Candidate(
            story_id=story.id,
            score=scored.total,
            section=section,
            source_key=(source.key if source else "") or "",
            published_at=article.published_at if article else None,
            body_words=body_words,
            headline=story.headline or "",
            entities=frozenset(story.entities or []),
        ))

    plan = al.allocate(scorable, pages, now=now, policy=policy,
                       sizing=sizing, words_per_column_inch=wpc)
    report.placed = len(plan.placements)
    report.pages_filled = plan.pages_filled
    report.ci_used = plan.ci_used
    report.ci_available = plan.ci_available
    report.pages_required = plan.pages_required
    report.template_pages = len(pages)
    report.continuations = plan.continuations
    report.total_score = plan.total_score
    report.improvements = plan.improvements

    by_id = {c.story_id: c for c in scorable}
    report.front_page_problems = al.check_front_page(
        plan, by_id, now=now, front_cfg=policy.get("front_page"))

    for rej in plan.rejections:
        rejections.append((rej.story_id, "not_placed", rej.reason, rej.detail))
    for _, _, reason, _ in rejections:
        report.rejections[reason] = report.rejections.get(reason, 0) + 1

    for placement in sorted(plan.placements, key=lambda p: (p.page, p.slot))[:6]:
        head = by_id[placement.story_id].headline
        report.plan.append(f"p{placement.page} s{placement.slot} "
                           f"{placement.target_ci:.0f}ci {placement.score:.3f} {head[:52]}")

    if dry_run:
        return report

    # persist: idempotent per edition
    if edition_date is not None:
        session.execute(delete(PlanSlot).where(PlanSlot.edition_date == edition_date))
        session.execute(delete(PlanRejection).where(PlanRejection.edition_date == edition_date))
    else:
        session.execute(delete(PlanSlot))
        session.execute(delete(PlanRejection))

    for placement in plan.placements:
        session.add(PlanSlot(
            edition_date=edition_date,
            page=placement.page,
            slot=placement.slot,
            story_id=placement.story_id,
            section=placement.section,
            page_section=placement.page_section,
            target_ci=placement.target_ci,
            score=placement.score,
            above_fold=placement.above_fold,
        ))
    for story_id, stage, reason, _detail in rejections:
        session.add(PlanRejection(
            edition_date=edition_date, story_id=story_id, stage=stage, reason=reason,
        ))
    session.commit()
    return report
