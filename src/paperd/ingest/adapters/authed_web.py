"""Lane A fallback: fetch a gated page with *your own* session cookie.

For a publication you already pay for, where you would rather read the web
version than the email. This is not a paywall bypass: no credential stuffing, no
login automation, no archive tricks, no bot-detection evasion. You paste a cookie
you already hold, and the adapter reads the page you are entitled to see.

Two hard gates, because the output of this adapter must never reach a distributed
edition:

1. the source must declare ``rights: personal_only``;
2. the source must declare ``options.personal_use: true``.

Either one missing is a configuration error that fails the source, loudly, rather
than quietly producing text you may not use.

Cookie sources, in order of preference:

* ``options.cookie_env: PAPERD_COOKIE_THEKEN`` - name of an env var holding the
  raw ``Cookie:`` header value. Nothing secret ever lands in the repo.
* ``options.cookie_file: ~/.config/paperd/theken.cookies`` - a file containing
  that header. Keep it out of version control.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
from pathlib import Path

from paperd.contracts import ExtractedBody, RawItem, SourceSpec
from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.ingest.fetch import FetchError, Fetcher
from paperd.normalize.extract import extract_from_page

log = logging.getLogger(__name__)

PERSONAL_RIGHTS = "personal_only"


def resolve_cookie(source: SourceSpec) -> str | None:
    """Read the Cookie header for this source from env or a file."""
    options = source.options or {}
    env_name = options.get("cookie_env")
    if env_name:
        value = os.environ.get(str(env_name), "").strip()
        if value:
            return value
    path_value = options.get("cookie_file")
    if path_value:
        path = Path(str(path_value)).expanduser()
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
    return None


def assert_personal(source: SourceSpec) -> None:
    """Refuse to run unless this source is explicitly personal-use only."""
    if source.rights != PERSONAL_RIGHTS:
        raise ValueError(
            f"{source.key}: authed_web requires rights: {PERSONAL_RIGHTS} "
            f"(got rights: {source.rights})"
        )
    if not (source.options or {}).get("personal_use"):
        raise ValueError(f"{source.key}: authed_web requires options.personal_use: true")


class AuthedWebAdapter(Adapter):
    kind = "authed_web"
    can_carry_body = True

    async def items(
        self,
        source: SourceSpec,
        fetcher: Fetcher,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        since: dt.datetime | None = None,
        limit: int | None = None,
    ) -> AdapterResult:
        assert_personal(source)
        if not source.url:
            return AdapterResult(notes=[f"{source.key}: no url configured"])

        cookie = resolve_cookie(source)
        if not cookie:
            raise FetchError(
                source.url,
                f"no cookie for {source.key}: set {source.options.get('cookie_env') or 'options.cookie_file'}",
                None,
            )

        response = await fetcher.get(
            source.url,
            headers={"Cookie": cookie},
            etag=etag,
            last_modified=last_modified,
        )
        if response.not_modified:
            return AdapterResult(http_status=304, not_modified=True, etag=etag,
                                 last_modified=last_modified)

        body: ExtractedBody = extract_from_page(response.text, source.url)
        if not body.text:
            return AdapterResult(
                http_status=response.status,
                notes=[f"{source.key}: page returned no article text (login expired?)"],
            )

        item = RawItem(
            source_key=source.key,
            url=source.url,
            title=body.title or source.name,
            guid=None,
            summary=None,
            content_html=None,
            author=body.author,
            published_at=body.published_at,
            image_url=body.image_url,
            language=source.language,
            publisher=source.publisher or source.name,
            url_status="direct",
            extra={
                "lane": "verbatim_newsletter",
                "authed": True,
                "body_text": body.text,
                "body_words": body.word_count,
                "extraction": body.method,
                "image_credit": body.image_credit,
                "image_caption": body.image_caption,
                "image_width": body.image_width,
                "image_height": body.image_height,
            },
        )
        return AdapterResult(
            items=[item],
            http_status=response.status,
            etag=response.etag,
            last_modified=response.last_modified,
            notes=[f"{source.key}: {body.word_count} words via {body.method}"],
        )
