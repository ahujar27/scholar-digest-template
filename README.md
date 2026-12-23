# Scholar Digest 🎧

**Your Google Scholar alerts, turned into a weekly podcast.**

Every Monday it collects the past week's Google Scholar alert emails and removes duplicates and papers you've
already heard about. It loads the papers into a NotebookLM notebook and has NotebookLM's Audio Overview hosts talk
you through them. The MP3 and a linked list of the papers land in Google Drive, and you can chat with that
week's papers in NotebookLM.

It runs free on GitHub Actions, so your computer doesn't need to be on.

> ### ⚠️ Read this first
> - **This is not an official Google tool.** Personal NotebookLM has no public API. Scholar Digest uses the
>   community library [`notebooklm-py`](https://github.com/teng-lin/notebooklm-py), which Google doesn't support.
>   Automating NotebookLM this way may go against Google's Terms of Service, and it can stop working whenever
>   Google changes NotebookLM. Use it at your own risk.
> - **Use a separate Google account for it.** Running without a browser takes a long-lived login token that gives
>   full access to the account it belongs to. Setup has you create a fresh Gmail account just for this, so your
>   real account is never exposed. Please don't skip that step.
> - **Nothing is shared between users.** Your copy runs in your own GitHub account with your own sign-ins. Whoever
>   gave you this link can't see your email, papers or audio.

---

## Quick start (about 30 minutes, once)

### You'll need
- A **GitHub account** (free), to run the weekly job
- A **Google account** for the Google Cloud step (free, no billing needed)
- A computer for the one-time setup: Mac, Windows or Linux, with **Python 3.11+**
- Recommended: **[Claude Code](https://claude.com/claude-code)**, which can do most of the setup for you

### 1. Make your own private copy
At the top of this page, click **Use this template → Create a new repository**. Name it `scholar-digest`, choose
**Private**, and click *Create repository*.

### 2. Download your copy
On *your* new repo's page: **Code → Download ZIP** and unzip it. If you use git:
`git clone https://github.com/YOUR-USERNAME/scholar-digest`.

### 3. Set it up

**With Claude Code (easiest):** open the folder in Claude Code and say:

> Set this up following CLAUDE.md.

It installs everything, asks a few questions (your research interests, the podcast style), and tells
you when to click through things in your browser. You'll do the browser parts yourself: creating the new Gmail,
the Google Cloud step and the sign-ins. Claude Code never needs your passwords.

**By hand:** follow **[CLOUD.md](CLOUD.md)** step by step.

### 4. Done
Each week, a new episode lands in the **Scholar Digests** folder in the digest account's Google Drive. Sign in to that
account to listen, or to chat with the week's papers in NotebookLM.
If a run ever fails, GitHub emails you, and CLOUD.md explains the usual fixes.

---

## Customising
Everything is in `config.toml`. It starts with just the settings most people change; add any other setting below to it
under its section heading, e.g. `max_papers` under `[digest]`:

| Setting | What it does |
|---|---|
| `audio.format` | `deep_dive` (default), `brief`, `critique` or `debate` |
| `audio.length` | `short`, `default` or `long` |
| `audio.research_interests` | A sentence about your work, so the hosts emphasise what's relevant to you |
| `audio.instructions` | What the hosts should cover and how |
| `digest.max_papers` | At most 45. Free NotebookLM allows 50 sources per notebook. Papers matching several of your alerts are kept first |
| `notebooklm.keep_notebooks` | How many weekly notebooks to keep for chatting. Older ones are deleted |

### More settings
You don't need these. To change one, add it to `config.toml` under its section heading, adding the heading too if it
isn't there yet. Put them **above** any `[[group]]`.

| Section | Setting | Default | What it does |
|---|---|---|---|
| `[audio]` | `language` | `"en"` | Language of the podcast |
| `[digest]` | `output_dir` | `"~/Scholar Digests"` | Where files are saved when you run it on your own computer |
| `[digest]` | `skip_seen` | `true` | Skip papers that were in an earlier episode |
| `[digest]` | `first_run_days` | `7` | How far back the very first run looks |
| `[digest]` | `min_words_for_web_source` | `250` | Shorter web pages (paywalls) are replaced by the alert's abstract |
| `[google]` | `gmail_query` | `"from:scholaralerts-noreply@google.com"` | Which emails count as alerts |
| `[drive]` | `upload` | `true` | Save episodes to Google Drive |
| `[drive]` | `folder_name` | `"Scholar Digests"` | Name of the Drive folder |
| `[notebooklm]` | `audio_timeout_minutes` | `30` | How long to wait for the audio |

### Episode length and what the hosts focus on
These are the same controls NotebookLM gives you when you customise an Audio Overview by hand.

- **Length:** `audio.length` takes `short`, `default` or `long`, the same three choices NotebookLM offers. You
  can't set an exact number of minutes, and the real length also depends on how many papers came in that week.
- **Focus:** `audio.research_interests` and `audio.instructions` are sent to NotebookLM together as the
  episode's custom instructions. Use `research_interests` for a sentence or two about your work. Rewrite
  `instructions` to change what the hosts cover and how: skip review papers, spend most of the time on the top
  three papers, aim for about 15 minutes, and so on. NotebookLM treats a time you ask for as a guide, not a limit.
- **Style:** `audio.format` picks the kind of episode: `deep_dive` (a two-host conversation), `brief`,
  `critique` or `debate`.

For example:

```toml
[audio]
format = "deep_dive"
length = "default"
research_interests = "I work on machine learning for protein structure. Emphasise methods papers and anything on AlphaFold-style models."
instructions = """
Open with a one-minute overview of this week's themes.
Spend most of the episode on the three papers most relevant to my research interests, and explain each one's
question, approach, key result and why it matters.
Mention the rest briefly, grouped by theme. Skip review articles.
Close with the two papers most worth reading in full.
"""
```

If you set up with Claude Code, it asks for your research interests, format and length during setup. To change
them later, edit `config.toml` in your copy and commit the change. The next weekly run uses the new settings.

### Separate episodes for separate interests
If you follow topics that don't belong in one podcast, put your alerts into **topic groups**. Each group gets its
own NotebookLM notebook, its own episode and its own paper list, for example
`Scholar Digest 2026-12-28 - Protein ML.mp3` and `Scholar Digest 2026-12-28 - Climate policy.mp3`. Add the groups
at the **end** of `config.toml`:

```toml
[[group]]
name = "Protein ML"
alerts = ["protein folding", "AlphaFold"]     # pieces of your alert names, upper/lower case ignored
day = "monday"
research_interests = "I build ML models for protein structure."
length = "long"

[[group]]
name = "Climate policy"
alerts = ["carbon pricing", "emissions trading"]
day = "wednesday"
format = "brief"
length = "short"
```

- **Matching:** an alert's name is the subject line of its email, e.g. *"protein folding" - new results*. Run
  `python scholar_digest.py --dry-run --days 14` to list your alerts and see which group each one goes to.
- **One episode per paper:** a paper is never in two episodes. If its alerts match several groups, it goes to the
  group that matched more of them, or on a tie to the group listed first, so list your main interests first. Once a
  paper has been in any episode, it never comes back in another.
- **Days:** `day` sets which weekday a group's episode is made: `"tuesday"`, or `["monday", "thursday"]` for twice a
  week. Groups without one use `digest.day` (default `"monday"`). Free NotebookLM allows only a few audio generations
  a day, so spread the groups over different days.
- **Per-group settings:** any `[audio]` setting (`format`, `length`, `language`, `research_interests`,
  `instructions`) can be set inside a group. Anything you leave out comes from `[audio]`. Each group has its own
  limit of `max_papers`.
- **Alerts in no group** go to an extra episode called *Other*, made on `digest.day`. Rename it, or turn it off, with
  `digest.other_group` (`""` leaves those papers out).
- **Quiet weeks:** a group with fewer than `digest.min_papers_per_episode` papers (default 3) skips that episode and
  adds the papers to its next one, but never waits longer than `digest.max_wait_days` (default 21).
- **Failures:** episodes due on the same day are built at the same time. If one fails, the others are still
  delivered, and the failed group tries the same papers again on its next run. `notebooklm.keep_notebooks` applies
  to each group separately.
- **Making one now:** on GitHub, *Actions → Weekly Scholar Digest → Run workflow*, and type a group name (or `all`)
  in the *group* box. Locally: `python scholar_digest.py --group "Protein ML"`.

### Schedule
The workflow runs every day at 11:17 UTC and makes only the episodes due that day; on other days it stops within a
minute or two. To change the **day** of an episode, edit `digest.day` or a group's `day` in `config.toml`. To change
the **time**, edit the `cron:` line in `.github/workflows/weekly.yml` (times are UTC, and the weekday is the UTC one).

## How it works
1. Reads your Scholar alert emails (read-only Gmail access) since the last run.
2. Pulls out each paper's title, authors, link and snippet, and merges duplicates across alerts.
3. Creates a NotebookLM notebook. Each paper's web page becomes a source. When the page is paywalled or empty, it
   uses the abstract from the alert instead. An index of the whole week is always added.
4. Generates an Audio Overview, then saves the MP3 and paper list to the digest account's Drive.
5. Remembers which papers it covered, so you never hear the same one twice.

## Running it on your own computer instead
You can skip GitHub and run it on a schedule on your own machine. It then runs only while the computer is on.
See **[LOCAL.md](LOCAL.md)**.

## Troubleshooting
See the *Day to day* section of [CLOUD.md](CLOUD.md). The usual causes are an expired sign-in (redo one command and
re-upload the secrets) or a NotebookLM change that needs a newer `notebooklm-py`.

## Credits and license
Built on [`notebooklm-py`](https://github.com/teng-lin/notebooklm-py) (MIT). Scholar Digest is released under the
[MIT License](LICENSE). It isn't affiliated with or endorsed by Google.
