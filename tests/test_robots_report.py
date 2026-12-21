"""A refusal that nobody counts is a refusal nobody can act on.

The fetcher has incremented `blocked_by_robots` since it was written, and no stage ever
read the number. A run could lose every picture from a host - or a whole source - and the
only way to find out was to grep the log by hand for "robots.txt disallows".
"""

from __future__ import annotations

from paperd.contracts import RunReport


def test_a_run_with_no_refusals_says_nothing_extra():
    report = RunReport(sources_total=133, articles_new=233)
    assert "robots" not in report.summary()


def test_a_run_that_was_refused_says_how_often():
    report = RunReport(sources_total=133, articles_new=233, blocked_by_robots=2)
    assert "robots-blocked=2" in report.summary()


def test_the_count_is_a_run_total_not_a_source_total():
    report = RunReport()
    report.blocked_by_robots = 5
    assert "robots-blocked=5" in report.summary()
