#!/usr/bin/env python3
"""
Scholar Digest: turn a week of Google Scholar alert emails into a NotebookLM
audio overview, saved to a local folder and (optionally) Google Drive.

Usage
  python scholar_digest.py --setup          # one-time: Gmail/Drive sign-in + NotebookLM check
  python scholar_digest.py --dry-run        # fetch + parse alerts, print the paper list, stop
  python scholar_digest.py                  # full weekly run
  python scholar_digest.py --from-eml DIR   # parse saved .eml files instead of Gmail (testing)

Everything configurable lives in config.toml (copy config.example.toml).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import email
import email.policy
import json
import logging
import os
import platform
import re
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"
LOG_FILE = ROOT / "scholar_digest.log"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",  # read the alert emails
    "https://www.googleapis.com/auth/drive.file",      # only files this tool creates
]
NOTEBOOK_PREFIX = "Scholar Digest"

log = logging.getLogger("scholar_digest")


# --------------------------------------------------------------------------- #
# Config and state
# --------------------------------------------------------------------------- #
def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"Config not found: {path}\nCopy config.example.toml to config.toml and edit it.")
    with path.open("rb") as f:
        return tomllib.load(f)


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"last_run_epoch": None, "seen": {}}


def save_state(state: dict) -> None:
    cutoff = time.time() - 180 * 86400  # forget papers seen > 6 months ago
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    STATE_FILE.write_text(json.dumps(state, indent=1))


# --------------------------------------------------------------------------- #
# Paper model + Scholar alert parsing
# --------------------------------------------------------------------------- #
@dataclass
class Paper:
    title: str
    url: str
    byline: str = ""          # "A Author, B Author - Journal, 2026"
    snippet: str = ""
    kind: str = ""            # [PDF], [HTML], [BOOK] ... when Scholar shows one
    alerts: list[str] = field(default_factory=list)
    ingested_as: str = ""     # "web page" | "abstract only" (filled in later)

    @property
    def key(self) -> str:
        return re.sub(r"[^a-z0-9]", "", self.title.lower())[:120]

    def as_text(self) -> str:
        return (
            f"Title: {self.title}\n"
            f"Authors / venue: {self.byline or 'unknown'}\n"
            f"Link: {self.url}\n"
            f"Matched alerts: {', '.join(self.alerts)}\n\n"
            f"Abstract snippet from the Google Scholar alert (full text was not available):\n"
            f"{self.snippet or '(none)'}\n"
        )


def _real_url(href: str) -> str:
    """Unwrap scholar.google.com/scholar_url?url=... and google.com/url?q=... redirects."""
    for _ in range(3):
        q = parse_qs(urlparse(href).query)
        nxt = (q.get("url") or q.get("q") or [None])[0]
        if not nxt or not nxt.startswith("http"):
            break
        href = nxt
    return href


def _normalise_url(url: str) -> str:
    # arXiv PDFs -> abstract page (cleaner for NotebookLM, always reachable)
    m = re.match(r"https?://arxiv\.org/pdf/([^?#]+?)(?:\.pdf)?$", url)
    if m:
        return f"https://arxiv.org/abs/{m.group(1)}"
    return url


def _alert_name(subject: str) -> str:
    s = re.sub(r"\s+", " ", subject or "").strip()
    s = re.sub(r"^(Fwd?|Re):\s*", "", s, flags=re.I)
    return s or "Google Scholar alert"


def parse_alert_html(html_text: str, alert: str) -> list[Paper]:
    soup = BeautifulSoup(html_text, "html.parser")
    anchors = soup.select("a.gse_alrt_title")
    if not anchors:  # fallback for layout changes / forwarded mails
        anchors = [a for a in soup.find_all("a", href=True)
                   if "scholar_url" in a["href"] and a.find_parent("h3")]
    papers: list[Paper] = []
    for a in anchors:
        title = a.get_text(" ", strip=True)
        if not title:
            continue
        h3 = a.find_parent("h3") or a
        kind_tag = h3.find("span")
        kind = kind_tag.get_text(strip=True) if kind_tag and kind_tag is not a else ""
        byline, snippet = "", ""
        for sib in h3.find_next_siblings():
            if sib.name == "h3":
                break
            if sib.name != "div":
                continue
            text = sib.get_text(" ", strip=True)
            if "gse_alrt_sni" in (sib.get("class") or []):
                snippet = text
            elif not byline:
                byline = text
        papers.append(Paper(
            title=title,
            url=_normalise_url(_real_url(a["href"])),
            byline=byline,
            snippet=snippet,
            kind=kind,
            alerts=[alert],
        ))
    return papers


def parse_message(msg: email.message.EmailMessage) -> list[Paper]:
    body = msg.get_body(preferencelist=("html",))
    if body is None:
        return []
    return parse_alert_html(body.get_content(), _alert_name(msg["subject"]))


def merge_papers(papers: list[Paper]) -> list[Paper]:
    """Deduplicate across alerts; a paper hit by several alerts keeps all alert names."""
    merged: dict[str, Paper] = {}
    for p in papers:
        if p.key in merged:
            q = merged[p.key]
            q.alerts += [x for x in p.alerts if x not in q.alerts]
            q.snippet = q.snippet if len(q.snippet) >= len(p.snippet) else p.snippet
        else:
            merged[p.key] = p
    # papers matching more alerts first; otherwise keep email order
    return sorted(merged.values(), key=lambda p: -len(p.alerts))


# --------------------------------------------------------------------------- #
# Google (Gmail + Drive) via OAuth
# --------------------------------------------------------------------------- #
def google_creds(cfg: dict, interactive: bool):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token = ROOT / cfg["google"].get("token_file", "token.json")
    secrets = ROOT / cfg["google"].get("credentials_file", "credentials.json")
    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token.write_text(creds.to_json())
            return creds
        except Exception as e:  # revoked / expired refresh token
            log.warning("Google token refresh failed: %s", e)
    if not interactive:
        raise RuntimeError("Google sign-in needed. Run: python scholar_digest.py --setup")
    if not secrets.exists():
        sys.exit(f"Missing {secrets.name}. See CLOUD.md step 3 (Google Cloud).")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
    creds = flow.run_local_server(port=0)
    token.write_text(creds.to_json())
    return creds


def fetch_from_gmail(creds, query: str) -> list[Paper]:
    from googleapiclient.discovery import build

    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    ids, page = [], None
    while True:
        r = svc.users().messages().list(userId="me", q=query, pageToken=page, maxResults=100).execute()
        ids += [m["id"] for m in r.get("messages", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    log.info("Gmail: %d alert emails match %r", len(ids), query)
    papers: list[Paper] = []
    for mid in ids:
        raw = svc.users().messages().get(userId="me", id=mid, format="raw").execute()["raw"]
        msg = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
        papers += parse_message(msg)
    return papers


def fetch_from_eml(folder: Path) -> list[Paper]:
    papers: list[Paper] = []
    for f in sorted(folder.glob("*.eml")):
        msg = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
        papers += parse_message(msg)
    return papers


def upload_to_drive(creds, folder_name: str, files: list[Path], share_with: str = "") -> None:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    svc = build("drive", "v3", credentials=creds, cache_discovery=False)
    safe = folder_name.replace("\\", "\\\\").replace("'", "\\'")
    q = f"name = '{safe}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    found = svc.files().list(q=q, spaces="drive", fields="files(id)").execute().get("files", [])
    if found:
        folder_id = found[0]["id"]
    else:
        folder_id = svc.files().create(
            body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}, fields="id"
        ).execute()["id"]
        if share_with:  # new folder: share it once with your main account
            svc.permissions().create(
                fileId=folder_id, sendNotificationEmail=False,
                body={"type": "user", "role": "reader", "emailAddress": share_with},
            ).execute()
            log.info("Shared Drive folder %r with %s", folder_name, share_with)
    for f in files:
        media = MediaFileUpload(str(f), resumable=True)
        svc.files().create(body={"name": f.name, "parents": [folder_id]}, media_body=media, fields="id").execute()
        log.info("Uploaded to Drive/%s: %s", folder_name, f.name)


# --------------------------------------------------------------------------- #
# NotebookLM
# --------------------------------------------------------------------------- #
def index_document(papers: list[Paper], label: str) -> str:
    by_alert: dict[str, list[Paper]] = {}
    for p in papers:
        by_alert.setdefault(p.alerts[0], []).append(p)
    lines = [f"Google Scholar alert digest, {label}",
             f"{len(papers)} new papers from {len(by_alert)} alerts.", ""]
    for alert, ps in by_alert.items():
        lines += [f"## Alert: {alert}", ""]
        for p in ps:
            extra = f" (also matched: {', '.join(p.alerts[1:])})" if len(p.alerts) > 1 else ""
            lines += [f"- {p.title}{extra}", f"  {p.byline}", f"  {p.url}", f"  {p.snippet}", ""]
    return "\n".join(lines)


def build_instructions(cfg: dict, papers: list[Paper]) -> str:
    a = cfg["audio"]
    text = a["instructions"].strip()
    if a.get("research_interests"):
        text += f"\n\nThe listener's research interests: {a['research_interests'].strip()}"
    multi = [p.title for p in papers if len(p.alerts) > 1][:5]
    if multi:
        text += "\n\nThese papers matched several alerts, so give them extra attention: " + "; ".join(multi)
    return text


async def make_audio(cfg: dict, papers: list[Paper], label: str, out_mp3: Path) -> str:
    from notebooklm import AudioFormat, AudioLength, NotebookLMClient, SourceStatus

    a = cfg["audio"]
    fmt = AudioFormat[a.get("format", "deep_dive").upper()]
    length = AudioLength[a.get("length", "default").upper()]
    min_words = cfg["digest"].get("min_words_for_web_source", 250)

    async with NotebookLMClient.from_storage(profile=cfg["notebooklm"].get("profile"), timeout=60) as client:
        nb = await client.notebooks.create(f"{NOTEBOOK_PREFIX} {label}")
        log.info("Created notebook %s", nb.id)

        await client.sources.add_text(nb.id, f"Index of this week's papers ({label})",
                                      index_document(papers, label), wait=True)

        sem = asyncio.Semaphore(4)

        async def add(p: Paper):
            async with sem:
                try:
                    s = await client.sources.add_url(nb.id, p.url, wait=True, wait_timeout=180)
                    too_thin = s.word_count is not None and s.word_count < min_words
                    if s.status == SourceStatus.ERROR or too_thin:
                        await client.sources.delete(nb.id, s.id)
                        raise RuntimeError("paywalled or empty page" if too_thin else "source error")
                    p.ingested_as = "web page"
                except Exception as e:
                    log.info("  url fallback for %r: %s", p.title[:60], e)
                    await client.sources.add_text(nb.id, p.title[:180], p.as_text(), wait=True)
                    p.ingested_as = "abstract only"

        await asyncio.gather(*(add(p) for p in papers))

        # drop anything that still ended up in an error state
        for s in await client.sources.list(nb.id):
            if s.status == SourceStatus.ERROR:
                await client.sources.delete(nb.id, s.id)

        log.info("Generating audio overview (%s, %s)...", fmt.name, length.name)
        status = await client.artifacts.generate_audio(
            nb.id, language=a.get("language", "en"), instructions=build_instructions(cfg, papers),
            audio_format=fmt, audio_length=length,
        )
        final = await client.artifacts.wait_for_completion(
            nb.id, status.task_id, timeout=cfg["notebooklm"].get("audio_timeout_minutes", 30) * 60,
            max_interval=30,
        )
        if not final.is_complete:
            raise RuntimeError(f"Audio generation did not complete: {final.status} {final.error or ''}")
        await client.artifacts.download_audio(nb.id, str(out_mp3))
        log.info("Saved %s", out_mp3)

        share_with = cfg.get("share", {}).get("email", "").strip()
        if share_with:
            try:
                await client.sharing.add_user(nb.id, share_with, notify=False)
                log.info("Shared notebook with %s", share_with)
            except Exception as e:  # sharing is a nice-to-have; don't fail the digest
                log.warning("Could not share notebook with %s: %s", share_with, e)

        keep = cfg["notebooklm"].get("keep_notebooks", 4)
        if keep:
            ours = [n for n in await client.notebooks.list() if (n.title or "").startswith(NOTEBOOK_PREFIX)]
            ours.sort(key=lambda n: n.created_at or dt.datetime.min, reverse=True)
            for old in ours[keep:]:
                await client.notebooks.delete(old.id)
                log.info("Deleted old notebook %s", old.title)
        return nb.id


# --------------------------------------------------------------------------- #
# Output + notifications
# --------------------------------------------------------------------------- #
def write_paper_list(papers: list[Paper], label: str, path: Path, notebook_id: str | None) -> None:
    lines = [f"# Scholar Digest {label}", ""]
    if notebook_id:
        lines += [f"NotebookLM notebook: https://notebooklm.google.com/notebook/{notebook_id}", ""]
    for i, p in enumerate(papers, 1):
        lines += [f"{i}. **[{p.title}]({p.url})** {p.kind}".rstrip(),
                  f"   {p.byline}",
                  f"   _Alerts: {', '.join(p.alerts)}{' · ' + p.ingested_as if p.ingested_as else ''}_", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def notify(title: str, message: str) -> None:
    try:
        if platform.system() == "Darwin":
            subprocess.run(["osascript", "-e", f'display notification {json.dumps(message)} '
                                               f'with title {json.dumps(title)}'], check=False)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--setup", action="store_true", help="interactive sign-in for Gmail/Drive")
    ap.add_argument("--dry-run", action="store_true", help="fetch + parse only, no NotebookLM")
    ap.add_argument("--from-eml", metavar="DIR", help="read .eml files instead of Gmail")
    ap.add_argument("--days", type=int, help="look back N days (ignores last-run time)")
    ap.add_argument("--output-dir", help="override digest.output_dir (used on GitHub Actions)")
    ap.add_argument("--include-seen", action="store_true", help="don't skip papers from earlier digests")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE)])
    cfg = load_config(Path(args.config))
    state = load_state()
    out_dir = Path(args.output_dir or cfg["digest"]["output_dir"]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    today = dt.date.today()
    label = today.isoformat()

    if args.setup:
        google_creds(cfg, interactive=True)
        print("Google sign-in OK (token.json saved).")
        print("Now make sure NotebookLM is signed in:  notebooklm login   then   notebooklm auth check")
        return

    try:
        # ---- 1. collect papers ------------------------------------------------
        creds = None
        if args.from_eml:
            papers = fetch_from_eml(Path(args.from_eml))
        else:
            creds = google_creds(cfg, interactive=sys.stdin.isatty())
            if args.days:
                since = time.time() - args.days * 86400
            else:
                since = state["last_run_epoch"] or time.time() - cfg["digest"].get("first_run_days", 7) * 86400
            query = f'{cfg["google"]["gmail_query"]} after:{int(since)}'
            papers = fetch_from_gmail(creds, query)

        papers = merge_papers(papers)
        skip_seen = cfg["digest"].get("skip_seen", True) and not args.include_seen
        if skip_seen:
            papers = [p for p in papers if p.key not in state["seen"]]
        cap = cfg["digest"].get("max_papers", 45)
        dropped = papers[cap:]
        papers = papers[:cap]
        log.info("%d new papers this week%s", len(papers),
                 f" ({len(dropped)} over the cap of {cap} left out)" if dropped else "")

        if args.dry_run:
            for i, p in enumerate(papers, 1):
                print(f"{i:2}. {p.title}\n    {p.byline}\n    {p.url}\n    alerts: {p.alerts}")
            return
        if not papers:
            log.info("Nothing new; no digest this week.")
            state["last_run_epoch"] = int(time.time())
            save_state(state)
            return

        # ---- 2. NotebookLM ---------------------------------------------------
        base = out_dir / f"Scholar Digest {label}"
        mp3, md = base.with_suffix(".mp3"), Path(f"{base} papers.md")
        notebook_id = asyncio.run(make_audio(cfg, papers, label, mp3))
        write_paper_list(papers + dropped, label, md, notebook_id)

        # ---- 3. Drive --------------------------------------------------------
        if cfg.get("drive", {}).get("upload") and creds is not None:
            upload_to_drive(creds, cfg["drive"].get("folder_name", "Scholar Digests"), [mp3, md],
                            share_with=cfg.get("share", {}).get("email", "").strip())

        # ---- 4. remember what we did -----------------------------------------
        now = int(time.time())
        for p in papers:
            state["seen"][p.key] = now
        state["last_run_epoch"] = now
        save_state(state)
        (out_dir / "NEEDS_ATTENTION.txt").unlink(missing_ok=True)
        notify("Scholar Digest ready", f"{len(papers)} papers · {mp3.name}")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the GitHub run page
            with open(summary, "a", encoding="utf-8") as f:
                f.write(md.read_text(encoding="utf-8"))

    except Exception as e:
        log.exception("Digest failed")
        hint = ""
        name = type(e).__name__
        if "Auth" in name or "sign-in" in str(e).lower() or "login" in str(e).lower():
            hint = "\nFix: open a terminal in the scholar-digest folder and run `notebooklm login` (or `python scholar_digest.py --setup` for Gmail)."
        (out_dir / "NEEDS_ATTENTION.txt").write_text(
            f"Scholar Digest failed on {label}: {name}: {e}{hint}\nFull log: {LOG_FILE}\n")
        notify("Scholar Digest failed", f"{name}: {str(e)[:120]}")
        sys.exit(1)


if __name__ == "__main__":
    main()
