"""Resolve link shorteners, so the canonical URL is the publisher's own.

Spec 6.1 asks for shorteners to be resolved before identity is computed. A
``bit.ly`` link that reaches us from a newsletter and the same story arriving from
the publisher's feed must collapse to one article, and they only do if the
shortener is followed first.

Resolution is a plain HEAD/GET with redirects off, reading the Location header -
no HTML parsing, no JS. Only hosts on the list are touched, so we never make an
extra request for an ordinary article URL.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from paperd.ingest.fetch import Fetcher

#: Known link shorteners and redirectors seen in Indian newsletters and social feeds.
SHORTENER_HOSTS = {
    "bit.ly", "bitly.com", "buff.ly", "dlvr.it", "ift.tt", "t.co", "trib.al",
    "lnkd.in", "tinyurl.com", "ow.ly", "rb.gy", "rebrand.ly", "shorturl.at",
    "cutt.ly", "is.gd", "v.gd", "s.id", "shorte.st", "adf.ly", "wp.me",
    "fb.me", "t.me", "wa.me", "zurl.co", "linktr.ee", "msha.ke",
}

#: Shorteners that need a GET rather than a HEAD to answer with a redirect.
_GET_ONLY = {"t.co", "fb.me", "wa.me", "t.me"}


def is_shortener(url: str | None) -> bool:
    if not url:
        return False
    host = (urlsplit(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host in SHORTENER_HOSTS


async def resolve(url: str, fetcher: Fetcher, max_hops: int = 3) -> str:
    """Follow a shortener to its target. Returns the input unchanged on failure."""
    current = url
    for _ in range(max_hops):
        if not is_shortener(current):
            return current
        # removeprefix, not lstrip: lstrip strips a SET of characters, so "wa.me"
        # became "a.me" and "wp.me" became "p.me", and the _GET_ONLY check below never
        # matched the host it was written for.
        host = (urlsplit(current).netloc or "").lower().removeprefix("www.")
        method = "GET" if host in _GET_ONLY else "HEAD"
        try:
            target = await fetcher.redirect_target(current, method=method)
        except Exception:      # FetchError is an Exception; the tuple was redundant
            return current
        if not target or target == current:
            return current
        current = target
    return current
