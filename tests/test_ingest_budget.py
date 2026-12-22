"""The fetch phase has a wall-clock budget.

194 sources at a median of 2.4 seconds each came to 87 minutes. The job timeout was 90,
so the run was cancelled at 1h30 with no edition built - a whole day's paper lost to
arithmetic, and the failure looked like a cancel rather than a bug.

Concurrency across sources was tried and does not work here: the session is a SQLAlchemy
Session on SQLite and one session cannot serve six tasks - the run died with "Can't
operate on closed transaction inside context manager". So the sources stay sequential
and the budget is the guard: a run that stops fetching still prints.
"""

from __future__ import annotations

import asyncio

import pytest

from paperd.contracts import RunReport, SourceResult


def test_the_report_names_a_budget_cut():
    report = RunReport(sources_total=194, articles_new=300, sources_skipped=12)
    assert "budget-skipped=12" in report.summary()


def test_a_run_that_reached_every_source_says_nothing_extra():
    report = RunReport(sources_total=194, articles_new=300)
    assert "budget-skipped" not in report.summary()


def test_the_budget_sits_inside_the_job_timeout():
    """180-minute job, 150-minute budget: the remaining stages always have room."""
    from paperd.settings import Settings

    s = Settings()
    assert s.ingest_budget_s > 0, "a run must stop before the job is killed"
    assert s.ingest_budget_s < 180 * 60, "the budget must sit inside the job timeout"
    assert s.source_concurrency == 1, "the session cannot serve concurrent sources"


def _pipe(budget: int):
    from paperd.ingest.pipeline import IngestPipeline
    from paperd.settings import Settings

    return IngestPipeline(session=None, settings=Settings(ingest_budget_s=budget))


def test_the_budget_stops_before_the_job_is_killed(monkeypatch):
    from paperd.ingest import pipeline as pipeline_mod

    pipe = _pipe(60)

    async def never(spec, *, since=None, limit=None):
        return SourceResult(source_key="x", status="ok")

    monkeypatch.setattr(pipe, "_ingest_source", never)

    calls = {"n": 0}

    def clock():
        # Each call is 1,000 s later than the last, so whatever call sets the deadline
        # the next one is past it - however often asyncio asks for the time.
        calls["n"] += 1
        return calls["n"] * 1000.0

    monkeypatch.setattr(pipeline_mod.time, "monotonic", clock)

    class Spec:
        def __init__(self, key): self.key = key

    results = asyncio.run(pipe._ingest_sources([Spec("a"), Spec("b")]))
    assert results == []
    assert pipe.budget_skipped == ["a", "b"]


def test_a_zero_budget_disables_the_guard(monkeypatch):
    """0 means no budget, the same way a 0 timeout means no timeout."""
    pipe = _pipe(0)

    async def never(spec, *, since=None, limit=None):
        return SourceResult(source_key="x", status="ok")

    monkeypatch.setattr(pipe, "_ingest_source", never)

    class Spec:
        def __init__(self, key): self.key = key

    assert len(asyncio.run(pipe._ingest_sources([Spec("a")]))) == 1


def test_sources_are_processed_in_order(monkeypatch):
    """Sequential is a decision, not an oversight - the session requires it."""
    pipe = _pipe(0)
    seen = []

    async def record(spec, *, since=None, limit=None):
        seen.append(spec.key)
        return SourceResult(source_key=spec.key, status="ok")

    monkeypatch.setattr(pipe, "_ingest_source", record)

    class Spec:
        def __init__(self, key): self.key = key

    asyncio.run(pipe._ingest_sources([Spec("a"), Spec("b"), Spec("c")]))
    assert seen == ["a", "b", "c"]
