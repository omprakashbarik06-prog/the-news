"""Lane A: newsletters read from your own mailbox.

A paid newsletter you subscribe to arrives in full, in your own inbox. Reading
your own mail over IMAP is not circumvention of anything - it is your
subscription, your mailbox, the exact text the publisher sent you - and it is
far more robust than driving a headless browser at a gated web page: no bot
detection, no session expiry, full HTML, images included.

Configured per publication in ``config/newsletters.yaml``::

    - key: the-ken
      kind: imap
      lane: verbatim_newsletter
      rights: personal_only          # personal edition only, never distributed
      options:
        mailbox: INBOX
        sender: the-ken.com          # substring match on the From header
        since_days: 3

Credentials come from the environment, never from config:
``PAPERD_IMAP_HOST``, ``PAPERD_IMAP_PORT``, ``PAPERD_IMAP_USER``,
``PAPERD_IMAP_PASSWORD``.

Idempotency is the Message-ID: the same newsletter ingested twice is one row.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import email
import hashlib
import imaplib
import logging
import re
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

from paperd.ingest.adapters.base import Adapter, AdapterResult
from paperd.contracts import RawItem, SourceSpec
from paperd.ingest.fetch import Fetcher
from paperd.settings import settings

log = logging.getLogger(__name__)

# Tolerant of surrounding markup: newsletters are HTML, so "On ... wrote:" is
# usually wrapped in a <p> and never sits at the start of a line.
QUOTE_MARKERS = re.compile(
    r"(On\s+[^<\n]{0,120}wrote:|\b-{2,}\s*Original Message\s*-{2,}|\b_{6,}\b)",
    re.IGNORECASE,
)
UNSUBSCRIBE = re.compile(
    r"(unsubscribe|manage (your )?preferences|you are receiving this because|view in browser)",
    re.IGNORECASE,
)
FIRST_HTTP_LINK = re.compile(r'href="(https?://[^"]+)"', re.IGNORECASE)


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value))).strip()
    except Exception:  # noqa: BLE001 - malformed headers exist in the wild
        return str(value).strip()


def _html_body(message: email.message.Message) -> str:
    """Prefer text/html, fall back to text/plain wrapped in a paragraph."""
    html_parts: list[str] = []
    text_parts: list[str] = []
    for part in message.walk():
        content_type = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        if content_type not in ("text/html", "text/plain"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if content_type == "text/html":
            html_parts.append(decoded)
        else:
            text_parts.append(decoded)
    if html_parts:
        return max(html_parts, key=len)
    if text_parts:
        paragraphs = [p.strip() for p in text_parts[0].split("\n\n") if p.strip()]
        return "".join(f"<p>{p}</p>" for p in paragraphs)
    return ""


def strip_quoted_reply(html: str) -> str:
    """Cut the quoted thread and the unsubscribe furniture from a newsletter."""
    match = QUOTE_MARKERS.search(html)
    if match and match.start() > len(html) * 0.3:
        html = html[: match.start()]
    return html


def synthetic_url(message_id: str, sender: str) -> str:
    """A stable http URL for an item that has no web address of its own."""
    digest = hashlib.sha256(f"{sender}|{message_id}".encode()).hexdigest()[:16]
    host = re.sub(r"[^a-z0-9.-]", "", sender.lower().split("@")[-1]) or "newsletter.local"
    return f"https://{host}/newsletter/{digest}"


def parse_message(raw: bytes, source: SourceSpec) -> RawItem | None:
    """One RFC 822 message -> one RawItem. Pure function, so it is testable."""
    message = email.message_from_bytes(raw)
    subject = _decode(message.get("Subject"))
    sender = _decode(message.get("From"))
    message_id = (message.get("Message-ID") or "").strip("<> ") or hashlib.sha256(raw).hexdigest()

    if not subject:
        return None

    html = strip_quoted_reply(_html_body(message))
    if not html:
        return None

    published: dt.datetime | None = None
    if message.get("Date"):
        try:
            published = parsedate_to_datetime(message["Date"])
            if published and published.tzinfo is None:
                published = published.replace(tzinfo=dt.timezone.utc)
        except (TypeError, ValueError):
            published = None

    link_match = FIRST_HTTP_LINK.search(html)
    web_url = link_match.group(1) if link_match else synthetic_url(message_id, sender)

    return RawItem(
        source_key=source.key,
        url=web_url,
        title=subject,
        guid=message_id,
        summary=None,
        content_html=html,
        author=None,
        published_at=published,
        language=source.language,
        publisher=source.publisher or source.name,
        url_status="direct",
        extra={
            "lane": "verbatim_newsletter",
            "mail_from": sender,
            "message_id": message_id,
            "imap": True,
        },
    )


def _fetch_raw(source: SourceSpec, since_days: int) -> list[bytes]:
    """Blocking IMAP read - always called through asyncio.to_thread."""
    options = source.options or {}
    host = options.get("host") or settings.imap_host
    port = int(options.get("port") or settings.imap_port)
    user = options.get("user") or settings.imap_user
    password = settings.imap_password
    mailbox = str(options.get("mailbox", "INBOX"))
    sender_filter = str(options.get("sender", "")).lower()

    if not (host and user and password):
        raise RuntimeError(
            "IMAP credentials missing: set PAPERD_IMAP_HOST, PAPERD_IMAP_USER, PAPERD_IMAP_PASSWORD"
        )

    since = (dt.date.today() - dt.timedelta(days=since_days)).strftime("%d-%b-%Y")
    client = imaplib.IMAP4_SSL(host, port) if settings.imap_ssl else imaplib.IMAP4(host, port)
    try:
        client.login(user, password)
        client.select(mailbox, readonly=True)
        typ, data = client.search(None, f'(SINCE {since})')
        if typ != "OK":
            return []
        messages: list[bytes] = []
        for num in (data[0] or b"").split():
            typ, payload = client.fetch(num, "(RFC822)")
            if typ != "OK":
                continue
            for chunk in payload:
                if isinstance(chunk, tuple) and chunk[1]:
                    raw = chunk[1]
                    if sender_filter and sender_filter not in raw[:4000].decode("latin-1").lower():
                        continue
                    messages.append(raw)
        return messages
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
        client.logout()


class ImapNewsletterAdapter(Adapter):
    kind = "imap"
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
        options = source.options or {}
        since_days = int(options.get("since_days", 3))
        try:
            raw_messages = await asyncio.to_thread(_fetch_raw, source, since_days)
        except Exception as exc:  # noqa: BLE001 - a mailbox failure is a source failure
            from paperd.ingest.fetch import FetchError

            raise FetchError(f"imap://{source.key}", f"imap: {exc}", None) from exc

        items: list[RawItem] = []
        for raw in raw_messages:
            item = parse_message(raw, source)
            if item is None:
                continue
            if not self._after_since(item.published_at, since):
                continue
            items.append(item)

        items.sort(key=lambda i: i.published_at or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
                   reverse=True)
        if limit:
            items = items[:limit]
        return AdapterResult(items=items, http_status=None, notes=[f"{source.key}: {len(items)} newsletters"])
