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
from dataclasses import asdict, dataclass, field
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
# Used for anything config.toml leaves out. The README's "More settings" explains them.
DEFAULTS = {
    "google": {
        "gmail_query": "from:scholaralerts-noreply@google.com",  # "after:" (last run time) is added
        "credentials_file": "credentials.json",
        "token_file": "token.json",
    },
    "digest": {
        "day": "monday",
        "output_dir": "~/Scholar Digests",
        "max_papers": 45,                 # free NotebookLM allows 50 sources per notebook (1 is the index)
        "skip_seen": True,
        "first_run_days": 7,
        "min_words_for_web_source": 250,  # thinner pages (paywalls) fall back to the alert's abstract
        "other_group": "Other",
        "min_papers_per_episode": 3,
        "max_wait_days": 21,
    },
    "drive": {"upload": True, "folder_name": "Scholar Digests"},
    "notebooklm": {"profile": "", "keep_notebooks": 4, "audio_timeout_minutes": 30},
    "audio": {
        "format": "deep_dive",
        "length": "long",
        "language": "en",
        "research_interests": "",
        "instructions": """\
This is a weekly research digest for a researcher who follows these Google Scholar alerts.
Open with a 30-second overview of this week's main themes.
Then cover the most important papers, grouped by theme. For each one, name the paper and
its first author, and explain the question, the approach, the key result and why it matters.
Say clearly when only the abstract was available.
Close with three takeaways and the two or three papers most worth reading in full.
""",
    },
}


def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"Config not found: {path}\nCopy config.example.toml to config.toml and edit it.")
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"There's a typo in {path.name}: {e}\nCheck for a missing quote mark, bracket or comma there.")
    for section, defaults in DEFAULTS.items():
        cfg[section] = {**defaults, **cfg.get(section, {})}
    return cfg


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


def upload_to_drive(creds, folder_name: str, files: list[Path]) -> None:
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
    for f in files:
        media = MediaFileUpload(str(f), resumable=True)
        svc.files().create(body={"name": f.name, "parents": [folder_id]}, media_body=media, fields="id").execute()
        log.info("Uploaded to Drive/%s: %s", folder_name, f.name)


# --------------------------------------------------------------------------- #
# Topic groups: one notebook + one episode per group
# --------------------------------------------------------------------------- #
AUDIO_KEYS = ("format", "length", "language", "research_interests", "instructions")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def parse_days(value, where: str) -> list[str]:
    out = []
    for v in ([value] if isinstance(value, str) else list(value)):
        d = str(v).strip().lower()
        hits = [x for x in DAYS if len(d) >= 3 and x.startswith(d)]
        if len(hits) != 1:
            sys.exit(f"config.toml, {where}: {v!r} isn't a day of the week (write e.g. \"monday\").")
        out.append(hits[0])
    return out


@dataclass
class Group:
    name: str                          # "" = the single digest you get with no [[group]] in config.toml
    patterns: list[str]                # lower-case pieces of alert names
    audio: dict                        # [audio] settings with this group's overrides
    catch_all: bool = False            # takes papers that no other group matched (alerts = ["all"], or "Other")
    only: bool = False                 # the single podcast: nothing else to split papers with
    days: list[str] = field(default_factory=lambda: ["monday"])  # which weekdays its episode is made
    papers: list[Paper] = field(default_factory=list)
    dropped: list[Paper] = field(default_factory=list)
    ready: bool = True                 # False: too few papers this week, wait for more

    def matches(self, p: Paper) -> bool:
        return any(pat in a.lower() for a in p.alerts for pat in self.patterns)

    @property
    def suffix(self) -> str:
        return f" · {self.name}" if self.name else ""


def load_groups(cfg: dict) -> list[Group]:
    default_days = parse_days(cfg["digest"].get("day", "monday"), "digest.day")
    groups: list[Group] = []
    for g in cfg.get("group", []):
        name = str(g.get("name", "")).strip()
        if not name:
            sys.exit("Every [[group]] in config.toml needs a name.")
        if any(x.name.lower() == name.lower() for x in groups):
            sys.exit(f"Two groups in config.toml are both called {name!r}.")
        alerts = g.get("alerts", [])
        alerts = [alerts] if isinstance(alerts, str) else alerts
        patterns = [str(s).strip().lower() for s in alerts if str(s).strip()]
        if not patterns:
            sys.exit(f"Group {name!r} in config.toml has no alerts listed. For all of them, write alerts = [\"all\"].")
        everything = "all" in patterns
        if everything and any(x.catch_all for x in groups):
            sys.exit("Only one group in config.toml can have alerts = [\"all\"].")
        audio = {**cfg["audio"], **{k: g[k] for k in AUDIO_KEYS if k in g}}
        days = parse_days(g["day"], f"group {name!r}") if "day" in g else default_days
        groups.append(Group(name, [] if everything else patterns, audio, catch_all=everything, days=days))
    if not groups:  # no groups configured: one digest with everything, as before
        return [Group("", [], dict(cfg["audio"]), catch_all=True, only=True, days=default_days)]
    other = str(cfg["digest"].get("other_group", "Other")).strip()
    if other and not any(x.catch_all or x.name.lower() == other.lower() for x in groups):
        groups.append(Group(other, [], dict(cfg["audio"]), catch_all=True, days=default_days))
    groups[0].only = len(groups) == 1
    return groups


def select_groups(groups: list[Group], wanted: list[str], today: str) -> list[Group]:
    """--group names (or "all"), otherwise the groups scheduled for today."""
    if not wanted:
        return [g for g in groups if today in g.days]
    if any(w.lower() == "all" for w in wanted):
        return groups
    by_name = {g.name.lower(): g for g in groups if g.name}
    missing = [w for w in wanted if w.lower() not in by_name]
    if missing:
        names = ", ".join(g.name for g in groups if g.name) or "none: config.toml has no [[group]]"
        sys.exit(f"No group called {missing[0]!r}. Groups: {names}. Use --group all for everything.")
    return [by_name[w.lower()] for w in wanted]


def schedule_text(groups: list[Group]) -> str:
    return "; ".join(f"{g.name or 'digest'}: {', '.join(d.title() for d in g.days)}" for g in groups)


def pick_group(groups: list[Group], p: Paper) -> Group | None:
    """The ONE group a paper belongs to, so no paper is in two episodes: the group that matched
    most of its alerts; on a tie, the one listed first in config.toml. No match: the catch-all."""
    best, best_hits = None, 0
    for g in groups:
        if g.catch_all:
            continue
        hits = sum(any(pat in a.lower() for pat in g.patterns) for a in p.alerts)
        if hits > best_hits:
            best, best_hits = g, hits
    return best or next((g for g in groups if g.catch_all), None)


def assign_papers(groups: list[Group], papers: list[Paper]) -> list[Paper]:
    """Put each paper in exactly one group. Returns papers no group took."""
    left_out: list[Paper] = []
    for p in papers:
        if g := pick_group(groups, p):
            g.papers.append(p)
        else:
            left_out.append(p)
    return left_out


def safe_filename(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "-", s).strip()


# --------------------------------------------------------------------------- #
# NotebookLM
# --------------------------------------------------------------------------- #
NOTEBOOK_RE = re.compile(rf"^{re.escape(NOTEBOOK_PREFIX)} \d{{4}}-\d{{2}}-\d{{2}}(?: · (.+))?$")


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


def build_instructions(g: Group) -> str:
    a = g.audio
    text = a["instructions"].strip()
    if g.only:
        pass  # one podcast: there are no other topics to mention
    elif not g.catch_all:
        text += (f"\n\nThis episode covers only the listener's \"{g.name}\" topic. "
                 "Other topics get their own episodes, so don't mention them.")
    else:
        text += ("\n\nThis episode collects the papers that didn't fit the listener's other topics, "
                 "so expect a mix. Group them by theme as best you can.")
    if a.get("research_interests"):
        text += f"\n\nThe listener's research interests: {a['research_interests'].strip()}"
    multi = [p.title for p in g.papers if len(p.alerts) > 1][:5]
    if multi:
        text += "\n\nThese papers matched several alerts, so give them extra attention: " + "; ".join(multi)
    return text


async def make_audio(cfg: dict, g: Group, label: str, out_mp3: Path, sem: asyncio.Semaphore) -> str:
    from notebooklm import AudioFormat, AudioLength, NotebookLMClient, SourceStatus

    a = g.audio
    fmt = AudioFormat[a.get("format", "deep_dive").upper()]
    length = AudioLength[a.get("length", "default").upper()]
    min_words = cfg["digest"].get("min_words_for_web_source", 250)
    tag = g.name or "digest"

    async with NotebookLMClient.from_storage(profile=cfg["notebooklm"].get("profile"), timeout=60) as client:
        nb = await client.notebooks.create(f"{NOTEBOOK_PREFIX} {label}{g.suffix}")
        log.info("[%s] Created notebook %s", tag, nb.id)

        await client.sources.add_text(nb.id, f"Index of this week's papers ({label}{g.suffix})",
                                      index_document(g.papers, f"{label}{g.suffix}"), wait=True)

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
                    log.info("  [%s] url fallback for %r: %s", tag, p.title[:60], e)
                    await client.sources.add_text(nb.id, p.title[:180], p.as_text(), wait=True)
                    p.ingested_as = "abstract only"

        await asyncio.gather(*(add(p) for p in g.papers))

        # drop anything that still ended up in an error state
        for s in await client.sources.list(nb.id):
            if s.status == SourceStatus.ERROR:
                await client.sources.delete(nb.id, s.id)

        log.info("[%s] Generating audio overview (%s, %s, %d papers)...", tag, fmt.name, length.name, len(g.papers))
        status = await client.artifacts.generate_audio(
            nb.id, language=a.get("language", "en"), instructions=build_instructions(g),
            audio_format=fmt, audio_length=length,
        )
        final = await client.artifacts.wait_for_completion(
            nb.id, status.task_id, timeout=cfg["notebooklm"].get("audio_timeout_minutes", 30) * 60,
            max_interval=30,
        )
        if not final.is_complete:
            raise RuntimeError(f"Audio generation did not complete: {final.status} {final.error or ''}")
        await client.artifacts.download_audio(nb.id, str(out_mp3))
        log.info("[%s] Saved %s", tag, out_mp3)

        return nb.id


async def prune_notebooks(cfg: dict) -> None:
    """Keep the newest `keep_notebooks` digest notebooks for each group."""
    from notebooklm import NotebookLMClient

    keep = cfg["notebooklm"].get("keep_notebooks", 4)
    if not keep:
        return
    async with NotebookLMClient.from_storage(profile=cfg["notebooklm"].get("profile"), timeout=60) as client:
        by_group: dict[str, list] = {}
        for n in await client.notebooks.list():
            if m := NOTEBOOK_RE.match(n.title or ""):
                by_group.setdefault(m.group(1) or "", []).append(n)
        for ns in by_group.values():
            ns.sort(key=lambda n: n.created_at or dt.datetime.min, reverse=True)
            for old in ns[keep:]:
                await client.notebooks.delete(old.id)
                log.info("Deleted old notebook %s", old.title)


async def make_all(cfg: dict, jobs: list[tuple[Group, Path]], label: str) -> list:
    """Build every group's episode at the same time. Returns a notebook id or an exception per job."""
    sem = asyncio.Semaphore(4)  # shared, so NotebookLM never sees more than 4 uploads at once
    results = await asyncio.gather(*(make_audio(cfg, g, label, mp3, sem) for g, mp3 in jobs),
                                   return_exceptions=True)
    try:
        await prune_notebooks(cfg)
    except Exception as e:
        log.warning("Could not delete old notebooks: %s", e)
    return results


# --------------------------------------------------------------------------- #
# Output + notifications
# --------------------------------------------------------------------------- #
def write_paper_list(papers: list[Paper], title: str, path: Path, notebook_id: str | None) -> None:
    lines = [f"# {title}", ""]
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


def print_dry_run(groups: list[Group], selected: list[Group], papers: list[Paper], left_out: list[Paper],
                  today: str) -> None:
    grouped = not groups[0].only
    catch = next((g for g in groups if g.catch_all), None)
    alerts = sorted({a for p in papers for a in p.alerts})
    print("Alerts found" + (", and the group each one goes to:" if grouped else ":"))
    for a in alerts:
        if not grouped:
            print(f"  - {a}")
            continue
        gs = [g.name for g in groups if not g.catch_all and any(pat in a.lower() for pat in g.patterns)]
        print(f"  - {a}  ->  {', '.join(gs) if gs else catch.name if catch else '(no group: left out)'}")
    print(f"\nSchedule (today is {today.title()}): {schedule_text(groups)}")
    for g in selected:
        if not g.papers:
            print(f"\n== {g.name or 'Digest'} ({', '.join(d.title() for d in g.days)}): no new papers")
            continue
        status = "" if g.ready else "  [waiting: too few papers, carried over to its next episode]"
        print(f"\n== {g.name or 'Digest'} ({', '.join(d.title() for d in g.days)}): {len(g.papers)} papers{status}")
        for i, p in enumerate(g.papers, 1):
            print(f"{i:2}. {p.title}\n    {p.byline}\n    {p.url}\n    alerts: {p.alerts}")
        if g.dropped:
            print(f"    ({len(g.dropped)} more over the cap left out)")
    if left_out:
        print(f"\n{len(left_out)} papers matched no group and are left out (other_group is off).")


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
    ap.add_argument("--group", action="append", metavar="NAME",
                    help="make this group's episode whatever the day (repeat, or comma-separate; 'all' = every "
                         "group). Default: the groups scheduled for today")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE)])
    cfg = load_config(Path(args.config))
    groups = load_groups(cfg)
    state = load_state()
    state.setdefault("groups", {})     # per group: {"last_run_epoch": ...}
    state.setdefault("pending", {})    # per group: papers held back from a quiet week
    out_dir = Path(args.output_dir or cfg["digest"]["output_dir"]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    today = dt.date.today()
    label = today.isoformat()
    today_name = DAYS[today.weekday()]

    if args.setup:
        google_creds(cfg, interactive=True)
        print("Google sign-in OK (token.json saved).")
        print("Now make sure NotebookLM is signed in:  notebooklm login   then   notebooklm auth check")
        return

    wanted = [x.strip() for a in args.group or [] for x in a.split(",") if x.strip()]
    # a dry run shows every group unless you name some
    selected = select_groups(groups, wanted or (["all"] if args.dry_run else []), today_name)
    if not selected:
        log.info("No episodes scheduled for %s. Schedule: %s", today_name.title(), schedule_text(groups))
        return

    def last_run(g: Group):
        r = state["groups"].get(g.name, {}).get("last_run_epoch")
        return r if r or g.name else state.get("last_run_epoch")  # older state.json files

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
                first = time.time() - cfg["digest"].get("first_run_days", 7) * 86400
                since = min(last_run(g) or first for g in selected)
            query = f'{cfg["google"]["gmail_query"]} after:{int(since)}'
            papers = fetch_from_gmail(creds, query)

        # papers held back from quiet weeks come first, so they aren't pushed out by the cap
        held = [Paper(**v["paper"]) for g in selected for v in state["pending"].get(g.name, {}).values()]
        papers = merge_papers(held + papers)

        # ---- 2. split into groups -------------------------------------------
        left_out = assign_papers(groups, papers)
        skip_seen = cfg["digest"].get("skip_seen", True) and not args.include_seen
        cap = cfg["digest"].get("max_papers", 45)
        min_papers = cfg["digest"].get("min_papers_per_episode", 3) if not groups[0].only else 1
        max_wait = cfg["digest"].get("max_wait_days", 21) * 86400
        now = int(time.time())
        for g in selected:
            if skip_seen:
                g.papers = [p for p in g.papers if p.key not in state["seen"]]
            g.dropped, g.papers = g.papers[cap:], g.papers[:cap]
            gp = state["pending"].get(g.name, {})
            oldest = min((gp.get(p.key, {}).get("since", now) for p in g.papers), default=now)
            g.ready = bool(g.papers) and (len(g.papers) >= min_papers or now - oldest >= max_wait)
            log.info("%s: %d new papers%s%s", g.name or "Digest", len(g.papers),
                     f" ({len(g.dropped)} over the cap of {cap} left out)" if g.dropped else "",
                     "" if g.ready or not g.papers else f", fewer than {min_papers}: waiting for its next episode")

        if args.dry_run:
            print_dry_run(groups, selected, papers, left_out, today_name)
            return

        # ---- 3. NotebookLM: one episode per group, built in parallel ----------
        jobs: list[tuple[Group, Path]] = []
        for g in selected:
            if g.ready:
                stem = safe_filename(f"Scholar Digest {label}{' - ' + g.name if g.name else ''}")
                jobs.append((g, out_dir / f"{stem}.mp3"))
        results = asyncio.run(make_all(cfg, jobs, label)) if jobs else []

        done: list[tuple[Group, Path, Path]] = []
        failed: list[tuple[Group, BaseException]] = []
        for (g, mp3), res in zip(jobs, results):
            if isinstance(res, BaseException):
                log.error("Episode for %s failed: %s: %s", g.name or "the digest", type(res).__name__, res,
                          exc_info=res)
                failed.append((g, res))
                continue
            md = mp3.with_name(f"{mp3.stem} papers.md")
            write_paper_list(g.papers + g.dropped, f"Scholar Digest {label}{g.suffix}", md, res)
            done.append((g, mp3, md))

        # ---- 4. Drive --------------------------------------------------------
        if done and cfg.get("drive", {}).get("upload") and creds is not None:
            upload_to_drive(creds, cfg["drive"].get("folder_name", "Scholar Digests"),
                            [f for _, mp3, md in done for f in (mp3, md)])

        # ---- 5. remember what we did, group by group -------------------------
        # a failed group keeps its old state, so its next run looks at the same emails again
        failed_names = {g.name for g, _ in failed}
        for g in selected:
            if g.name in failed_names:
                continue
            if g.ready:  # episode made
                for p in g.papers:
                    state["seen"][p.key] = now
                state["pending"].pop(g.name, None)
            elif g.papers:  # quiet week: hold the papers for this group's next episode
                old = state["pending"].get(g.name, {})
                state["pending"][g.name] = {p.key: {"since": old.get(p.key, {}).get("since", now),
                                                    "paper": {**asdict(p), "ingested_as": ""}} for p in g.papers}
            else:
                state["pending"].pop(g.name, None)
            state["groups"][g.name] = {"last_run_epoch": now}
        save_state(state)

        if not jobs:
            log.info("No episode today%s.", " (papers carried over)" if any(g.papers for g in selected) else "")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the GitHub run page
            with open(summary, "a", encoding="utf-8") as f:
                for _, _, md in done:
                    f.write(md.read_text(encoding="utf-8") + "\n\n")
        if failed:
            names = ", ".join(g.name or "digest" for g, _ in failed)
            raise RuntimeError(f"{len(failed)} of {len(jobs)} episodes failed ({names}): {failed[0][1]}") \
                from failed[0][1]
        (out_dir / "NEEDS_ATTENTION.txt").unlink(missing_ok=True)
        if done:
            notify("Scholar Digest ready", f"{len(done)} episode(s) · {sum(len(g.papers) for g, _, _ in done)} papers")

    except Exception as e:
        log.exception("Digest failed")
        hint = ""
        name = type(e).__name__
        msg = f"{e} {e.__cause__ or ''}".lower()
        if "Auth" in name or "Auth" in type(e.__cause__).__name__ or "sign-in" in msg or "login" in msg:
            hint = "\nFix: open a terminal in the scholar-digest folder and run `notebooklm login` (or `python scholar_digest.py --setup` for Gmail)."
        (out_dir / "NEEDS_ATTENTION.txt").write_text(
            f"Scholar Digest failed on {label}: {name}: {e}{hint}\nFull log: {LOG_FILE}\n")
        notify("Scholar Digest failed", f"{name}: {str(e)[:120]}")
        sys.exit(1)


if __name__ == "__main__":
    main()
