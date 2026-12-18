"""Diagnosis: turn "42 sources failed" into "42 hosts are unreachable from this
machine, 0 are our bug".

The distinction that matters when a run reports failures:

* **unreachable** - we never got a connection: DNS, a firewall, or an egress
  allowlist. Nothing to fix in the code; the source works on a host with open
  outbound HTTPS.
* **blocked** - the host answered and told us not to come in (robots.txt).
* **http** - the host answered with an error status: a moved feed, a rate limit,
  a login wall.
* **config** - we never tried, because something is missing (no URL, no IMAP
  credentials, no cookie).
* **timeout** - the host answered too slowly, repeatedly.

Keeping this separate from the fetch layer means `paperd doctor` and
`paperd sources verify` agree, and neither needs a database.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from paperd.ingest.fetch import FetchError

CAUSE_HINTS: dict[str, str] = {
    "ok": "answering normally",
    "unreachable": (
        "no connection: DNS, firewall or an egress allowlist. The source works on a "
        "machine with open outbound HTTPS; nothing to fix in the code."
    ),
    "blocked": "robots.txt disallows this path - obeyed, not worked around",
    "http_403": "the host refused the request: moved feed, bot wall or login required",
    "http_404": "the feed URL has moved - update config/sources.yaml",
    "http_429": "rate limited: lower PAPERD_CONCURRENCY or raise PAPERD_PER_HOST_DELAY",
    "http_5xx": "the publisher's server is failing - retry later",
    "http_other": "the host answered with an error status",
    "timeout": "the host answers too slowly; raise PAPERD_REQUEST_TIMEOUT",
    "covered": "no feed of its own: its content arrives through another source",
    "deferred": "parked by the operator: no feed URL yet, deliberately not a gap",
    "config": "not attempted: missing configuration",
    "error": "our bug: an unexpected exception",
}

ORDER = ("ok", "unreachable", "blocked", "http_403", "http_404", "http_429", "http_5xx",
         "http_other", "timeout", "covered", "deferred", "config", "error")


@dataclass(slots=True)
class Diagnosis:
    key: str
    host: str
    cause: str
    detail: str = ""
    items: int = 0

    @property
    def hint(self) -> str:
        return CAUSE_HINTS.get(self.cause, "")


def classify(exc: BaseException) -> tuple[str, str]:
    """Map an exception onto a cause code and a detail string."""
    if isinstance(exc, FetchError):
        kind = getattr(exc, "kind", "http")
        if kind == "connect":
            return "unreachable", "connect failed"
        if kind == "robots":
            return "blocked", "disallowed by robots.txt"
        if kind == "timeout":
            return "timeout", "timed out"
        status = exc.status
        if status == 403:
            return "http_403", str(exc)[:120]
        if status == 404:
            return "http_404", str(exc)[:120]
        if status == 429:
            return "http_429", str(exc)[:120]
        if status and 500 <= status < 600:
            return "http_5xx", str(exc)[:120]
        return "http_other", str(exc)[:120]
    return "error", f"{type(exc).__name__}: {exc}"[:160]


def summarise(diagnoses: list[Diagnosis]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in diagnoses:
        counts[item.cause] = counts.get(item.cause, 0) + 1
    return {cause: counts[cause] for cause in ORDER if cause in counts}


@dataclass(slots=True)
class DoctorReport:
    diagnoses: list[Diagnosis] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        return summarise(self.diagnoses)

    def by_cause(self, cause: str) -> list[Diagnosis]:
        return [d for d in self.diagnoses if d.cause == cause]

    @property
    def healthy(self) -> bool:
        """True when nothing failed for a reason we could fix in the code."""
        bad = {"http_403", "http_404", "http_429", "http_5xx", "http_other", "error", "config"}
        # "covered" is not a defect: the content arrives through another source.
        return not any(d.cause in bad for d in self.diagnoses)


@dataclass(slots=True)
class Coverage:
    """How much of the source list actually has a working path to content."""

    total: int = 0
    direct_ok: int = 0
    unreachable: int = 0
    covered_by_fallback: int = 0
    uncovered: list[str] = field(default_factory=list)
    broken: list[str] = field(default_factory=list)

    @property
    def has_path(self) -> int:
        return self.direct_ok + self.covered_by_fallback

    @property
    def percent(self) -> float:
        return round(100.0 * self.has_path / self.total, 1) if self.total else 0.0

    @property
    def complete(self) -> bool:
        return not self.uncovered and not self.broken


def coverage(report: DoctorReport, fallbacks: dict[str, str]) -> Coverage:
    """Count sources with a working path: directly, or through a fallback.

    A fallback only counts if the source it points at actually answered in this
    run - otherwise it is an unverified assumption, which is worse than a known
    gap.
    """
    result = Coverage(total=len(report.diagnoses))
    ok_keys = {d.key for d in report.diagnoses if d.cause == "ok"}
    for item in report.diagnoses:
        if item.cause == "ok":
            result.direct_ok += 1
        elif item.cause in ("covered", "deferred"):
            # covered: content arrives through another source.
            # deferred: parked by the operator on purpose. Neither is a defect.
            result.covered_by_fallback += 1 if item.cause == "covered" else 0
        elif item.cause == "unreachable":
            result.unreachable += 1
            fallback = fallbacks.get(item.key)
            if fallback and fallback in ok_keys:
                result.covered_by_fallback += 1
            else:
                result.uncovered.append(item.key)
        else:
            result.broken.append(item.key)
    return result
