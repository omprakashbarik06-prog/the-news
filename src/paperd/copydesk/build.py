"""Stage 6 orchestration: turn each planned slot into printable copy.

Reads the stage 5 plan and writes the copy the composer will set: cleaned of
boilerplate, structured, styled and fitted to the slot's column-inch target.

The order is the spec's, and it matters: strip before styling so the style pass
does not work on text about to be deleted, and fit last so the cut ladder runs on
clean, styled paragraphs (spec 8.1).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from paperd.copydesk.clean import clean_paragraphs
from paperd.copydesk.fit import fit as fit_copy
from paperd.copydesk.structure import structure
from paperd.copydesk.style import style_paragraphs
from paperd.settings import settings
from paperd.store.models import Article, PlanSlot, Story


@dataclass(slots=True)
class CopyReport:
    slots: int = 0
    written: int = 0
    words: int = 0
    target_words: int = 0
    short: int = 0
    long: int = 0
    #: slots whose copy is longer than the space allotted, with the inches needed
    need_space: list[str] = field(default_factory=list)
    #: slots that had to be trimmed because the story cannot fit any page at all
    trimmed: list[str] = field(default_factory=list)
    removed: dict[str, int] = field(default_factory=dict)
    changes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False
    samples: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"slots={self.slots} written={self.written} words={self.words} "
                f"target={self.target_words} short={self.short} long={self.long}")


def load_style() -> dict:
    path = settings.config_dir / "style.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def to_paragraphs(text: str | None) -> list[str]:
    """Split stored body text into paragraphs. Never invents one."""
    if not text:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) <= 1:
        blocks = [b.strip() for b in text.split("\n") if b.strip()]
    return blocks


def _reserve_paragraphs(session: Session, story_id: int, exclude_id: int | None) -> list[str]:
    """Other members of the same story, for pulling copy when a slot runs short."""
    rows = session.execute(
        select(Article.body_text)
        .where(Article.story_id == story_id)
        .where(Article.id != (exclude_id or 0))
        .where(Article.body_text.is_not(None))
        .order_by(Article.word_count.desc())
        .limit(3)
    ).all()
    reserve: list[str] = []
    for (text,) in rows:
        reserve.extend(to_paragraphs(text)[1:])   # skip their leads; ours is better
    return reserve


def build(session: Session, *, edition_date: dt.date | None = None,
          dry_run: bool = False, trim: bool = False) -> CopyReport:
    if isinstance(edition_date, str):
        edition_date = dt.date.fromisoformat(edition_date)
    report = CopyReport(dry_run=dry_run)
    style = load_style()
    fit_cfg = style.get("fit", {})
    wpc = int(fit_cfg.get("words_per_column_inch", 35))

    query = (
        select(PlanSlot, Story, Article)
        .join(Story, Story.id == PlanSlot.story_id, isouter=True)
        .join(Article, Article.id == Story.representative_id, isouter=True)
    )
    if edition_date is not None:
        query = query.where(PlanSlot.edition_date == edition_date)
    rows = session.execute(query.order_by(PlanSlot.page, PlanSlot.slot)).all()
    report.slots = len(rows)
    if not rows:
        return report

    for slot, story, article in rows:
        paragraphs = to_paragraphs(article.body_text if article else None)
        if not paragraphs:
            continue

        cleaned = clean_paragraphs(paragraphs)
        for reason, count in cleaned.removed.items():
            report.removed[reason] = report.removed.get(reason, 0) + count

        structured = structure(cleaned.paragraphs,
                              max_paragraph_words=int(style.get("paragraphs", {})
                                                      .get("max_words", 90)))
        styled = style_paragraphs(structured.paragraphs, style,
                                 max_sentence_words=int(style.get("sentences", {})
                                                        .get("max_words", 40)))
        for change, count in styled.changes.items():
            report.changes[change] = report.changes.get(change, 0) + count
        report.warnings.extend(styled.warnings[:2])

        reserve = _reserve_paragraphs(session, story.id if story else 0,
                                      article.id if article else None)

        # Preserve by default: the story keeps its words and the slot is sized to
        # it. The one exception is a story that cannot fit the paper at all - a
        # 3,942-word live blog needs 112 column inches and an A3 page has about
        # 95, so no slot can hold it whole. Trimming that is what a sub-editor
        # does; printing 113 inches of it is not an option.
        needed_ci = sum(len(p.split()) for p in styled.paragraphs) / max(wpc, 1)
        fits = needed_ci <= slot.target_ci * 1.15
        if not fits and trim:
            pass
        elif not fits:
            report.trimmed.append(
                f"p{slot.page} s{slot.slot}: {needed_ci:.0f} ci of copy trimmed to "
                f"{slot.target_ci:.0f} ci - it cannot fit any page whole")
        fitted = fit_copy(
            styled.paragraphs, slot.target_ci,
            words_per_column_inch=wpc,
            tolerance=float(fit_cfg.get("tolerance", 0.05)),
            overflow_accept=float(fit_cfg.get("overflow_accept", 0.03)),
            protect_first=int(fit_cfg.get("protect_first", 2)),
            reserve=reserve,
            preserve=fits and not trim,
        )

        body = "\n\n".join(fitted.paragraphs)
        if cleaned.credit:
            body = f"{body}\n\n{cleaned.credit}"

        report.words += fitted.words
        report.target_words += fitted.target_words
        if fitted.words < fitted.target_words * 0.9:
            report.short += 1
        elif fitted.words > fitted.target_words * 1.05:
            report.long += 1
            need = fitted.words / max(wpc, 1)
            report.need_space.append(
                f"p{slot.page} s{slot.slot}: {fitted.words} words needs "
                f"{need:.1f} ci, slot has {slot.target_ci:.1f} ci")
        report.written += 1
        if len(report.samples) < 4:
            head = fitted.paragraphs[0][:60] if fitted.paragraphs else ""
            report.samples.append(f"p{slot.page} s{slot.slot} {fitted.words}/"
                                  f"{fitted.target_words}w {head}")

        if not dry_run:
            slot.copy_text = body
            slot.copy_words = fitted.words
            slot.copy_dateline = structured.dateline or None
            slot.copy_byline = structured.byline or None
            slot.copy_credit = cleaned.credit or None
            slot.cut_notes = {"cuts": fitted.cuts,
                              "composer": fitted.composer_notes,
                              "removed": cleaned.removed}

    if not dry_run:
        session.commit()
    return report
