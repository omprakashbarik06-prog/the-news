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

#: Below this, the copy is a headline fragment or feed furniture rather than a
#: story. A slot that small cannot be set: the box would print its headline and
#: clip the body to nothing.
MIN_SETTABLE_WORDS = 25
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
    #: slots whose copy is longer than the slot; never trimmed, always reported
    trimmed: list[str] = field(default_factory=list)
    removed: dict[str, int] = field(default_factory=dict)
    changes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False
    samples: list[str] = field(default_factory=list)
    #: slots dropped because the story had no body to set. Dropped, not left empty:
    #: a slot with no copy becomes a box with a headline and nothing under it, which
    #: the reader sees and the gate refuses.
    empty_slots: list[str] = field(default_factory=list)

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
    from paperd.layout.grid import wpc as _wpc

    # measured from the type, not a number carried over from another page size
    wpc = int(fit_cfg.get("words_per_column_inch") or _wpc())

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
            # This slot cannot be set. Leaving it in the plan produced a box with a
            # headline and no copy - two of them blocked a release. Drop the slot so
            # the page re-packs without it, and name it so the cause is visible.
            report.empty_slots.append(
                f"p{slot.page} s{slot.slot}: story {slot.story_id} has no body text")
            if not dry_run:
                session.delete(slot)
                report.slots -= 1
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

        # A body made entirely of furniture - "Subscribe to our newsletter", "Follow us
        # on X", "READ MORE:" - survives the paragraph split and is then emptied by the
        # cleaning rules. The article has body text, so it passed the editorial's check,
        # and it still leaves a box with a headline and nothing under it. There is no
        # copy to set: drop the slot so the page re-packs, rather than printing a hole.
        # A fragment is not a story. Cleaning can reduce a 400-word article to eight
        # words of feed furniture - "K & K - / - 51 -", "photograph held" - and the
        # check below only asked whether ANYTHING survived. Eight words became a slot,
        # the slot was sized to half a column-inch, and the front page printed a
        # headline with nothing under it: seven of them in a row across the foot.
        settable_words = len(" ".join(styled.paragraphs).split())
        if styled.paragraphs and settable_words < MIN_SETTABLE_WORDS:
            report.empty_slots.append(
                f"p{slot.page} s{slot.slot}: story {slot.story_id} left {settable_words} "
                f"words after cleaning - a fragment, not a story")
            if not dry_run:
                session.delete(slot)
                report.slots -= 1
            continue

        if not styled.paragraphs:
            report.empty_slots.append(
                f"p{slot.page} s{slot.slot}: story {slot.story_id} had nothing settable "
                f"after cleaning")
            if not dry_run:
                session.delete(slot)
                report.slots -= 1
            continue

        reserve = _reserve_paragraphs(session, story.id if story else 0,
                                      article.id if article else None)

        # The operator's rule, absolute: the story is never trimmed. Every word
        # the publisher wrote is set, and the slot is expected to be sized to it.
        # If that overflows the page, the run says so by name and the composer
        # deals with it - it does not quietly lose the end of the story.
        needed_ci = sum(len(p.split()) for p in styled.paragraphs) / max(wpc, 1)
        if needed_ci > slot.target_ci * 1.15:
            report.trimmed.append(
                f"p{slot.page} s{slot.slot}: copy needs {needed_ci:.0f} ci, "
                f"slot has {slot.target_ci:.0f} ci - NOT trimmed, the slot must grow")
        fitted = fit_copy(
            styled.paragraphs, slot.target_ci,
            words_per_column_inch=wpc,
            tolerance=float(fit_cfg.get("tolerance", 0.05)),
            overflow_accept=float(fit_cfg.get("overflow_accept", 0.03)),
            protect_first=int(fit_cfg.get("protect_first", 2)),
            reserve=reserve,
            preserve=not trim,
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
