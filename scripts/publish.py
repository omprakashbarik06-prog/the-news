#!/usr/bin/env python3
"""Publish the edition: upload the PDF to Drive and email the link.

Runs on the GitHub runner after the paper is built. It cannot use the assistant's
Google connection, so it carries its own credentials from repository secrets:

    GDRIVE_SERVICE_ACCOUNT_JSON   the service-account key, as JSON
    GDRIVE_FOLDER_ID              the id of the "Thenews" folder in Drive
    GMAIL_USER                    the Gmail address to send from
    GMAIL_APP_PASSWORD            a 16-character Google app password
    MAIL_TO                       where to send the link

Nothing here is optional: if a secret is missing the script says which one and exits
non-zero, because a silent skip would leave you believing a paper had been published.
"""

from __future__ import annotations

import json
import os
import smtplib
import sys
from datetime import date
from email.message import EmailMessage
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"publish: {name} is not set - add it to the repository secrets")
    return value


def upload(pdf: Path, folder_id: str, credentials_json: str) -> tuple[str, str]:
    """Upload the PDF to Drive and return (file id, web view link)."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    info = json.loads(credentials_json)
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    name = f"the-news-{date.today().isoformat()}.pdf"
    media = MediaFileUpload(str(pdf), mimetype="application/pdf", resumable=True)
    created = drive.files().create(
        body={"name": name, "parents": [folder_id]},
        media_body=media,
        fields="id, webViewLink",
        supportsAllDrives=True,
    ).execute()
    return created["id"], created.get("webViewLink", f"https://drive.google.com/file/d/{created['id']}/view")


def send_link(link: str, pages: int, sender: str, password: str, to: str) -> None:
    message = EmailMessage()
    message["Subject"] = f"THE NEWS - {date.today():%d %B %Y} ({pages} pages)"
    message["From"] = sender
    message["To"] = to
    message.set_content(
        f"Today's edition is ready.\n\n{link}\n\n"
        f"{pages} pages, broadsheet. Tap the link on a phone and open it in your PDF "
        f"viewer, or use Drive's 'Make available offline' to read it without data.\n\n"
        f"The file is in your own Drive and is not publicly shared.\n\n- THE NEWS"
    )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(sender, password)
        smtp.send_message(message)


def main() -> int:
    pdf = Path(os.environ.get("PAPERD_PDF", "data/edition.pdf"))
    if not pdf.exists():
        print(f"publish: no PDF at {pdf} - did the render step run?", file=sys.stderr)
        return 2

    try:
        import pymupdf

        with pymupdf.open(pdf) as doc:
            pages = len(doc)
    except Exception:
        pages = 0

    folder = _env("GDRIVE_FOLDER_ID")
    credentials = _env("GDRIVE_SERVICE_ACCOUNT_JSON")
    sender = _env("GMAIL_USER")
    password = _env("GMAIL_APP_PASSWORD")
    to = _env("MAIL_TO")

    if os.environ.get("PAPERD_PUBLISH_DRY_RUN"):
        print(f"publish: dry run - would upload {pdf} ({pages} pages) to {folder} "
              f"and email {to}")
        return 0

    file_id, link = upload(pdf, folder, credentials)
    print(f"publish: uploaded {file_id}")
    send_link(link, pages, sender, password, to)
    print(f"publish: emailed {to}")
    print(f"publish: link {link}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
