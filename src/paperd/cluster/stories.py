"""Stage 3: group articles into stories.

Spec 6.3 asks for single-linkage clustering over a 36-hour window, joined when two
articles share at least two entities or reach cosine 0.82, capped at 40 members per
cluster, with the representative chosen by authority, then longest, then earliest.

What is built here follows that shape with two documented substitutions:

* **Similarity.** Cosine needs an embedding model. The substitute is token Jaccard
  over title plus lead (threshold 0.55) OR two shared entities. Entity overlap is
  what actually joins a wire story running under six different headlines.
  SimHash is deliberately *not* used here: it is the stage 2 near-duplicate test,
  and measured on real headlines it returned distances of 29 to 32 for every pair,
  related or not, so as a clustering signal it was noise that occasionally fired
  on identical boilerplate bodies.
* **Entities.** Regex, not NER - see cluster/entities.py for why.

Why clustering is not deduplication: deduplication answers "is this the same
article twice". Clustering answers "how many outlets reported this event", which
is the prominence signal the front page needs, and the pool the copy desk draws on
to fill a short slot. Twelve copies of one wire story are one story that twelve
newsrooms judged important.

Determinism: articles are processed in a fixed order (published_at, then id), the
union-find is order-independent, and the representative breaks ties by
(authority desc, word count desc, published_at asc, id asc). The same input
produces the same clusters.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from paperd.cluster.entities import extract_entities, overlap
from paperd.cluster.simhash import simhash64
from paperd.normalize.canonical import normalize_text

#: Two articles in the same story if they share this many entities ...
MIN_SHARED_ENTITIES = 2
#: ... and their entity sets overlap by at least this much. Without the second
#: test, single linkage chains: two unrelated Kerala court stories share
#: {"keralam", "court"}, that pair links a third, and measured on a real day the
#: chain swallowed 40 unrelated Hindu stories into one cluster. Requiring the
#: entity sets to be substantially the same keeps wire copies (near-identical
#: sets) and drops incidental co-mentions.
MIN_ENTITY_JACCARD = 0.30
#: Stand-in for cosine 0.82: Jaccard over title+lead token sets.
MIN_JACCARD = 0.55
#: At least one shared entity must be *rare* in the window, or the pair is only
#: co-mentioning something common. Measured: "china" and "us" appear in dozens of
#: a day's articles, and sharing them bridged a car-tariff story to a box-office
#: story. A share of 2 percent of the window is the cut-off.
MAX_ENTITY_SHARE = 0.02
#: ... and never demand rarity below this absolute count, or a quiet day with 40
#: articles would call everything rare.
MIN_RARE_COUNT = 3

#: Spec 6.3: a cluster never grows beyond this.
MAX_CLUSTER_MEMBERS = 40
#: Spec 6.3: the rolling window a story can span.
WINDOW = dt.timedelta(hours=36)


@dataclass(slots=True)
class ArticleView:
    """The slice of an article clustering needs."""

    id: int
    title: str
    summary: str = ""
    body: str = ""
    published_at: dt.datetime | None = None
    authority: float = 0.75
    word_count: int = 0
    publisher: str = ""
    entities: set[str] = field(default_factory=set)
    simhash: int = 0
    tokens: frozenset[str] = frozenset()

    def prepare(self) -> "ArticleView":
        """Derive entities, tokens and fingerprint once, up front."""
        lead = " ".join(x for x in (self.title, self.summary, self.body[:600]) if x)
        self.entities = extract_entities(lead)
        self.tokens = frozenset(t for t in normalize_text(f"{self.title} {self.summary}").split()
                                if len(t) > 2)
        self.simhash = simhash64(f"{self.title} {self.body[:1200]}")
        return self


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def same_story(a: ArticleView, b: ArticleView,
               df: dict[str, int] | None = None,
               total: int = 0) -> tuple[bool, str]:
    """Do these two articles describe one event, and which test decided it.

    ``df`` is entity document frequency across the window. When supplied, a pair
    must share at least one entity that is rare in that window - the guard that
    stops a chain forming through "china" or "court".
    """
    shared = a.entities & b.entities
    if len(shared) >= MIN_SHARED_ENTITIES:
        if jaccard(frozenset(a.entities), frozenset(b.entities)) >= MIN_ENTITY_JACCARD:
            if df is None or total <= 0 or _has_a_rare_shared(shared, df, total):
                return True, "entities"
    if jaccard(a.tokens, b.tokens) >= MIN_JACCARD:
        return True, "jaccard"
    return False, ""


def _has_a_rare_shared(shared: set[str], df: dict[str, int], total: int) -> bool:
    cutoff = max(MIN_RARE_COUNT, int(total * MAX_ENTITY_SHARE))
    return any(df.get(entity, 0) <= cutoff for entity in shared)


def entity_frequencies(views: list[ArticleView]) -> dict[str, int]:
    """How many articles in the window mention each entity."""
    df: dict[str, int] = {}
    for view in views:
        for entity in view.entities:
            df[entity] = df.get(entity, 0) + 1
    return df


def _within_window(a: ArticleView, b: ArticleView) -> bool:
    if a.published_at is None or b.published_at is None:
        return True  # undated articles are not excluded, they are just unmatched
    return abs(a.published_at - b.published_at) <= WINDOW


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, i: int, j: int) -> None:
        ri, rj = self.find(i), self.find(j)
        if ri != rj:
            # the smaller index wins, so the root is stable regardless of link order
            if ri < rj:
                self.parent[rj] = ri
            else:
                self.parent[ri] = rj


def _representative(members: list[ArticleView]) -> ArticleView:
    """Spec 6.3: authority, then longest, then earliest, then id for stability."""
    return sorted(
        members,
        key=lambda a: (
            -a.authority,
            -(a.word_count or 0),
            a.published_at or dt.datetime.max.replace(tzinfo=dt.timezone.utc),
            a.id,
        ),
    )[0]


#: Two members whose fingerprints are this close carry the same text, whoever printed
#: it. Three newspapers running one Reuters wire are one account of the event.
SYNDICATION_HAMMING = 3
#: The token overlap that means the same thing when there is no fingerprint.
SYNDICATION_JACCARD = 0.80


def _same_text(a: ArticleView, b: ArticleView) -> bool:
    if a.simhash and b.simhash:
        return bin(a.simhash ^ b.simhash).count("1") <= SYNDICATION_HAMMING
    if a.tokens and b.tokens:
        union = len(a.tokens | b.tokens)
        return bool(union) and len(a.tokens & b.tokens) / union >= SYNDICATION_JACCARD
    return False


def independent_origins(members: list[ArticleView]) -> int:
    """How many independently gathered accounts this story rests on.

    Not the same as how many mastheads printed it. A wire story republished by five
    newspapers is ONE report - counting five would tell the paper an event is better
    verified than it is. Members are grouped by their text, strongest first, so the
    count is the number of distinct accounts rather than the number of outlets.
    """
    # One account per newsroom: two pieces from the same publisher are the same
    # newsroom talking twice, not two independent confirmations. Taking each
    # publisher's strongest piece keeps this count at or below the outlet count.
    if not members:
        return 0
    by_publisher: dict[str, ArticleView] = {}
    for member in members:
        if not member.publisher:
            continue
        best = by_publisher.get(member.publisher)
        if best is None or (member.authority, member.word_count) > (best.authority,
                                                                    best.word_count):
            by_publisher[member.publisher] = member
    if not by_publisher:
        return 1
    origins: list[ArticleView] = []
    for member in sorted(by_publisher.values(),
                         key=lambda a: (-a.authority, -(a.word_count or 0))):
        if not any(_same_text(member, seen) for seen in origins):
            origins.append(member)
    return max(1, len(origins))


@dataclass(slots=True)
class Story:
    members: list[ArticleView]
    representative: ArticleView
    #: how many distinct publishers reported it - the prominence signal
    corroboration: int
    #: how many independently gathered accounts it rests on - the confidence signal.
    #: Lower than corroboration when outlets are republishing one wire.
    independent: int = 0
    #: which similarity test joined it, for the audit trail
    joined_by: str = ""

    @property
    def headline(self) -> str:
        return self.representative.title


def build_clusters(articles: list[ArticleView],
                   max_members: int = MAX_CLUSTER_MEMBERS) -> list[Story]:
    """Single-linkage clustering over the given articles. Order-independent."""
    views = [a.prepare() for a in articles]
    views.sort(key=lambda a: (a.published_at or dt.datetime.max.replace(tzinfo=dt.timezone.utc), a.id))

    uf = _UnionFind(len(views))
    reasons: dict[tuple[int, int], str] = {}
    df = entity_frequencies(views)

    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            if not _within_window(views[i], views[j]):
                continue
            linked, why = same_story(views[i], views[j], df=df, total=len(views))
            if linked:
                uf.union(i, j)
                reasons[(i, j)] = why

    groups: dict[int, list[int]] = {}
    for idx in range(len(views)):
        groups.setdefault(uf.find(idx), []).append(idx)

    stories: list[Story] = []
    for _root, indexes in sorted(groups.items()):
        members = [views[i] for i in indexes]

        # cap: keep the strongest 40, the rest become singletons of their own
        if len(members) > max_members:
            members.sort(key=lambda a: (-a.authority, -(a.word_count or 0), a.id))
            overflow, members = members[max_members:], members[:max_members]
            stories.append(_make_story(members, reasons))
            for extra in overflow:
                stories.append(_make_story([extra], reasons))
        else:
            stories.append(_make_story(members, reasons))

    stories.sort(key=lambda s: (-s.corroboration, s.representative.published_at
                                or dt.datetime.max.replace(tzinfo=dt.timezone.utc),
                                s.representative.id))
    return stories


def _make_story(members: list[ArticleView], reasons: dict[tuple[int, int], str]) -> Story:
    representative = _representative(members)
    publishers = {m.publisher for m in members if m.publisher}
    joined = ""
    if len(members) > 1:
        counts: dict[str, int] = {}
        for why in reasons.values():
            counts[why] = counts.get(why, 0) + 1
        joined = max(counts, key=lambda k: counts[k]) if counts else ""
    return Story(members=members, representative=representative,
                 corroboration=len(publishers) or 1,
                 independent=independent_origins(members) or 1,
                 joined_by=joined)
