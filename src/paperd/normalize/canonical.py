"""Canonical identity (stage 2).

One URL, one row. ``canonicalize_url`` collapses the same story arriving from
Google News, an AMP host, a ``?utm_source=`` share and the publisher's own page
into a single key, and ``content_hash`` gives exact-text identity for
syndicated copy. Near-duplicate detection lives in ``cluster/simhash.py``.


Three layers, cheapest first:

1. ``canonicalize_url`` - same story linked from Google News, an AMP host, a
   ``?utm_source=`` share and the publisher's own page must collapse to one key.
   This is the UNIQUE index on ``articles.canonical_url``.
2. ``content_hash`` - exact-text identity, catches re-published wire copy.
3. ``simhash64`` + ``hamming`` - near-duplicate detection (one PTI story edited
   into six headlines). 64-bit SimHash over word trigrams; distance <= 3 on this
   scale means "same story, different deck".
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

#: Parameters that only ever identify a campaign or a click, never a story.
#:
#: The rule for this list is narrow on purpose: a name goes in only if it cannot be a
#: content id. Generic names were in here - ``cid``, ``source``, ``src``, ``ref``,
#: ``share``, ``output``, ``cmpid``, ``campaign``, ``partner`` - and stripping them
#: merged distinct articles into one key. A publisher using ``?cid=`` as its article id
#: lost every article but the first as ``duplicate_url``, silently, with nothing in the
#: run report to show it. Losing a story is worse than storing a duplicate: the
#: duplicate is visible and the loss is not.
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "utm_name", "utm_reader", "utm_brand", "utm_social", "utm_social-type",
    "fbclid", "gclid", "gclsrc", "dclid", "msclkid", "igshid", "mc_cid", "mc_eid",
    "yclid", "_hsenc", "_hsmi", "vero_id", "wickedid", "s_kwcid", "twclid",
    "at_medium", "at_campaign", "at_custom1", "at_custom2", "at_custom3", "at_custom4",
    "ocid", "xtor", "yptr", "soc_src", "soc_trk", "ved", "ei", "usg", "spm",
    "ncid", "sr_share", "ito", "ref_src", "ref_url",
}

#: Path suffixes that mean "the same story, laid out for a phone or a printer".
#: ``?output=1`` used to sit in this tuple and could never match: it is a query string
#: and this is tested against the path.
AMP_SUFFIXES = ("/amp", "/amp/", "/amp.html", ".amp.html", "/print", "/print/")

WORD_RE = re.compile(r"[a-z0-9\u0900-\u097f]+")


def canonicalize_url(url: str) -> str:
    """Lower-case host, drop tracking params, drop AMP/print variants and fragments."""
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    parts = urlsplit(url)

    # http and https are the same article. Keeping the scheme meant
    # http://site/a and https://site/a produced different keys - and the key is the
    # unique index, so one story could be stored twice.
    scheme = "https"
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(":443"):
        host = host[:-4]
    if host.endswith(":80"):
        host = host[:-3]

    path = parts.path or "/"
    lowered = path.lower()
    for suffix in AMP_SUFFIXES:
        if lowered.endswith(suffix):
            path = path[: -len(suffix)] or "/"
            break
    if path != "/":
        path = path.rstrip("/")
    path = re.sub(r"/{2,}", "/", path)

    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    query = urlencode(sorted(query_pairs))

    return urlunsplit((scheme, host, path, query, ""))


def normalize_text(text: str) -> str:
    """Lower-case, strip punctuation and collapse whitespace - the dedupe alphabet."""
    if not text:
        return ""
    text = text.lower()
    text = re.sub(r"[\u2018\u2019\u201c\u201d]", "'", text)
    tokens = WORD_RE.findall(text)
    return " ".join(tokens)


def content_hash(*parts: str) -> str:
    """SHA-256 over normalised text, so whitespace and entity differences vanish."""
    joined = "\x1f".join(normalize_text(p) for p in parts if p)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
