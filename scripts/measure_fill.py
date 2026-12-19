#!/usr/bin/env python3
"""Thin wrapper: the measurement lives in paperd.qa.fill, this keeps CI callable.

Kept as a script because the workflow calls it directly, but the logic, the target band
and the database record all live in the package where they can be tested.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?", default="data/edition.pdf")
    ap.add_argument("--min", type=float, default=None)
    ap.add_argument("--max", type=float, default=None)
    ap.add_argument("--page-min", type=float, default=None)
    ap.add_argument("--edition-date", default=None)
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    sys.argv = ["paperd", "fill", "--pdf", str(Path(args.pdf))]
    for flag, value in (("--min", args.min), ("--max", args.max),
                        ("--page-min", args.page_min), ("--edition-date", args.edition_date)):
        if value is not None:
            sys.argv += [flag, str(value)]
    if args.no_record:
        sys.argv.append("--no-record")
    if args.verbose:
        sys.argv.append("--verbose")

    from paperd.cli import main as cli

    return cli()


if __name__ == "__main__":
    raise SystemExit(main())
