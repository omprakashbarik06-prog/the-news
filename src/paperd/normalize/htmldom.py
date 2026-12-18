"""Backend-neutral HTML access.

The extraction rules live in ``extract.py`` and must not care which parser runs
them. This module is the only place that knows about a parser library, and it
exposes a deliberately tiny surface - remove junk, read meta tags, read text
blocks - instead of handing out node objects.

Two backends:

* ``bs4`` (default) - BeautifulSoup on lxml. Forgiving with the malformed markup
  Indian CMSs emit, which is why it is the safe default.
* ``selectolax`` (optional) - Lexbor, roughly 10x faster on parse + extract in
  published benchmarks. Select it with ``THENEWS_HTML_BACKEND=selectolax`` or
  per call with ``backend="selectolax"``; if the package is missing it logs a
  warning and quietly uses bs4, so a wheel without the extra still works.

selectolax 1.0 dropped the Modest engine and made ``selectolax.parser`` raise on
import, so the Lexbor class is imported from ``selectolax.lexbor`` with the older
path as a fallback.
"""

from __future__ import annotations

import logging
import re
from typing import Sequence

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

#: Paragraph-ish blocks that make up an article body, in document order.
BLOCK_SELECTOR = "p, h2, h3, h4, blockquote, li"

#: Containers that usually hold the article body, most specific first.
CONTAINER_SELECTORS: tuple[str, ...] = (
    "article",
    "[itemprop='articleBody']",
    ".story-content, .article-body, .articleBody, .content",
)

WHITESPACE = re.compile(r"[ \t\u00a0\u200b]+")
# Joining text nodes with a separator puts a space before punctuation
# ("Hello there , & welcome"). A newspaper column never shows that.
SPACE_BEFORE_PUNCTUATION = re.compile(r"\s+([,.;:!?%\]\u2019\u201d])")

try:  # pragma: no cover - import shape depends on the installed version
    from selectolax.lexbor import LexborHTMLParser  # type: ignore[import-not-found]

    SELECTOLAX_AVAILABLE = True
except ImportError:  # pragma: no cover
    try:
        from selectolax.parser import HTMLParser as LexborHTMLParser  # type: ignore[import-not-found]

        SELECTOLAX_AVAILABLE = True
    except Exception:  # noqa: BLE001 - absent, or 1.0's deliberate ImportError
        LexborHTMLParser = None  # type: ignore[assignment]
        SELECTOLAX_AVAILABLE = False


def _squash(text: str) -> str:
    squashed = WHITESPACE.sub(" ", text or "").strip()
    return SPACE_BEFORE_PUNCTUATION.sub(r"\1", squashed)


class Document:
    """The contract every backend implements."""

    backend: str = "abstract"

    def remove(self, selectors: Sequence[str]) -> None:
        raise NotImplementedError

    def meta_map(self) -> dict[str, str]:
        raise NotImplementedError

    def title(self) -> str | None:
        raise NotImplementedError

    def text(self) -> str:
        raise NotImplementedError

    def select_texts(self, selector: str) -> list[str]:
        raise NotImplementedError

    def select_first_text(self, selector: str) -> str | None:
        raise NotImplementedError

    def select_first_attr(self, selector: str, attribute: str) -> str | None:
        raise NotImplementedError

    def blocks(
        self,
        container_selectors: Sequence[str] = (),
        block_selector: str = BLOCK_SELECTOR,
    ) -> list[str]:
        """Text of every block, inside the first matching container if there is one."""
        raise NotImplementedError

    # -- shared helpers ---------------------------------------------------

    @staticmethod
    def _first_container(selectors: Sequence[str], lookup) -> object | None:
        for selector in selectors:
            found = lookup(selector)
            if found is not None:
                return found
        return None


class Bs4Document(Document):
    """BeautifulSoup + lxml. The default: forgiving on broken markup."""

    backend = "bs4"

    def __init__(self, html: str) -> None:
        try:
            self.soup = BeautifulSoup(html, "lxml")
        except Exception:  # pragma: no cover - lxml always present in CI
            self.soup = BeautifulSoup(html, "html.parser")

    def remove(self, selectors: Sequence[str]) -> None:
        for selector in selectors:
            try:
                for node in self.soup.select(selector):
                    node.decompose()
            except Exception as exc:  # noqa: BLE001 - one bad selector must not stop cleaning
                log.debug("bs4 selector %r failed: %s", selector, exc)

    def meta_map(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for tag in self.soup.find_all("meta"):
            content = tag.get("content")
            if not content:
                continue
            for key in ("property", "name", "itemprop"):
                name = tag.get(key)
                if name:
                    found.setdefault(str(name).strip().lower(), _squash(str(content)))
        return found

    def title(self) -> str | None:
        tag = self.soup.find("title")
        return _squash(tag.get_text(" ", strip=True)) if tag else None

    def text(self) -> str:
        return _squash(self.soup.get_text(" ", strip=True))

    def select_texts(self, selector: str) -> list[str]:
        try:
            nodes = self.soup.select(selector)
        except Exception:  # noqa: BLE001
            return []
        return [t for t in (_squash(n.get_text(" ", strip=True)) for n in nodes) if t]

    def select_first_text(self, selector: str) -> str | None:
        try:
            node = self.soup.select_one(selector)
        except Exception:  # noqa: BLE001
            return None
        if node is None:
            return None
        return _squash(node.get_text(" ", strip=True)) or None

    def select_first_attr(self, selector: str, attribute: str) -> str | None:
        try:
            node = self.soup.select_one(selector)
        except Exception:  # noqa: BLE001
            return None
        if node is None:
            return None
        value = node.get(attribute)
        return _squash(str(value)) if value else None

    def blocks(
        self,
        container_selectors: Sequence[str] = (),
        block_selector: str = BLOCK_SELECTOR,
    ) -> list[str]:
        scope = self.soup
        container = self._first_container(container_selectors, lambda s: self._select_one(s))
        if container is not None:
            scope = container
        try:
            nodes = scope.select(block_selector)
        except Exception:  # noqa: BLE001
            nodes = []
        return [t for t in (_squash(n.get_text(" ", strip=True)) for n in nodes) if t]

    def _select_one(self, selector: str):
        try:
            return self.soup.select_one(selector)
        except Exception:  # noqa: BLE001
            return None


class LexborDocument(Document):
    """selectolax (Lexbor). Same contract, ~10x faster parse+extract."""

    backend = "selectolax"

    def __init__(self, html: str) -> None:
        if LexborHTMLParser is None:  # pragma: no cover - guarded by resolve_backend
            raise RuntimeError("selectolax is not installed")
        self.tree = LexborHTMLParser(html)

    def remove(self, selectors: Sequence[str]) -> None:
        for selector in selectors:
            try:
                for node in self.tree.css(selector):
                    node.decompose()
            except Exception as exc:  # noqa: BLE001 - Lexbor raises on odd selectors
                log.debug("selectolax selector %r failed: %s", selector, exc)

    def meta_map(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for node in self.tree.css("meta"):
            attributes = node.attributes or {}
            content = attributes.get("content")
            if not content:
                continue
            for key in ("property", "name", "itemprop"):
                name = attributes.get(key)
                if name:
                    found.setdefault(str(name).strip().lower(), _squash(str(content)))
        return found

    def title(self) -> str | None:
        node = self.tree.css_first("title")
        if node is None:
            return None
        return _squash(node.text(separator=" ", strip=True)) or None

    def text(self) -> str:
        return _squash(self.tree.text(separator=" ", strip=True))

    def select_texts(self, selector: str) -> list[str]:
        try:
            nodes = self.tree.css(selector)
        except Exception:  # noqa: BLE001
            return []
        return [t for t in (_squash(n.text(separator=" ", strip=True)) for n in nodes) if t]

    def select_first_text(self, selector: str) -> str | None:
        try:
            node = self.tree.css_first(selector)
        except Exception:  # noqa: BLE001
            return None
        if node is None:
            return None
        return _squash(node.text(separator=" ", strip=True)) or None

    def select_first_attr(self, selector: str, attribute: str) -> str | None:
        try:
            node = self.tree.css_first(selector)
        except Exception:  # noqa: BLE001
            return None
        if node is None:
            return None
        value = (node.attributes or {}).get(attribute)
        return _squash(str(value)) if value else None

    def blocks(
        self,
        container_selectors: Sequence[str] = (),
        block_selector: str = BLOCK_SELECTOR,
    ) -> list[str]:
        scope = self.tree
        container = self._first_container(container_selectors, lambda s: self._select_one(s))
        if container is not None:
            scope = container
        try:
            nodes = scope.css(block_selector)
        except Exception:  # noqa: BLE001
            nodes = []
        return [t for t in (_squash(n.text(separator=" ", strip=True)) for n in nodes) if t]

    def _select_one(self, selector: str):
        try:
            return self.tree.css_first(selector)
        except Exception:  # noqa: BLE001
            return None


BACKENDS: dict[str, type[Document]] = {"bs4": Bs4Document}
if SELECTOLAX_AVAILABLE:  # pragma: no cover - depends on the environment
    BACKENDS["selectolax"] = LexborDocument


def available_backends() -> list[str]:
    return sorted(BACKENDS)


def resolve_backend(backend: str | None = None) -> str:
    """Map a requested backend onto one that is actually usable."""
    requested = (backend or "bs4").strip().lower()
    if requested in ("", "bs4", "beautifulsoup", "beautifulsoup4"):
        return "bs4"
    if requested in ("selectolax", "lexbor"):
        if SELECTOLAX_AVAILABLE:
            return "selectolax"
        log.warning("THENEWS_HTML_BACKEND=selectolax but selectolax is not installed; using bs4")
        return "bs4"
    if requested == "auto":
        return "selectolax" if SELECTOLAX_AVAILABLE else "bs4"
    log.warning("unknown HTML backend %r; using bs4 (available: %s)", requested, available_backends())
    return "bs4"


def parse_html(html: str, backend: str | None = None) -> Document:
    """Parse ``html`` with the requested backend (env default when omitted)."""
    from paperd.settings import settings

    name = resolve_backend(backend if backend is not None else settings.html_backend)
    return BACKENDS[name](html)
