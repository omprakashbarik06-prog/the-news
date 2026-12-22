"""The cheap pass and the body pass, which is where the 43 minutes went.

Fetching article pages inside the source loop cost 43 of the 87 minutes: a body is one
request per article, and the per-host courtesy delay is two seconds. 1,018 bodies at
2.55 seconds each, one after another.

The bodies stage does the same work twelve at a time across different publishers. The
per-host delay still applies - the same publisher still waits its turn - but different
publishers now overlap, which is the whole point of the courtesy rule: it protects a
host, not the run.

Measured on a local server: --no-body leaves the article `deferred` with no words, and
the bodies stage fills it in.
"""

from __future__ import annotations

import pathlib

import yaml


PIPELINE = pathlib.Path(".github/workflows/ingest.yml")


def _steps() -> list[dict]:
    """The daily pipeline's steps.

    This is not the CI workflow. ci.yml runs lint, tests and packaging on a push;
    ingest.yml runs the newspaper at 06:00. They were once the same file by accident -
    the CI workflow was copied over the pipeline - and the first thing that noticed was
    this test, because nothing else runs on a push to say the paper had stopped.
    """
    data = yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))
    assert "ingest" in (data.get("jobs") or {}), (
        f"{PIPELINE} does not define an ingest job - the daily pipeline has been "
        f"replaced. jobs present: {list((data.get('jobs') or {}))}")
    return data["jobs"]["ingest"]["steps"]


def test_the_pipeline_workflow_is_not_the_ci_workflow():
    """ci.yml and ingest.yml are different jobs and must not become the same file."""
    ci = pathlib.Path(".github/workflows/ci.yml")
    if not ci.exists():
        return
    assert ci.read_text(encoding="utf-8") != PIPELINE.read_text(encoding="utf-8"), (
        "ingest.yml and ci.yml are identical - the pipeline has been overwritten by "
        "the CI workflow and the paper will not be built")


def _run_text(step: dict) -> str:
    return str(step.get("run") or "")


def test_the_ingest_step_is_a_cheap_pass():
    """Fetching bodies inside the source loop is what made the run 87 minutes."""
    ingest = next(s for s in _steps() if (s.get("name") or "").strip() == "Ingest")
    assert "--no-body" in _run_text(ingest), (
        "the ingest step fetches bodies inline again; that is 43 minutes of the run")


def test_a_concurrent_bodies_step_follows_it():
    steps = _steps()
    names = [(s.get("name") or "").strip() for s in steps]
    assert any("article pages" in n.lower() for n in names), \
        "no bodies stage after the cheap pass - the deferred articles never get fetched"
    bodies = next(s for s in steps if "article pages" in (s.get("name") or "").lower())
    assert "paperd bodies" in _run_text(bodies)


def test_the_bodies_step_comes_before_the_paper_is_built():
    names = [(s.get("name") or "").strip().lower() for s in _steps()]
    bodies = next(i for i, n in enumerate(names) if "article pages" in n)
    edition = next(i for i, n in enumerate(names) if "build the edition" in n)
    assert bodies < edition, "bodies must be fetched before the editorial runs"


def test_the_bodies_stage_is_allowed_to_fail():
    """A publisher that will not answer must not stop the paper being built."""
    bodies = next(s for s in _steps() if "article pages" in (s.get("name") or "").lower())
    assert bodies.get("continue-on-error") is True
