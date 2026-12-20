"""Stage 6, step one: delete what is not the story.

Spec 8.2, the nine boilerplate categories, with the two cautions the spec attaches
to them taken seriously:

* Author biography needs BOTH signals before it is dropped - position (last two
  paragraphs) and affiliation keywords - or you delete a real closing paragraph
  about an institution.
* Wire credit chains are compressed, not deleted. Newspapers credit the agency.

Everything here deletes or replaces with a house form. Nothing rewrites a fact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- the categories -------------------------------------------------------

NEWSLETTER_CTA = re.compile(
    r"\b(subscribe|sign up|sign-up|join our|share this|leave a comment|"
    r"follow us|support our journalism|become a member)\b", re.IGNORECASE)

#: Lines about the page rather than in the story. They survive paragraph splitting
#: because they look like prose, and they are what a cleaned-to-nothing body is made of:
#: "photograph held", "K & K", a bare cut line. The front page printed seven of these as
#: headlines with no copy under them.
PAGE_FURNITURE = re.compile(
    r"^(?:photograph|photo|image|picture)\s+(?:held|not available|unavailable)\s*$"
    r"|^\s*k\s*&\s*k\b"
    r"|^\s*-\s*/\s*-\s*\d+\s*-\s*$",
    re.IGNORECASE)

RELATED = re.compile(
    r"^\s*(also read|read more|related|see also|read:|watch:|explained:)\b", re.IGNORECASE)

PAYWALL = re.compile(
    r"\b(subscribe to continue|this (post|article) is for (paid|premium) subscribers|"
    r"available to subscribers only|for subscribers only)\b", re.IGNORECASE)

SOCIAL = re.compile(
    r"(follow us on|@[\w.]+|share (this|on) (twitter|facebook|whatsapp)|"
    r"click here to (share|subscribe)|whatsapp channel)", re.IGNORECASE)

REPUBLISH = re.compile(
    r"\b(this (article|story|post) (was|has been) (originally )?(published|republished)|"
    r"republished with permission|first published (in|on))\b", re.IGNORECASE)

COPYRIGHT = re.compile(
    r"(©|\(c\)|copyright|all rights reserved)", re.IGNORECASE)

WIRE_CREDIT = re.compile(
    r"^\s*(reporting by|reported by|writing by|edited by|additional reporting by)"
    r"[^\n]{0,200}$", re.IGNORECASE)

IMAGE_CREDIT = re.compile(
    r"^\s*(photo|image|file photo|picture)\s*[:\-]", re.IGNORECASE)

#: A credit glued to the end of a sentence: "...in West Bengal. Photo Credit: Coal
#: Ministry". The anchored rule above cannot see this one, which is why it survived.
TRAILING_CREDIT = re.compile(
    r"\s*(?:\u2014|\u2013|-)?\s*(?:photo|image|picture)\s+(?:credit|courtesy)\s*:.*$",
    re.IGNORECASE)

#: A bare asset URL, or the tail of one, that a CMS left inside the copy - a media
#: id that lost its domain still ends in a file extension.
ASSET_URL = re.compile(r"(https?://\S+|\S+\.(?:jpe?g|png|gif|webp)\b)", re.IGNORECASE)
#: A UUID-like fragment: a media id with no extension at all.
ASSET_ID = re.compile(r"^\s*[0-9a-f]{6,}-[0-9a-f]{4}-[0-9a-f]{4}[0-9a-f-]*\s*$",
                      re.IGNORECASE)

BIO_AFFILIATION = re.compile(
    r"\b(is the author of|is a (senior )?(fellow|columnist|journalist|writer|editor|"
    r"correspondent|researcher|professor)|writes on|tweets at|views are (his|her|their) own|"
    r"the author is|his book|her book|their book)\b", re.IGNORECASE)

AGENCY = re.compile(r"\b(PTI|ANI|IANS|Reuters|AFP|Bloomberg|AP)\b")


@dataclass(slots=True)
class Cleaned:
    paragraphs: list[str] = field(default_factory=list)
    removed: dict[str, int] = field(default_factory=dict)
    cutlines: list[str] = field(default_factory=list)
    credit: str = ""
    paywall_teaser: bool = False

    def note(self, reason: str) -> None:
        self.removed[reason] = self.removed.get(reason, 0) + 1

    @property
    def words(self) -> int:
        return sum(len(p.split()) for p in self.paragraphs)


def _is_link_dense(paragraph: str) -> bool:
    """A related-links line is mostly titles and punctuation, not prose."""
    words = paragraph.split()
    if len(words) < 3:
        return False
    caps = sum(1 for w in words if w[:1].isupper())
    return caps / len(words) > 0.6 and len(words) < 30


def clean_paragraphs(raw: list[str], *, total: int | None = None) -> Cleaned:
    """Apply spec 8.2 to a list of paragraphs, in position-aware order."""
    out = Cleaned()
    paragraphs = [p.strip() for p in raw if p and p.strip()]
    n = total or len(paragraphs)

    for index, para in enumerate(paragraphs):
        position_from_end = n - index

        if COPYRIGHT.search(para) and len(para.split()) < 30:
            out.note("copyright"); continue

        if PAYWALL.search(para):
            out.paywall_teaser = True
            out.note("paywall_teaser"); continue

        if TRAILING_CREDIT.search(para):
            trimmed = TRAILING_CREDIT.sub("", para).strip()
            if trimmed:
                out.paragraphs.append(trimmed)
            out.note("image_credit")
            continue
        if ASSET_ID.match(para) or (ASSET_URL.search(para) and len(para.split()) <= 3):
            out.note("asset_url")
            continue
        if IMAGE_CREDIT.match(para) and len(para.split()) < 25:
            out.cutlines.append(para.strip())
            out.note("image_credit"); continue

        # author biography: both signals, per the spec's warning
        if position_from_end <= 2 and BIO_AFFILIATION.search(para):
            out.note("author_bio"); continue

        if WIRE_CREDIT.match(para):
            agency = AGENCY.search(para)
            if agency:
                out.credit = f"- {agency.group(1)}"
            out.note("wire_credit"); continue

        if PAGE_FURNITURE.match(para.strip()):
            out.note("page_furniture"); continue
        if RELATED.match(para) or _is_link_dense(para):
            out.note("related_links"); continue

        # a bio often carries a handle, so hold it for the second pass rather
        # than letting the social rule take it under the wrong reason
        if BIO_AFFILIATION.search(para) and position_from_end <= 3:
            out.paragraphs.append(para); continue

        if SOCIAL.search(para) and len(para.split()) < 40:
            out.note("social_furniture"); continue

        if NEWSLETTER_CTA.search(para) and len(para.split()) < 40:
            out.note("newsletter_cta"); continue

        if REPUBLISH.search(para) and len(para.split()) < 45:
            agency = AGENCY.search(para)
            if agency and not out.credit:
                out.credit = f"- {agency.group(1)}"
            out.note("republish_notice"); continue

        out.paragraphs.append(para)

    # Second pass: the biography test, now measured against the story that is
    # left. Done here rather than in the loop above because a trailing copyright
    # line or credit would otherwise push a bio out of the "last two paragraphs"
    # window and leave three paragraphs about the writer's book in the copy.
    if len(out.paragraphs) >= 3:
        for _ in range(2):
            if out.paragraphs and BIO_AFFILIATION.search(out.paragraphs[-1]):
                out.paragraphs.pop()
                out.note("author_bio")
            else:
                break

    # a duplicated lead is a real defect in scraped copy
    if len(out.paragraphs) >= 2:
        first, second = out.paragraphs[0], out.paragraphs[1]
        a, b = set(first.lower().split()), set(second.lower().split())
        if a and b and len(a & b) / len(a | b) >= 0.6:
            out.paragraphs.pop(1)
            out.note("duplicated_lead")

    return out
