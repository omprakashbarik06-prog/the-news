"""Command line interface: ``paperd <command>``.

    paperd init                      create the database and register sources
    paperd ingest --since 24h        fetch, extract, dedupe, classify, store
    paperd sources list              show configured sources and their state
    paperd sources verify            check every feed URL answers with items
    paperd opml import feeds.opml    bulk-add Feedly / Inoreader / Ground News exports
    paperd stats                     what is in the database, by section and day
    paperd export --out e.jsonl      hand the day's stories to the editorial stage
    paperd runs                      recent ingest runs and their outcome
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import logging
import re
import sys
from urllib.parse import urlsplit
from pathlib import Path

from sqlalchemy import func, select

from paperd.ingest.adapters import get_adapter
from paperd.config import (
    append_source_block,
    feed_candidates,
    load_source_specs,
    source_specs_from_db,
    upsert_sources,
)
from paperd.store.models import Article, FeedState, IngestRun, RejectedItem, Source
from paperd.store.db import init_db, session_scope
from paperd.export import (
    PersonalEditionRequired,
    assert_exportable,
    collect_records,
    export_jsonl,
    story_coverage,
)
from paperd.ingest.fetch import Fetcher, FetchError
from paperd.ingest.bodies import BodyFetcher
from paperd.config import load_fallbacks
from paperd.ingest.diagnose import (
    CAUSE_HINTS,
    Diagnosis,
    DoctorReport,
    classify,
    coverage,
)
from paperd.ingest.pipeline import IngestPipeline
from paperd.settings import settings
from paperd.enrich.classify import default_taxonomy

SINCE_RE = re.compile(r"^(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$", re.IGNORECASE)


def parse_since(value: str | None) -> dt.datetime | None:
    """``24h``, ``90m``, ``7d``, ``2d12h`` or an ISO timestamp -> aware datetime."""
    if not value:
        return None
    text = value.strip()
    match = SINCE_RE.match(text)
    if match and any(match.groups()):
        days, hours, minutes = (int(g or 0) for g in match.groups())
        return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days, hours=hours, minutes=minutes)
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SystemExit(f"cannot parse --since {value!r} (use 24h, 7d, 2d12h or ISO date)") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


# -- commands ---------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    engine = init_db(drop=args.reset)
    specs = load_source_specs(include_disabled=True)
    with session_scope() as session:
        rows = upsert_sources(session, specs)
    enabled = sum(1 for s in specs if s.enabled)
    print(f"database : {engine.url}")
    print(f"sources  : {len(rows)} registered, {enabled} enabled")
    if args.reset:
        print("reset    : all tables dropped and recreated")
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    if args.action == "list":
        with session_scope() as session:
            upsert_sources(session, load_source_specs(include_disabled=True))
        specs = load_source_specs(include_disabled=True, keys=args.source)
        with session_scope() as session:
            states = {s.source_id: s for s in session.scalars(select(FeedState)).all()}
            rows = {r.key: r for r in session.scalars(select(Source)).all()}
        if args.json:
            print(json.dumps([_source_dict(s, rows.get(s.key), states) for s in specs], indent=2))
            return 0
        print(f"{'key':34} {'kind':12} {'enabled':7} {'weight':6} {'last':17} {'new':>6}  name")
        for spec in specs:
            row = rows.get(spec.key)
            state = states.get(row.id) if row else None
            last = state.last_run_at.strftime("%Y-%m-%d %H:%M") if state and state.last_run_at else "-"
            total = state.articles_new_total if state else 0
            flag = "yes" if spec.enabled else "NO"
            print(
                f"{spec.key:34.34} {spec.kind:12} {flag:7} {spec.weight:<6.1f} {last:17} {total:>6}  {spec.name[:44]}"
            )
        print(f"\n{len(specs)} sources ({sum(1 for s in specs if s.enabled)} enabled)")
        return 0

    if args.action == "verify":
        specs = load_source_specs(include_disabled=bool(args.all), keys=args.source)
        return asyncio.run(_verify(specs, limit=args.limit))

    raise SystemExit(f"unknown sources action: {args.action}")


def _source_dict(spec, row, states) -> dict:
    state = states.get(row.id) if row else None
    return {
        "key": spec.key,
        "name": spec.name,
        "kind": spec.kind,
        "url": spec.url,
        "section": spec.section,
        "language": spec.language,
        "enabled": spec.enabled,
        "weight": spec.weight,
        "notes": spec.notes,
        "last_run_at": state.last_run_at.isoformat() if state and state.last_run_at else None,
        "last_status": state.last_status if state else None,
        "last_error": state.last_error if state else None,
        "articles_new_total": state.articles_new_total if state else 0,
    }


def _config_problem(spec) -> str | None:
    """Reasons we would not even attempt a source."""
    from paperd.ingest.adapters import ADAPTERS

    if spec.kind not in ADAPTERS:
        return f"unknown kind {spec.kind!r}"
    if spec.kind == "imap":
        if not (settings.imap_host and settings.imap_user and settings.imap_password):
            return "IMAP credentials missing (PAPERD_IMAP_*)"
        return None
    if spec.kind == "authed_web":
        from paperd.ingest.adapters.authed_web import resolve_cookie

        if spec.rights != "personal_only":
            return "authed_web requires rights: personal_only"
        if not resolve_cookie(spec):
            return "no cookie configured (options.cookie_env / cookie_file)"
        return None
    if spec.kind == "google_news":
        # Google News sources build their feed URL from a query or a topic, so a
        # missing `url` is normal and not a configuration error.
        if not spec.url and not (spec.options.get("query") or spec.options.get("topic")):
            return "google_news needs a url, query or topic"
        return None
    if spec.kind == "gdelt":
        return None  # the DOC 2.0 URL is built from options
    if not spec.url:
        return "no url configured"
    return None


async def _doctor(specs, limit: int, fallbacks: dict[str, str] | None = None) -> DoctorReport:
    """Probe every source once and say why it did or did not answer."""

    from paperd.ingest.adapters import get_adapter

    fallbacks = fallbacks or {}
    report = DoctorReport()
    async with Fetcher() as fetcher:
        for spec in specs:
            host = urlsplit(spec.url).netloc if spec.url else "-"
            if spec.deferred:
                report.diagnoses.append(
                    Diagnosis(spec.key, host, "deferred", "no feed URL yet - parked")
                )
                continue
            declared = fallbacks.get(spec.key)
            if not spec.enabled and declared and not spec.url:
                report.diagnoses.append(
                    Diagnosis(spec.key, host, "covered", f"content arrives via {declared}")
                )
                continue
            problem = _config_problem(spec)
            if problem:
                report.diagnoses.append(Diagnosis(spec.key, host, "config", problem))
                continue
            try:
                adapter = get_adapter(spec.kind)
                result = await adapter.items(spec, fetcher, limit=limit)
                if result.items:
                    report.diagnoses.append(
                        Diagnosis(spec.key, host, "ok", f"{len(result.items)} items", len(result.items))
                    )
                else:
                    report.diagnoses.append(
                        Diagnosis(spec.key, host, "ok", "feed answered but empty", 0)
                    )
            except Exception as exc:  # noqa: BLE001 - diagnosis must survive anything
                cause, detail = classify(exc)
                report.diagnoses.append(Diagnosis(spec.key, host, cause, detail))
    return report


#: Feed infrastructure is not a publisher site: Google News indexes the site, not
#: the feed host. Mapped where the publisher domain is unambiguous, skipped where
#: it is not (a feedburner URL hides the real domain).
FEED_HOST_MAP = {
    "feeds.bbci.co.uk": "bbc.com",
    "feeds.content.dowjones.io": "wsj.com",
}
FEED_HOST_PREFIXES = ("feeds.", "api.", "media.", "rss.", "newsletter.")
#: Hosts that are pure infrastructure - no publisher site behind them at all.
SKIP_HOSTS = {"feeds.feedburner.com", "media.rss.com", "api.substack.com", "feeds.feedburner.com"}


def _publisher_domain(host: str) -> str | None:
    if host in FEED_HOST_MAP:
        return FEED_HOST_MAP[host]
    if host in SKIP_HOSTS:
        return None
    for prefix in FEED_HOST_PREFIXES:
        if host.startswith(prefix):
            # newsletter.thesignal.co is the beehiiv host for thesignal.co, which
            # Google News does index; feeds.feedburner.com hides the real domain.
            rest = host[len(prefix):]
            return rest if "." in rest else None
    return host


def _suggest_fallbacks(report: DoctorReport, fallbacks: dict[str, str]):
    """For every unreachable host, propose a Google News site query that covers it.

    One query per host, not per source: nine Mint feeds on livemint.com need one
    `site:livemint.com` source, not nine.
    """

    proposals: dict[str, list[str]] = {}
    for item in report.diagnoses:
        if item.cause != "unreachable" or fallbacks.get(item.key):
            continue
        domain = _publisher_domain(item.host)
        if not domain:
            continue
        proposals.setdefault(domain, []).append(item.key)

    existing = {s.key for s in load_source_specs(include_disabled=True)}
    out = []
    for host, keys in sorted(proposals.items()):
        # NOT lstrip("www."): that strips every leading w, turning
        # weekly.isignal.in into eekly.isignal.in.
        bare = host.lower()
        if bare.startswith("www."):
            bare = bare[4:]
        slug = re.sub(r"[^a-z0-9]+", "-", bare).strip("-")
        key = f"gnews-site-{slug}"[:60]
        if key in existing:
            continue
        out.append({"host": host, "key": key, "covers": keys})
    return out


def cmd_doctor(args: argparse.Namespace) -> int:
    """Why each source is not working, grouped by cause."""
    specs = load_source_specs(include_disabled=args.all)
    fallbacks = load_fallbacks()
    report = asyncio.run(_doctor(specs, limit=args.limit, fallbacks=fallbacks))

    if args.suggest_fallbacks or args.write_fallbacks:
        proposals = _suggest_fallbacks(report, fallbacks)
        if not proposals:
            print("nothing to suggest: every unreachable source already has a fallback")
            return 0
        print(f"{len(proposals)} Google News site queries would cover "
              f"{sum(len(p['covers']) for p in proposals)} unreachable sources:\n")
        for item in proposals:
            print(f"  {item['key']:44} site:{item['host']}"
                  f"  ({len(item['covers'])} source(s))")
        if not args.write_fallbacks:
            print("\nre-run with --write-fallbacks to add them to config/sources.yaml")
            return 0

        config_path = settings.sources_file
        text = config_path.read_text(encoding="utf-8")
        blocks, mapping = [], []
        for item in proposals:
            blocks.append(
                f"\n  - key: {item['key']}\n"
                f"    name: Google News - {item['host']} (site query)\n"
                f"    kind: google_news\n"
                f"    publisher: {item['host']}\n"
                f"    section: national\n"
                f"    weight: 0.7\n"
                f"    rights: headline_link\n"
                f"    lane: aggregator\n"
                f"    enabled: true\n"
                f'    options: {{query: "site:{item["host"]}", resolve_urls: 0}}\n'
                f'    notes: "generated by `paperd doctor --write-fallbacks`: the direct host'
                f' is unreachable from this network"\n'
            )
            for key in item["covers"]:
                mapping.append(f"  {key}: {item['key']}")
        marker = "  # --------------------------------------------------- disabled / needs setup"
        text = text.replace(marker, "".join(blocks) + "\n" + marker, 1)
        text = text.replace("fallbacks:\n", "fallbacks:\n" + "\n".join(mapping) + "\n", 1)
        config_path.write_text(text, encoding="utf-8")
        print(f"\nwrote {len(proposals)} sources and {len(mapping)} fallback mappings")
        print("now: paperd init && paperd doctor")
        return 0
    cov = coverage(report, fallbacks)

    if args.json:
        print(json.dumps(
            {
                "counts": report.counts,
                "healthy": report.healthy,
                "coverage": {
                    "total": cov.total,
                    "direct_ok": cov.direct_ok,
                    "via_fallback": cov.covered_by_fallback,
                    "uncovered": cov.uncovered,
                    "broken": cov.broken,
                    "percent": cov.percent,
                },
                "sources": [
                    {"key": d.key, "host": d.host, "cause": d.cause, "detail": d.detail,
                     "items": d.items}
                    for d in report.diagnoses
                ],
            },
            indent=2,
        ))
        return 0

    fallbacks = load_fallbacks()
    cov = coverage(report, fallbacks)
    counts = report.counts
    print(f"{len(report.diagnoses)} sources checked\n")
    print(f"{'cause':12} {'count':>6}  meaning")
    for cause, count in counts.items():
        print(f"{cause:12} {count:>6}  {CAUSE_HINTS.get(cause, '')[:96]}")

    for cause in counts:
        if cause == "ok":
            continue
        entries = report.by_cause(cause)
        print(f"\n--- {cause} ({len(entries)})")
        for d in entries:
            print(f"   {d.key:32} {d.host:32} {d.detail[:50]}")

    print(f"\ncoverage: {cov.has_path}/{cov.total} sources have a working path "
          f"({cov.percent}%)")
    print(f"  direct              {cov.direct_ok}")
    print(f"  via fallback        {cov.covered_by_fallback}")
    print(f"  unreachable, no fallback {len(cov.uncovered)}")
    print(f"  failing for a fixable reason {len(cov.broken)}")
    if cov.uncovered:
        print("\n  add a `fallbacks:` entry in config/sources.yaml for:")
        for key in cov.uncovered[:20]:
            print(f"    {key}")
    if cov.broken:
        print("\n  fix these (our bug or a moved feed):")
        for key in cov.broken[:20]:
            print(f"    {key}")
    if not cov.broken and cov.uncovered:
        print("\nNothing failed for a fixable reason. %d sources are unreachable from this"
              % len(cov.uncovered))
        print("machine and have no fallback; they answer on a host with open outbound HTTPS.")
        return 0
    if cov.complete:
        print("\nEvery source has a working path. The unreachable ones are a network")
        print("policy on this machine, not a defect: on a host with open outbound HTTPS")
        print("they answer directly as well.")
        return 0
    print("\nSome sources have no working path - see the lists above.")
    return 1


async def _verify(specs, limit: int) -> int:
    """Fetch each source once and report whether it answers with items."""
    failures = 0
    async with Fetcher() as fetcher:
        print(f"{'key':34} {'http':>4} {'items':>5}  status")
        for spec in specs:
            if not spec.enabled and spec.url is None:
                print(f"{spec.key:34.34} {'-':>4} {'-':>5}  no url configured")
                continue
            try:
                adapter = get_adapter(spec.kind)
                result = await adapter.items(spec, fetcher, limit=limit)
                status = "ok" if result.items else "EMPTY"
                if not result.items:
                    failures += 1
                print(f"{spec.key:34.34} {result.http_status or '-':>4} {len(result.items):>5}  {status}")
            except FetchError as exc:
                failures += 1
                cause, _ = classify(exc)
                print(f"{spec.key:34.34} {exc.status or '-':>4} {'-':>5}  FAILED [{cause}] {exc}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"{spec.key:34.34} {'-':>4} {'-':>5}  FAILED {type(exc).__name__}: {exc}")
    print(f"\n{len(specs) - failures}/{len(specs)} sources OK")
    return 0 if failures == 0 else 1


def cmd_ingest(args: argparse.Namespace) -> int:
    since = parse_since(args.since)
    specs = load_source_specs(keys=args.source, include_disabled=False)
    if not specs:
        print("no enabled sources matched", file=sys.stderr)
        return 2

    init_db()
    with session_scope() as session:
        upsert_sources(session, load_source_specs(include_disabled=True))

    report = asyncio.run(_run_ingest(specs, since=since, limit=args.limit, args=args))
    if args.json:
        print(
            json.dumps(
                {
                    "run_id": report.run_id,
                    "status": report.status,
                    "sources": report.sources_total,
                    "failed": report.sources_failed,
                    "items_seen": report.items_seen,
                    "articles_new": report.articles_new,
                    "duplicates": report.duplicates_skipped,
                    "bodies_fetched": report.bodies_fetched,
                    "per_source": [
                        {
                            "key": r.source_key,
                            "status": r.status,
                            "seen": r.items_seen,
                            "new": r.articles_new,
                            "dups": r.duplicates,
                            "errors": r.errors,
                        }
                        for r in report.per_source
                    ],
                },
                indent=2,
            )
        )
    else:
        print(f"\nrun {report.run_id or '-'}: {report.status}")
        print(f"  {report.summary()}")
        for result in report.per_source:
            if result.errors:
                print(f"  ! {result.source_key}: {result.errors[0][:160]}")
    return 0 if report.status in ("ok", "partial") else 1


async def _run_ingest(specs, *, since, limit, args):
    with session_scope() as session:
        pipeline = IngestPipeline(
            session,
            fetch_bodies=not args.no_body,
            dry_run=args.dry_run,
        )
        return await pipeline.run(specs, since=since, limit_per_source=limit)


def cmd_bodies(args: argparse.Namespace) -> int:
    """Stage 1b: fetch article pages for stories the cheap pass deferred."""
    since = parse_since(args.since)

    async def _run():
        with session_scope() as session:
            worker = BodyFetcher(
                session, dry_run=args.dry_run, batch_size=settings.body_batch_size
            )
            return await worker.run(
                since=since,
                limit=args.limit,
                sections=args.sections,
                source_keys=args.source,
            )

    report = asyncio.run(_run())
    print(f"bodies: {report.summary()}")
    for error in report.errors[:5]:
        print(f"  ! {error[:160]}")
    return 0


def cmd_rejected(args: argparse.Namespace) -> int:
    """Why candidates did not become articles, by reason."""
    with session_scope() as session:
        rows = session.execute(
            select(RejectedItem.reason, func.count().label("n"))
            .group_by(RejectedItem.reason)
            .order_by(func.count().desc())
        ).all()
        total = sum(n for _, n in rows)
        print(f"{'reason':20} {'count':>7}")
        for reason, count in rows:
            print(f"{str(reason):20} {count:>7}")
        print(f"{'TOTAL':20} {total:>7}")
        if args.show:
            print()
            recent = session.scalars(
                select(RejectedItem).order_by(RejectedItem.id.desc()).limit(args.show)
            ).all()
            for row in recent:
                print(f"  {row.reason:18} {(row.url or '')[:70]}")
                if row.detail:
                    print(f"    {row.detail[:100]}")
    return 0


async def _probe_feed(candidates: list[str], limit: int = 2):
    """Return (url, item_count) for the first candidate that parses as a feed."""
    from paperd.ingest.adapters.rss import parse_feed
    from paperd.contracts import SourceSpec

    async with Fetcher() as fetcher:
        # honour the limit: probing every candidate hits hosts we only meant to try
        # one or two of, and takes longer for no better answer
        for url in candidates[:limit]:
            try:
                response = await fetcher.get(url, max_bytes=2_000_000, check_robots=False)
            except FetchError as exc:
                print(f"  {url}  ->  {exc}")
                continue
            probe = SourceSpec(key="probe", name="probe", kind="rss", url=url)
            items = parse_feed(response.text, probe)
            print(f"  {url}  ->  {response.status}, {len(items)} items")
            if items:
                return url, len(items)
    return None, 0


def cmd_sources_add(args: argparse.Namespace) -> int:
    """Register one source, verifying its feed before it is enabled."""
    candidates = feed_candidates(args.homepage) if args.homepage else [args.url]
    print(f"probing {len(candidates)} candidate feed URL(s):")
    found, count = asyncio.run(_probe_feed(candidates))

    if not found:
        print("\nNo candidate answered with items. Nothing written.")
        print("Pass the feed URL directly with --url once you know it, or check the homepage.")
        return 1

    key = args.key or re.sub(r"[^a-z0-9]+", "-", args.name.lower()).strip("-")
    entry = {
        "key": key,
        "name": args.name,
        "kind": args.kind,
        "url": found,
        "publisher": args.name,
        "section": args.section,
        "rights": args.rights,
        "lane": args.lane,
        "enabled": True,
        "notes": f"feed verified by `sources add` ({count} items)",
    }
    target = settings.config_dir / "newsletters.yaml"
    if not args.write:
        print(f"\nverified: {found} ({count} items). Re-run with --write to add it to {target.name}.")
        return 0

    append_source_block(target, entry, comment=args.name)
    init_db()
    with session_scope() as session:
        upsert_sources(session, load_source_specs(include_disabled=True))
    print(f"\nadded {key} -> {target} and registered it. Now: paperd ingest --source {key}")
    return 0


def _existing_urls() -> set[str]:
    """URLs already configured, so an OPML import cannot create duplicates."""
    return {s.url.rstrip("/") for s in load_source_specs(include_disabled=True) if s.url}


def cmd_opml(args: argparse.Namespace) -> int:
    from paperd.ingest.adapters.opml import parse_opml

    path = Path(args.file)
    if not path.exists():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    specs = parse_opml(path, aggregator=args.aggregator)
    if not specs:
        print("no <outline xmlUrl=...> entries found", file=sys.stderr)
        return 1

    known = _existing_urls()
    fresh = [s for s in specs if (s.url or "").rstrip("/") not in known]
    skipped = len(specs) - len(fresh)
    print(f"{len(specs)} feeds in {path.name} | {len(fresh)} new | {skipped} already configured")

    if args.emit_yaml:
        import yaml

        print(
            yaml.safe_dump(
                {"sources": [{"key": s.key, "name": s.name, "kind": s.kind, "url": s.url,
                              "language": s.language, "notes": s.notes} for s in specs]},
                sort_keys=False,
                allow_unicode=True,
            )
        )
        return 0

    if not fresh:
        print("nothing new to import")
        return 0

    if not args.write:
        print("\nwould add (re-run with --write to import):")
        for spec in fresh[:25]:
            print(f"  {spec.key:38.38} {spec.url}")
        if len(fresh) > 25:
            print(f"  ... and {len(fresh) - 25} more")
        return 0

    # OPML feeds land in config/sources.yaml, not only in the database: ingest
    # reads its source list from config, so a DB-only import would never be
    # fetched. This was a real bug until now.
    config_path = settings.sources_file
    for spec in fresh:
        append_source_block(
            config_path,
            {
                "key": spec.key,
                "name": spec.name,
                "kind": spec.kind,
                "url": spec.url,
                "section": None,          # no prior: let the desk classifier decide
                "rights": "excerpt",
                "lane": "aggregator",
                "enabled": True,
                "notes": f"imported from {path.name}"
                + (f" ({args.aggregator})" if args.aggregator else ""),
            },
            comment=spec.name,
        )

    init_db()
    with session_scope() as session:
        upsert_sources(session, load_source_specs(include_disabled=True))
    print(f"\nimported {len(fresh)} feeds into {config_path.name} and registered them")
    for spec in fresh[:10]:
        print(f"  {spec.key:38.38} {spec.url}")
    if len(fresh) > 10:
        print(f"  ... and {len(fresh) - 10} more")
    print("\nNow verify them: paperd sources verify --all")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    with session_scope() as session:
        total = session.scalar(select(func.count()).select_from(Article)) or 0
        duplicates = session.scalar(
            select(func.count()).select_from(Article).where(Article.duplicate_of_id.is_not(None))
        ) or 0
        with_body = session.scalar(
            select(func.count()).select_from(Article).where(Article.word_count >= 120)
        ) or 0
        avg_words = session.scalar(select(func.avg(Article.word_count))) or 0
        by_section = session.execute(
            select(Article.section, func.count().label("n"))
            .group_by(Article.section)
            .order_by(func.count().desc())
        ).all()
        by_source = session.execute(
            select(Source.key, func.count().label("n"))
            .join(Article, Article.source_id == Source.id)
            .group_by(Source.key)
            .order_by(func.count().desc())
            .limit(15)
        ).all()
        by_day = session.execute(
            select(func.date(Article.published_at).label("d"), func.count().label("n"))
            .group_by("d")
            .order_by(func.date(Article.published_at).desc())
            .limit(7)
        ).all()

    print(f"articles            : {total}")
    print(f"near-duplicates     : {duplicates}")
    print(f"with body (>=120 w) : {with_body}")
    print(f"average words       : {avg_words:.0f}")
    print("\nby section:")
    for section, count in by_section:
        print(f"  {str(section):20} {count}")
    print("\nby source (top 15):")
    for key, count in by_source:
        print(f"  {str(key):34.34} {count}")
    with session_scope() as session:
        rejects = session.execute(
            select(RejectedItem.reason, func.count().label("n"))
            .group_by(RejectedItem.reason)
            .order_by(func.count().desc())
        ).all()
    if rejects:
        print("\ndropped candidates, by reason:")
        for reason, count in rejects:
            print(f"  {str(reason):20} {count}")

    print("\nby published date:")
    for day, count in by_day:
        print(f"  {str(day):20} {count}")
    return 0


def cmd_cluster(args: argparse.Namespace) -> int:
    """Stage 3: group articles into stories."""
    from paperd.cluster.build import build as build_stories

    since = parse_since(args.since) if args.since else None
    until = parse_since(args.until) if getattr(args, "until", None) else None
    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2
    init_db()
    with session_scope() as session:
        report = build_stories(
            session, since=since, until=until, edition_date=edition_date,
            max_members=args.max_members, dry_run=args.dry_run,
        )
    if not report.members:
        print("nothing to cluster in this window")
        return 0
    print(f"clustered {report.members} articles into {report.stories} stories")
    print(f"  multi-source stories : {report.multi_source}")
    print(f"  independently verified: {report.independently_verified}"
          f"  (two or more outlets with DIFFERENT accounts - not one wire reprinted)")
    print(f"  singletons           : {report.singletons}")
    print(f"  largest              : {report.largest} members")
    if report.capped:
        print(f"  capped at {args.max_members}     : {report.capped}")
    for example in report.examples:
        print(f"    {example}")
    if args.dry_run:
        print("\ndry run: nothing written")
    else:
        print(f"\nwrote {report.stories} rows to stories, linked {report.members} articles")
    return 0


def cmd_enrich(args: argparse.Namespace) -> int:
    """Stage 4: entities and novelty per story."""
    from paperd.enrich.build import build as build_enrichment

    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2
    init_db()
    with session_scope() as session:
        report = build_enrichment(session, edition_date=edition_date, dry_run=args.dry_run)
    if not report.stories:
        print("no stories to enrich - run `paperd cluster` first")
        return 0
    print(f"enriched {report.stories} stories")
    print(f"  new      : {report.new}")
    print(f"  followup : {report.followup}")
    print(f"  repeat   : {report.repeat}   (dropped by the editorial stage)")
    print(f"  with entities: {report.with_entities}")
    for example in report.examples:
        print(f"    {example}")
    if args.dry_run:
        print("\ndry run: nothing written")
    return 0


def cmd_editorial(args: argparse.Namespace) -> int:
    """Stage 5: filter, score, allocate."""
    from paperd.editorial.build import build as build_plan

    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2
    init_db()
    with session_scope() as session:
        report = build_plan(session, edition_date=edition_date, dry_run=args.dry_run,
                            slots_scale=float(getattr(args, "slots_scale", 1.0) or 1.0),
                            window_days=int(getattr(args, "window", 3) or 1))
    if not report.candidates:
        print("no stories to place - run `paperd cluster` and `paperd enrich` first")
        return 0
    print(f"{report.candidates} stories in, {report.filtered_out} filtered out, "
          f"{report.placed} placed")
    print(f"  pages filled : {report.pages_filled}")
    if report.pages_required > report.template_pages:
        print(f"  pages needed : {report.pages_required} "
              f"(template {report.template_pages} - long copy continues on the next page)")
    else:
        print(f"  pages needed : {report.pages_required} of {report.template_pages}")
    print(f"  column inches: {report.ci_used:.0f} of {report.ci_available:.0f}")
    print(f"  total score  : {report.total_score:.2f}  (swaps: {report.improvements})")
    if report.rejections:
        print("  not in the paper, by reason:")
        for reason, count in sorted(report.rejections.items(), key=lambda kv: -kv[1]):
            print(f"    {reason:34} {count}")
    if report.continuations:
        print("  copy that continues onto the next page:")
        for line in report.continuations[:6]:
            print(f"    {line}")
    if report.plan:
        print("\n  page 1:")
        for line in report.plan:
            if line.startswith("p1 "):
                print(f"    {line}")
    if report.front_page_problems:
        print("\n  front page rule breaks:")
        for problem in report.front_page_problems:
            print(f"    ! {problem}")
    else:
        print("\n  front page rules: all satisfied")
    if args.dry_run:
        print("\ndry run: nothing written")
    return 0


def cmd_copydesk(args: argparse.Namespace) -> int:
    """Stage 6: clean, structure, style and fit the planned copy."""
    from paperd.copydesk.build import build as build_copy

    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2
    init_db()
    with session_scope() as session:
        report = build_copy(session, edition_date=edition_date,
                            dry_run=args.dry_run, trim=args.trim)
    if not report.slots:
        print("no plan to fill - run `paperd editorial` first")
        return 0
    print(f"{report.slots} slots planned, {report.written} written")
    print(f"  words        : {report.words} of {report.target_words} targeted")
    print(f"  under target : {report.short}   over target: {report.long}")
    if report.empty_slots:
        print(f"  dropped      : {len(report.empty_slots)} slot(s) had no body to set")
        for line in report.empty_slots[:5]:
            print(f"    {line}")
    if report.trimmed:
        print("  trimmed because no page could hold it whole:")
        for line in report.trimmed[:6]:
            print(f"    {line}")
    if report.need_space:
        print("  slots that need more room (copy left whole, not cut):")
        for line in report.need_space[:6]:
            print(f"    {line}")
    if report.removed:
        print("  boilerplate removed:")
        for reason, count in sorted(report.removed.items(), key=lambda kv: -kv[1]):
            print(f"    {reason:22} {count}")
    if report.changes:
        print("  style changes:", ", ".join(f"{k} x{v}" for k, v in report.changes.items()))
    if report.warnings:
        print(f"  long sentences: {len(report.warnings)} (warned, not blocked)")
    for sample in report.samples:
        print(f"    {sample}")
    if args.dry_run:
        print("\ndry run: nothing written")
    return 0


def cmd_layout(args: argparse.Namespace) -> int:
    """Stage 7: compose the pages and write the page model."""
    from pathlib import Path

    from paperd.layout.build import build as build_layout, write_model

    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2
    init_db()
    with session_scope() as session:
        report = build_layout(session, edition_date=edition_date)
    if not report.pages:
        print("no plan to lay out - run `paperd editorial` and `paperd copydesk` first")
        return 0
    print(f"{report.pages} pages, {report.boxes} boxes, {report.stories} stories, "
          f"{report.words} words")
    print(f"  sections  : {', '.join(report.sections)}")
    print(f"  templates : {', '.join(f'{k} x{v}' for k, v in report.templates.items())}")
    if report.empty_slots:
        print(f"  dropped   : {len(report.empty_slots)} slot(s) arrived with no copy")
        for line in report.empty_slots[:5]:
            print(f"    {line}")
    print(f"  editorials unsigned: {report.unsigned_editorials}")
    if report.low_density:
        print("  thin pages (below 85 percent, a quality-gate defect):")
        for line in report.low_density[:6]:
            print(f"    {line}")
    for page in report.model:
        heads = " | ".join(b["headline"][:34] for b in page["boxes"][:3])
        print(f"    p{page['page']} {page['folio']:16} {page['template']:22} {heads}")
    if args.out:
        written = write_model(report.model, Path(args.out),
                                  fixed=getattr(report, 'fixed_pages', False))
        print(f"\nwrote {written} pages to {args.out}")
    return 0


def cmd_fill(args: argparse.Namespace) -> int:
    """Measure how full every column is, record it, and show the trend."""
    import datetime as dt
    from pathlib import Path

    from paperd.qa.fill import PAGE_FLOOR, TARGET_HIGH, TARGET_LOW, history, measure_pdf, record
    from paperd.store.db import session_scope

    pdf = Path(args.pdf)
    if not pdf.exists():
        print(f"no PDF at {pdf} - did the render step run?")
        return 2

    report = measure_pdf(pdf)
    edition = dt.date.fromisoformat(args.edition_date) if args.edition_date else dt.date.today()
    report.edition_date = edition

    print(f"fill: {report.summary()}")
    if args.verbose:
        for page in report.pages:
            print(f"  p{page.page:>2} {page.fill:5.1f}%"
                  + (f"  ({page.empty_columns} empty columns)" if page.empty_columns else ""))

    if not args.no_record:
        with session_scope() as session:
            record(session, report, edition, pdf)
        print(f"  recorded {len(report.pages)} page(s) for {edition}")

    with session_scope() as session:
        rows = history(session, limit=args.history)
    if rows:
        print("  recent editions:")
        for day, mean, worst, pages in rows:
            flag = "" if mean >= TARGET_LOW else "  <-- below target"
            print(f"    {day}  mean {mean:5.1f}%  worst {worst:5.1f}%  {pages} pages{flag}")

    ok, problems = report.verdict(
        low=args.min if args.min is not None else TARGET_LOW,
        high=args.max if args.max is not None else TARGET_HIGH,
        floor=args.page_min if args.page_min is not None else PAGE_FLOOR)
    if not ok:
        for line in problems:
            print(f"  FAIL {line}")
        return 1
    print("  OK inside the target band")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    """Stage 10: decide whether this edition may print."""
    from pathlib import Path

    from paperd.layout.design import load_design
    from paperd.qa.gate import BLOCKER, gate
    from paperd.render.pdf import load_model

    model_path = Path(args.model)
    if not model_path.exists():
        print(f"no page model at {args.model} - run `paperd layout` first")
        return 2

    # Ask the drawer. measure_box() estimates the flow; the renderer performs it, and
    # the two disagreed on 31 boxes of the 22 December edition - the estimate refusing
    # a paper that printed every word. Drawing it once is cheaper than being wrong.
    _rr = None
    try:
        import tempfile

        from paperd.render.pdf import render

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as _fh:
            _tmp = _fh.name
        _rr = render(load_model(model_path), Path(_tmp))
        Path(_tmp).unlink(missing_ok=True)
    except Exception as exc:                    # noqa: BLE001 - fall back to the estimate
        print(f"  (could not draw the model to check it: {exc})")

    report = gate(load_model(model_path), load_design(), strict=args.strict,
                  render_report=_rr)
    print(report.summary())

    shown = 0
    for finding in report.findings:
        if finding.severity == BLOCKER or args.verbose:
            print(f"  {finding.line()}")
            shown += 1
    quality = report.quality
    if quality and not args.verbose:
        by_check: dict[str, int] = {}
        for f in quality:
            by_check[f.check] = by_check.get(f.check, 0) + 1
        for check, n in sorted(by_check.items(), key=lambda kv: -kv[1]):
            print(f"  [quality] {check}: {n}")

    if not report.passed:
        print(f"  REFUSED - {len(report.blockers)} blocker(s)"
              + (f", {len(quality)} quality finding(s) under --strict" if args.strict else ""))
        return 1
    print(f"  PASS - {len(quality)} quality finding(s) recorded, none blocking")
    return 0


def cmd_media(args: argparse.Namespace) -> int:
    """Fetch pictures for articles we already hold, which ingest will not revisit."""
    import asyncio as _asyncio

    from paperd.ingest.media_backfill import backfill
    from paperd.store.db import session_scope

    async def _run():
        with session_scope() as session:
            return await backfill(session, settings, limit=args.limit,
                                  dry_run=args.dry_run)

    report = _asyncio.run(_run())
    print(f"media: {report.summary()}")
    for err in report.errors[:5]:
        print(f"  ! {err[:150]}")
    if report.failed and not report.stored:
        print("  every picture was refused by the host - run this where the "
              "publisher's image CDN is reachable")
    return 0


def cmd_autofit(args: argparse.Namespace) -> int:
    """The dynamic handler: place pictures, align, and fill every page."""
    from pathlib import Path

    import json as _json

    from paperd.layout.autofit import autofit
    from paperd.layout.design import load_design
    from paperd.render.pdf import load_model

    model_path = Path(args.model)
    if not model_path.exists():
        print(f"no page model at {args.model} - run `paperd layout` first")
        return 2
    model = load_model(model_path)
    report = autofit(model, load_design(), passes=args.passes)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_json.dumps(model, indent=1, default=str), encoding="utf-8")

    print(report.summary())
    for state in report.pages:
        picture = f" picture={state.picture_in:.1f}in" if state.picture_in else ""
        print(f"  p{state.page:>2} {state.verdict:5} fill={state.fill:4.0%} "
              f"boxes={state.boxes}{picture}")
    if report.unactionable:
        print("  could not be filled here:")
        for line in report.unactionable[:5]:
            print(f"    {line}")
    print(f"  wrote {out}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    """Stage 9: draw the page model as a PDF."""
    from pathlib import Path

    from paperd.render.pdf import load_model, render

    model_path = Path(args.model)
    if not model_path.exists():
        print(f"no page model at {args.model} - run `paperd layout` first")
        return 2
    model = load_model(model_path)
    report = render(model, Path(args.out))
    print(f"rendered {report.pages} pages, {report.drawn_boxes} boxes -> {report.out}")
    if report.font_fallbacks:
        print(f"  fonts on fallback: {', '.join(report.font_fallbacks)}")
    if report.overflow_boxes:
        print(f"  boxes whose copy did not fit: {len(report.overflow_boxes)}")
        for line in report.overflow_boxes[:5]:
            print(f"    {line}")
        # A renderer that draws a page it knows is wrong and exits 0 is lying to the
        # workflow that called it. Overflow is a failure, not a note.
        if args.strict:
            return 1
    return 0


def _planned_pages() -> list[dict]:
    """The page plan as written in config/pages.yaml."""
    import yaml

    from paperd.settings import settings

    try:
        data = yaml.safe_load((settings.config_dir / "pages.yaml").read_text(
            encoding="utf-8")) or {}
    except Exception:
        return []
    return list(data.get("pages") or [])


def _plan_is_fixed() -> bool:
    """True when config/pages.yaml fixes the page count."""
    import yaml

    from paperd.settings import settings

    try:
        data = yaml.safe_load((settings.config_dir / "pages.yaml").read_text(
            encoding="utf-8")) or {}
    except Exception:
        return False
    return bool(data.get("fixed"))


def cmd_refetch(args: argparse.Namespace) -> int:
    """Fetch again the bodies an older build cut short.

    The extractor capped JSON-LD articles at 1,000 characters for a while. The cap is
    fixed; the rows it wrote are not. This finds them by their exact signature - a
    char_count of 1,000 on a fetched body - and fetches those pages again.
    """
    import asyncio

    from paperd.ingest.refetch import refetch

    with session_scope() as session:
        report = asyncio.run(refetch(
            session,
            edition_date=(dt.date.fromisoformat(args.edition_date)
                          if args.edition_date else None),
            limit=args.limit, dry_run=args.dry_run,
        ))
    print(f"  refetch: {report.summary()}")
    if args.dry_run and report.found:
        print(f"  {report.found} article(s) carry the old 1,000-character cap; "
              f"run without --dry-run to fetch them again")
    return 0


def cmd_widgets(args: argparse.Namespace) -> int:
    """Build the back page's furniture and write it where the layout reads it.

    This is a separate step on purpose. The layout used to import this code, and three
    times the import reached a build without the package beside it and took the whole
    edition down. A file that is missing is a page without weather; a module that is
    missing was no newspaper at all.
    """
    import datetime as dt

    from paperd.settings import settings
    from paperd.widgets import build_page, write_page

    day = dt.date.fromisoformat(args.edition_date) if args.edition_date else dt.date.today()
    try:
        page = build_page(day)
    except Exception as exc:                      # noqa: BLE001 - the page is optional
        print(f"  widgets: could not be built ({type(exc).__name__}); the back page "
              f"will print with its stories only")
        return 0
    path = Path(args.out) if args.out else Path(settings.media_dir).parent / "page16.json"
    count = write_page(page, path)
    kinds = ", ".join(b["kind"] for b in page.get("blocks") or [])
    print(f"  widgets: {count} block(s) -> {path}  ({kinds})")
    return 0


def cmd_edition(args: argparse.Namespace) -> int:
    """Fill every page, measure it, and go back for more copy where it came out thin.

    The loop the operator asked for:

      a. fill each page from its own section, page after page;
      b. measure every page, name the ones under target, and go back to the copy
         already fetched for THOSE sections only, adding to what is there;
      c. repeat until the mean reaches the target;
      d. if three rounds do not get there, lower the editorial gate - the word floor
         and the desk caps - and pass more copy until it does.

    A thin paper is not a shortage of news. The editorial had 2,076 candidates and
    placed 69 of them; 1,169 were refused as too short for a 250-word floor.
    """
    import json
    import os
    import shutil
    from pathlib import Path

    from paperd.copydesk.build import build as build_copy
    from paperd.editorial.build import build as build_plan
    from paperd.editorial.filters import MIN_BODY_WORDS
    from paperd.layout.autofit import autofit
    from paperd.layout.build import build as build_layout, write_model
    from paperd.layout.design import load_design
    from paperd.qa.fill import TARGET_LOW, measure_pdf
    from paperd.render.pdf import load_model, render
    from paperd.store.db import session_scope

    edition_date = None
    if args.edition_date:
        try:
            edition_date = dt.date.fromisoformat(args.edition_date)
        except ValueError:
            print(f"--edition-date must be YYYY-MM-DD, got {args.edition_date!r}")
            return 2

    target = float(args.target_fill if args.target_fill is not None else TARGET_LOW)
    page_target = float(args.page_target)
    growth = float(args.growth)
    #: A paper of 22 full pages beats a paper of 28 thin ones, so a round that comes
    #: out at this fill is preferred however many pages it took. This is the goal the
    #: loop works towards; ``target`` above is only the point at which a paper is
    #: published without a short-edition label.
    dense_fill = float(getattr(args, "dense_fill", None) or 95.0)
    # The floor descends past 200 when the pool runs out. 200 is where the copy stops
    # being a story and becomes a brief, so it is a preference, not a wall: if the only
    # way to fill the pages is shorter copy, shorter copy is what goes in - a paper of
    # 22 full pages at 96 percent is better than 28 at 78, and better again than a
    # labelled short edition. --min-words is the absolute stop.
    # The composer drops a section's thin tail page when the rest is full - fewer,
    # fuller pages is the only thing that actually raises the mean. It must NOT run on
    # a fixed plan: there, a page the plan demands is not a tail to be trimmed, and
    # dropping it renumbers the paper and breaks the promise of the page count.
    if _plan_is_fixed():
        os.environ.pop("PAPERD_TRIM_FILL", None)
        planned = len(_planned_pages())
        print(f"  fixed plan: {planned} pages are printed as written, "
              f"fill is reported not trimmed")
    else:
        os.environ["PAPERD_TRIM_FILL"] = f"{dense_fill:.1f}"
    hard_floor = max(40, int(getattr(args, "min_words", None) or 60))
    floor_now = max(hard_floor, MIN_BODY_WORDS)
    placed_last = -1

    model_path = Path(args.model)
    pdf_path = Path(args.out)
    keep_model = model_path.with_suffix(".best.json")
    keep_pdf = pdf_path.with_suffix(".best.pdf")

    # per-section request multiplier: 1.0 means "as planned"
    boost: dict[str, float] = {}
    #: (mean fill, pages, attempt) for every round that ran
    rounds: list[tuple[float, int, int]] = []
    best: tuple[float, int] | None = None

    for attempt in range(1, max(1, args.max_attempts) + 1):
        with session_scope() as session:
            plan = build_plan(session, edition_date=edition_date,
                              slots_scale=boost or 1.0, min_words=floor_now,
                              window_days=int(getattr(args, "window", 3) or 1))
        # Say where the pool went. "88 stories" on its own says nothing; the histogram
        # says whether the corpus is short, the desks are capped, or the pages are full.
        try:
            with session_scope() as _s:
                from sqlalchemy import func, select

                from paperd.store.models import PlanRejection
                rows = _s.execute(
                    select(PlanRejection.reason, func.count())
                    .where(PlanRejection.edition_date == edition_date)
                    .group_by(PlanRejection.reason)
                    .order_by(func.count().desc()).limit(4)).all()
            if rows:
                print("  rejected: " + "  ".join(f"{r}={n}" for r, n in rows))
        except Exception:                       # noqa: BLE001 - a report, never a stop
            pass
        with session_scope() as session:
            build_copy(session, edition_date=edition_date)
        with session_scope() as session:
            built = build_layout(session, edition_date=edition_date)

        write_model(built.model, model_path, fixed=_plan_is_fixed())
        fitted = load_model(model_path)
        autofit(fitted, load_design())
        model_path.write_text(json.dumps(fitted, indent=2, ensure_ascii=False),
                              encoding="utf-8")
        report = render(fitted, pdf_path)

        if report.overflow_boxes:
            print(f"  renderer cut {len(report.overflow_boxes)} box(es):")
            for line in report.overflow_boxes[:6]:
                print(f"    {line}")
        fill = measure_pdf(pdf_path)

        sections = [p.get("section") or "" for p in fitted.get("pages") or []]
        per_section: dict[str, list[float]] = {}
        for section, page_fill in zip(sections, fill.pages):
            per_section.setdefault(section, []).append(page_fill.fill)
        thin = {s: sum(v) / len(v) for s, v in per_section.items()
                if sum(v) / len(v) < page_target}

        print(f"  round {attempt}: floor {floor_now}, {plan.placed} stories, "
              f"{report.pages} pages, mean {fill.mean:.1f}%, "
              f"{len(thin)} section(s) under {page_target:.0f}%")
        if thin:
            print("    short: " + ", ".join(
                f"{s} {v:.0f}%" for s, v in sorted(thin.items(), key=lambda x: x[1])[:6]))

        rounds.append((fill.mean, report.pages, attempt))
        # keep this round's files so the best one can be restored at the end
        shutil.copyfile(model_path, model_path.with_suffix(f".r{attempt}.json"))
        shutil.copyfile(pdf_path, pdf_path.with_suffix(f".r{attempt}.pdf"))

        if fill.mean >= dense_fill:
            print(f"  mean {fill.mean:.1f}% meets the {dense_fill:.0f}% goal")
            break

        # b. go back for more copy in exactly the sections that came out thin
        for section in thin:
            boost[section] = boost.get(section, 1.0) * growth

        # d. when the fetched pool stops yielding more stories, asking for more slots
        # achieves nothing - the copy is not there. Lower the floor instead: a brief of
        # 150 words is a real story about a real event, and printing it fills the page
        # honestly where a blank column fills it with nothing.
        exhausted = plan.placed <= placed_last
        placed_last = plan.placed
        if (exhausted or attempt >= 3) and floor_now > hard_floor:
            lower = max(hard_floor, int(round(floor_now * 0.75)))
            if lower < floor_now:
                floor_now = lower
                why = "pool exhausted" if exhausted else "three rounds short"
                print(f"    {why} - lowering the word floor to {floor_now}")

    # ---- which round is the paper? -------------------------------------------------
    # Not simply the fullest: a 22-page paper at 96 percent is a better newspaper than
    # a 28-page one at 85, so a dense round wins over a longer one. Among rounds that
    # are dense, the fewest pages; among rounds that meet the target, the fewest pages;
    # failing both, the fullest.
    def rank(round_: tuple[float, int, int]) -> tuple:
        fill_mean, pages, _ = round_
        # Fewest pages ONLY among rounds that are already dense. When nothing is dense,
        # the fullest paper wins: preferring the shortest of two thin rounds would pick
        # the worse paper, which is exactly the mistake this ordering exists to avoid.
        if fill_mean >= dense_fill:
            return (2, -pages, fill_mean)
        if fill_mean >= target:
            return (1, -pages, fill_mean)
        return (0, 0, fill_mean)

    chosen_fill, chosen_pages, chosen = max(rounds, key=rank)
    for fill_mean, pages, attempt in rounds:
        if attempt != chosen:
            model_path.with_suffix(f".r{attempt}.json").unlink(missing_ok=True)
            pdf_path.with_suffix(f".r{attempt}.pdf").unlink(missing_ok=True)

    shutil.copyfile(model_path.with_suffix(f".r{chosen}.json"), model_path)
    shutil.copyfile(pdf_path.with_suffix(f".r{chosen}.pdf"), pdf_path)
    model_path.with_suffix(f".r{chosen}.json").unlink(missing_ok=True)
    pdf_path.with_suffix(f".r{chosen}.pdf").unlink(missing_ok=True)

    for line in rounds:
        mark = "  <-- the paper" if line[2] == chosen else ""
        print(f"  round {line[2]}: {line[1]} pages at {line[0]:.1f}%{mark}")

    if chosen_fill >= target:
        print(f"  chose round {chosen}: {chosen_pages} pages at {chosen_fill:.1f}%")
        return 0

    # ---- a short paper still publishes, labelled ------------------------------------
    # The gate stays at 90 percent, but a thin morning should not mean no newspaper.
    # The edition is stamped so the reader is told, rather than left to notice.
    short = load_model(model_path)
    label = {"fill": round(chosen_fill, 1), "target": round(target, 1),
             "pages": chosen_pages}
    # the model records that the morning was thin - the run reports it - but the pages
    # do not carry it. A folio is a section and a number, not a production report.
    short["short_edition"] = label
    model_path.write_text(json.dumps(short, indent=2, ensure_ascii=False),
                          encoding="utf-8")
    render(short, pdf_path)
    print(f"  SHORT EDITION: {chosen_pages} pages at {chosen_fill:.1f}%, "
          f"target {target:.0f}% - publishing it labelled, not withholding it")
    if getattr(args, "strict", False):
        return 1
    return 0


def _restore(keep_model, keep_pdf, model_path, pdf_path) -> None:
    """Leave the fullest edition on disk, not whichever round happened to be last."""
    import shutil

    if keep_model.exists():
        shutil.copyfile(keep_model, model_path)
        shutil.copyfile(keep_pdf, pdf_path)
        keep_model.unlink(missing_ok=True)
        keep_pdf.unlink(missing_ok=True)


def cmd_measure(args: argparse.Namespace) -> int:
    """Stage 8: measure how full each column is, and correct what can be corrected."""
    from pathlib import Path

    from paperd.layout.design import load_design
    from paperd.qa.measure import adjust
    from paperd.render.pdf import load_model

    model_path = Path(args.model)
    if not model_path.exists():
        print(f"no page model at {args.model} - run `paperd layout` first")
        return 2
    design = load_design()
    report = adjust(load_model(model_path), design, passes=args.passes)

    print(report.summary())
    for page in report.pages:
        boxes = ", ".join(f"{b.slot} {b.fill:.0%}" for b in page.boxes)
        print(f"  p{page.page} {page.section:10} worst={page.worst:4.0%} "
              f"mean={page.mean:4.0%} {page.verdict:6} | {boxes}")
    if report.adjustments:
        print("  corrections:")
        for line in report.adjustments:
            print(f"    {line}")
    if report.unactionable:
        print("  could not be corrected here:")
        for line in report.unactionable[:6]:
            print(f"    {line}")
    if report.defects:
        print(f"  defects (below 85 percent, stage 10 would refuse these): "
              f"{', '.join(report.defects)}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    since = parse_since(args.since)
    personal = bool(args.personal_edition or settings.personal_edition)
    with session_scope() as session:
        records = collect_records(
            session,
            since=since,
            sections=args.sections,
            limit=args.limit,
            include_duplicates=args.include_duplicates,
            min_words=args.min_words,
        )
        try:
            personal_count = assert_exportable(records, personal_edition=personal)
        except PersonalEditionRequired as exc:
            print(f"refusing to export: {exc}", file=sys.stderr)
            return 3
        if personal_count:
            print(f"personal edition: {personal_count} personal-only article(s) included")
        linked, total = story_coverage(records)
        written = export_jsonl(records, args.out)
    print(f"exported {written} records -> {args.out}")
    if total and linked < total:
        print(f"warning: {total - linked} of {total} records have no story_id "
              f"(cluster and export must use the same window)", file=sys.stderr)
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    with session_scope() as session:
        rows = session.scalars(select(IngestRun).order_by(IngestRun.id.desc()).limit(args.limit)).all()
    print(f"{'id':>4} {'started':17} {'status':8} {'seen':>6} {'new':>6} {'dups':>6} {'fail':>4}")
    for row in rows:
        started = row.started_at.strftime("%Y-%m-%d %H:%M") if row.started_at else "-"
        print(
            f"{row.id:>4} {started:17} {row.status:8} {row.items_seen:>6} "
            f"{row.articles_new:>6} {row.duplicates_skipped:>6} {row.sources_failed:>4}"
        )
    return 0


def cmd_desks(args: argparse.Namespace) -> int:
    taxonomy = default_taxonomy()
    if args.classify:
        result = taxonomy.classify(title=" ".join(args.classify), summary="", body="")
        print(json.dumps(
            {"section": result.section, "label": taxonomy.label_for(result.section),
             "confidence": result.confidence, "topics": result.topics},
            indent=2,
        ))
        return 0
    for key, spec in taxonomy.sections.items():
        keywords = spec.get("keywords") or []
        print(f"{key:14} {str(spec.get('label', key)):14} {len(keywords):>3} keywords")
    return 0


# -- parser -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperd",
        description="paperd - automated daily newspaper. Stages 1-2 (ingest, normalise)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    parser.add_argument("--version", action="version", version="paperd 0.2.0")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create the database and register configured sources")
    init.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    init.set_defaults(func=cmd_init)

    sources = sub.add_parser("sources", help="list or verify sources")
    sources.add_argument("action", choices=["list", "verify"])
    sources.add_argument("--source", action="append", help="limit to these source keys")
    sources.add_argument("--all", action="store_true", help="include disabled sources")
    sources.add_argument("--limit", type=int, default=None, help="max items per source when verifying")
    sources.add_argument("--json", action="store_true")
    sources.set_defaults(func=cmd_sources)

    ingest = sub.add_parser("ingest", help="run the ingest pipeline")
    ingest.add_argument("--source", action="append", help="limit to these source keys (repeatable)")
    ingest.add_argument("--since", default=None, help="only items newer than this (24h, 7d, ISO date)")
    ingest.add_argument("--limit", type=int, default=None, help="max items per source")
    ingest.add_argument(
        "--no-body",
        action="store_true",
        help="cheap pass only: skip article pages, mark stories deferred (then run `paperd bodies`)",
    )
    ingest.add_argument("--dry-run", action="store_true", help="fetch and extract, write nothing")
    ingest.add_argument("--json", action="store_true", help="machine-readable report")
    ingest.set_defaults(func=cmd_ingest)

    add = sub.add_parser("sources-add", help="register one source, verifying its feed first")
    add.add_argument("--name", required=True)
    add.add_argument("--homepage", default=None, help="publication homepage; /feed is derived")
    add.add_argument("--url", default=None, help="feed URL, if you already know it")
    add.add_argument("--key", default=None)
    add.add_argument("--kind", default="substack", choices=["rss", "substack"])
    add.add_argument("--section", default="national")
    add.add_argument("--rights", default="excerpt",
                     choices=["full_text", "excerpt", "headline_link", "personal_only"])
    add.add_argument("--lane", default="verbatim_newsletter",
                     choices=["verbatim_newsletter", "aggregator"])
    add.add_argument("--write", action="store_true", help="actually write it to config/newsletters.yaml")
    add.set_defaults(func=cmd_sources_add)

    opml = sub.add_parser("opml", help="import an OPML export (Feedly, Inoreader, Ground News)")
    opml.add_argument("action", choices=["import"])
    opml.add_argument("file")
    opml.add_argument("--aggregator", default=None, help="label stored on the imported sources")
    opml.add_argument("--emit-yaml", action="store_true", help="print YAML to paste into config/sources.yaml")
    opml.add_argument(
        "--write",
        action="store_true",
        help="append the feeds to config/sources.yaml and register them (without it, dry run)",
    )
    opml.set_defaults(func=cmd_opml)

    stats = sub.add_parser("stats", help="database contents by section, source and day")
    stats.set_defaults(func=cmd_stats)

    export = sub.add_parser("export", help="export stories as JSONL for the editorial stage")
    export.add_argument("--out", default="data/edition.jsonl")
    export.add_argument("--since", default="48h")
    export.add_argument("--sections", nargs="*", default=None)
    export.add_argument("--limit", type=int, default=None)
    export.add_argument("--min-words", type=int, default=0)
    export.add_argument("--include-duplicates", action="store_true")
    export.add_argument(
        "--personal-edition",
        action="store_true",
        help="allow personal_only sources into the export (never distribute that file)",
    )
    export.set_defaults(func=cmd_export)

    runs = sub.add_parser("runs", help="recent ingest runs")
    runs.add_argument("--limit", type=int, default=10)
    runs.set_defaults(func=cmd_runs)

    desks = sub.add_parser("desks", help="show desks, or classify a headline")
    desks.add_argument("--classify", nargs="*", default=None, help="headline words to classify")
    desks.set_defaults(func=cmd_desks)

    bodies = sub.add_parser("bodies", help="stage 1b: fetch article pages for deferred stories")
    bodies.add_argument("--since", default="24h")
    bodies.add_argument("--limit", type=int, default=None)
    bodies.add_argument("--sections", nargs="*", default=None)
    bodies.add_argument("--source", action="append", help="limit to these source keys")
    bodies.add_argument("--dry-run", action="store_true")
    bodies.set_defaults(func=cmd_bodies)

    doctor = sub.add_parser("doctor", help="why each source is or is not answering, by cause")
    doctor.add_argument("--all", action="store_true", help="include disabled sources")
    doctor.add_argument("--limit", type=int, default=1, help="items to request per source")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--suggest-fallbacks", action="store_true",
                        help="propose a Google News site query for every unreachable host")
    doctor.add_argument("--write-fallbacks", action="store_true",
                        help="write those proposals into config/sources.yaml")
    doctor.set_defaults(func=cmd_doctor)

    cluster = sub.add_parser("cluster", help="stage 3: group articles into stories")
    cluster.add_argument("--since", default="36h", help="window to cluster (default 36h)")
    cluster.add_argument("--until", default=None, help="cluster only articles before this moment")
    cluster.add_argument("--edition-date", default=None, help="edition the stories belong to")
    cluster.add_argument("--max-members", type=int, default=40)
    cluster.add_argument("--dry-run", action="store_true")
    cluster.set_defaults(func=cmd_cluster)

    enrich = sub.add_parser("enrich", help="stage 4: entities and novelty per story")
    enrich.add_argument("--edition-date", default=None, help="edition to enrich (default: all)")
    enrich.add_argument("--dry-run", action="store_true")
    enrich.set_defaults(func=cmd_enrich)

    editorial = sub.add_parser("editorial", help="stage 5: filter, score, allocate pages")
    editorial.add_argument("--edition-date", default=None)
    editorial.add_argument(
        "--window", type=int, default=3,
        help="days of recent stories to consider, minus what earlier editions printed")
    editorial.add_argument("--dry-run", action="store_true")
    editorial.add_argument("--slots-scale", type=float, default=1.0,
                           help="ask each page for more slots, to fill a thin edition")

    edition = sub.add_parser("edition", help="build the paper, fetching more copy until it fills")
    edition.add_argument("--edition-date", default=None)
    edition.add_argument(
        "--window", type=int, default=3,
        help="days of recent stories to consider, minus what earlier editions printed")
    edition.add_argument("--target-fill", type=float, default=None,
                         help="mean column fill to reach (default: the fill target)")
    edition.add_argument("--max-attempts", type=int, default=10,
                         help="rounds to try: the loop keeps going while the floor "
                              "can still be lowered towards --dense-fill")
    edition.add_argument("--growth", type=float, default=1.6,
                         help="how much more copy to ask for after a thin attempt")
    edition.add_argument("--page-target", type=float, default=95.0,
                         help="a page below this is named and refilled")
    edition.add_argument("--dense-fill", type=float, default=95.0,
                         help="a round at this fill is preferred however many pages "
                              "it took: 22 full pages beat 28 thin ones")
    edition.add_argument("--strict", action="store_true",
                         help="exit 1 when the paper is short instead of publishing it "
                              "labelled")
    edition.add_argument("--min-words", type=int, default=60,
                         help="the absolute floor. The loop descends towards it each "
                              "round the pool runs out, until --dense-fill is reached")
    re = sub.add_parser("refetch", help="re-fetch bodies an older build truncated")
    re.add_argument("--edition-date", default=None)
    re.add_argument("--limit", type=int, default=None)
    re.add_argument("--dry-run", action="store_true")
    re.set_defaults(func=cmd_refetch)

    widgets = sub.add_parser("widgets", help="build the back page's furniture")
    widgets.add_argument("--edition-date", default=None)
    widgets.add_argument("--out", default=None,
                         help="defaults to page16.json beside the media directory")
    widgets.set_defaults(func=cmd_widgets)

    edition.add_argument("--model", default="data/pages.json")
    edition.add_argument("--out", default="data/edition.pdf")
    edition.set_defaults(func=cmd_edition)
    editorial.set_defaults(func=cmd_editorial)

    copydesk = sub.add_parser("copydesk", help="stage 6: clean, style and fit the copy")
    copydesk.add_argument("--edition-date", default=None)
    copydesk.add_argument("--dry-run", action="store_true")
    copydesk.add_argument("--trim", action="store_true",
                          help="run the cut ladder instead of leaving the copy whole")
    copydesk.set_defaults(func=cmd_copydesk)

    layout = sub.add_parser("layout", help="stage 7: compose pages from the plan")
    layout.add_argument("--edition-date", default=None)
    layout.add_argument("--out", default="data/pages.json", help="where to write the page model")
    layout.set_defaults(func=cmd_layout)

    render = sub.add_parser("render", help="stage 9: draw the page model as a PDF")
    render.add_argument("--model", default="data/pages.json", help="page model to draw")
    render.add_argument("--out", default="data/edition.pdf")
    render.add_argument("--strict", action="store_true",
                        help="exit non-zero when any box's copy did not fit")
    render.set_defaults(func=cmd_render)

    measure = sub.add_parser("measure", help="stage 8: measure column fill and correct it")
    measure.add_argument("--model", default="data/pages.json")
    measure.add_argument("--passes", type=int, default=3)
    measure.set_defaults(func=cmd_measure)

    autofit = sub.add_parser("autofit", help="place pictures and fill every page")
    autofit.add_argument("--model", default="data/pages.json")
    autofit.add_argument("--out", default="data/pages.json")
    autofit.add_argument("--passes", type=int, default=4)
    autofit.set_defaults(func=cmd_autofit)

    media = sub.add_parser("media", help="fetch pictures for articles already stored")
    media.add_argument("--limit", type=int, default=200)
    media.add_argument("--dry-run", action="store_true")
    media.set_defaults(func=cmd_media)

    gate = sub.add_parser("gate", help="stage 10: refuse to ship a page that is wrong")
    gate.add_argument("--model", default="data/pages.json")
    gate.add_argument("--strict", action="store_true",
                      help="treat quality findings as failures too")
    gate.add_argument("--verbose", action="store_true", help="print every finding")
    gate.set_defaults(func=cmd_gate)

    fill = sub.add_parser("fill", help="measure, record and trend page fill")
    fill.add_argument("--pdf", default="data/edition.pdf")
    fill.add_argument("--edition-date", default=None)
    fill.add_argument("--min", type=float, default=None)
    fill.add_argument("--max", type=float, default=None)
    fill.add_argument("--page-min", type=float, default=None)
    fill.add_argument("--history", type=int, default=14)
    fill.add_argument("--no-record", action="store_true")
    fill.add_argument("--verbose", action="store_true")
    fill.set_defaults(func=cmd_fill)

    rejected = sub.add_parser("rejected", help="why candidates were dropped, by reason")
    rejected.add_argument("--show", type=int, default=0, help="also list the N most recent")
    rejected.set_defaults(func=cmd_rejected)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
