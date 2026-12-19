# The morning edition

The workflow runs itself at **06:00 IST** every day, builds the paper, and publishes
it as a **GitHub release** — one per day, downloadable from the Releases page on any
device, with no email and no third-party credentials.

## Where to find it

**https://github.com/omprakashbarik06-prog/the-news/releases**

Each release is tagged **`The-News-DD-MM-YY`** and carries the PDF of the same name —
`The-News-19-12-26.pdf` for 19 December 2026. Tap it on a phone and it opens in the
PDF viewer.

**The last 90 days are kept.** A cleanup step runs after every publish and retires
anything older, tag included, so the releases page is a rolling three-month archive
rather than an ever-growing pile.

**Each PDF is about 5 MB, not 20.** Photographs are resampled to the resolution they
are actually printed at — 300 dpi at the size they appear — and embedded as JPEG at
quality 82, which is the point where artefacts stop being visible on newsprint. The
same edition that weighed 21.8 MB with losslessly embedded images weighs 5.3 MB this
way, at no visible cost. Ninety days is therefore roughly 450 MB of release assets.

No secrets are needed. The workflow uses the repository's own `GITHUB_TOKEN`, and
`permissions: contents: write` — already set.

## What each run does

```
06:00 IST  (cron 30 0 * * *, UTC)
  ingest 24h across every enabled source   ← yesterday 06:00 to today 06:00
  media backfill                            ← pictures for anything new
  cluster 24h, --until now
  enrich → editorial → copy desk
  layout → autofit → render → measure → gate
  create release The-News-DD-MM-YY with The-News-DD-MM-YY.pdf
  retire any release older than 90 days
```

## Page fill is measured and kept

`paperd fill` reads the finished PDF and measures, for every column of every page, how
far down the page the type actually runs. Ink depth lies — a page can reach the bottom
margin with half of it white, which is what the early editions looked like — so this
measures the thing the reader sees.

The numbers are **recorded in the database**, one row per page per edition, and the
database is cached between runs. So every edition leaves a record, and the question
"is the paper getting emptier?" has an answer instead of a memory:

```
$ paperd fill --pdf data/edition.pdf
fill: 20 pages, mean 92.5%, worst page 73.5%, 0 empty column(s)
  recorded 20 page(s) for 2026-12-19
  recent editions:
    2026-12-19  mean  92.5%  worst  73.5%  20 pages  <-- below target
    2026-12-18  mean  91.2%  worst  70.1%  21 pages  <-- below target
  FAIL mean fill 92.5% is below 95.0%
```

The target band is **95–98.5%**, with no single page under **85%**. Below the band the
page has a hole; above it the page reads as crammed. The command exits non-zero when
the edition is outside the band, so the workflow fails on it rather than publishing a
half-empty paper.

## Things worth knowing

- **The window is exactly 24 hours.** One value — `EXPORT_WINDOW: 24h` — drives
  ingest, cluster and export, so the paper can never be built from a span the fetch
  did not cover. It is a *relative* window on purpose: if GitHub starts the run late,
  a relative window leaves no gap, while two fixed timestamps would drop the minutes
  between them.
- **Scheduled runs can be late.** GitHub delays cron by up to ~15 minutes at busy
  times; expect 06:00–06:15.
- **Only the default branch runs on a schedule.**
- **GitHub disables schedules after 60 days of repository inactivity.** Any commit
  re-enables it; if releases stop appearing, check that first.
- **A re-run on the same day replaces the file** rather than failing on a duplicate
  tag (`gh release upload --clobber`).
- **Dates are computed in UTC.** The run starts at 00:30 UTC, which is 06:00 IST on
  the same calendar day, so the UTC date and the IST date agree — no off-by-one on
  the file name.
- **The database is cached between runs**, so each morning only the new day is
  fetched. Stories already covered yesterday return as `repeat` and are filtered out
  unless they are a genuine follow-up.

## Optional: also push to Google Drive and email a link

`scripts/publish.py` still does that, if you ever want it back. It needs five
repository secrets (`GDRIVE_SERVICE_ACCOUNT_JSON`, `GDRIVE_FOLDER_ID`, `GMAIL_USER`,
`GMAIL_APP_PASSWORD`, `MAIL_TO`), a Drive folder shared with the service account's
`client_email`, and a Gmail app password. Add one step calling
`python scripts/publish.py` and install `.[publish]`.
