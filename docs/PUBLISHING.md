# The morning edition

The workflow runs itself at **06:00 IST** every day, builds the paper, and publishes
it as a **GitHub release** — one per day, downloadable from the Releases page on any
device, with no email and no third-party credentials.

## Where to find it

**https://github.com/omprakashbarik06-prog/the-news/releases**

Each release is tagged `edition-YYYY-MM-DD` and carries `edition.pdf`. Tap it on a
phone and it opens in the PDF viewer. Every day's paper stays there, so the releases
page becomes the archive.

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
  create the release with edition.pdf
```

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
- **The database is cached between runs**, so each morning only the new day is
  fetched. Stories already covered yesterday return as `repeat` and are filtered out
  unless they are a genuine follow-up.

## Optional: also push to Google Drive and email a link

`scripts/publish.py` still does that, if you ever want it back. It needs five
repository secrets (`GDRIVE_SERVICE_ACCOUNT_JSON`, `GDRIVE_FOLDER_ID`, `GMAIL_USER`,
`GMAIL_APP_PASSWORD`, `MAIL_TO`), a Drive folder shared with the service account's
`client_email`, and a Gmail app password. Add one step calling
`python scripts/publish.py` and install `.[publish]`.
