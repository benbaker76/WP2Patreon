# WP2Patreon

Mirror posts from a WordPress site to a Patreon page, **backdated to match the
originals** — with their images and YouTube videos. Built to migrate a blog's
back-catalogue onto Patreon so the feed reads in the right chronological order.

It works in two phases:

1. **Fetch** — read every post from WordPress over the official REST API,
   convert it to Markdown, download embedded images, and capture YouTube embeds.
   Everything is stored locally under `data/`.
2. **Post** — publish each stored post to Patreon. Patreon has **no public write
   API**, so the poster drives a real logged-in browser via [Playwright]:
   it fills the title and body, uploads images, embeds videos, and sets a
   backdated publish date. A local state file guarantees the same post is never
   published twice.

Multiple sites/accounts are supported via **profiles** (see below).

[Playwright]: https://playwright.dev/python/

---

## Features

- Uses the **official WordPress REST API** (`/wp-json/wp/v2/posts`) — not scraping.
- Optional WordPress **application-password** auth (for drafts/private posts).
- HTML → Markdown, with inline images **downloaded** and YouTube/Vimeo embeds
  captured as clean URLs.
- Patreon posting via browser automation: **image uploads**, **video embeds**,
  and **backdating** (date *and* time).
- **Timezone-correct backdating**, including daylight-saving: the publish time is
  converted into the Patreon account's timezone for the *target date*.
- **Dedup** — a per-profile `state.json` means re-running never double-posts.
- **Resilient batches** — one failed post is logged and skipped; the run
  continues and is fully resumable.
- **Headless by default**; `--headed` to watch.
- **Profiles** — run several sites/accounts side by side, fully isolated.

---

## Requirements

- Python 3.10+
- For the `post` / `login` steps: Playwright's Chromium and a display for the
  one-time login window (on Windows, WSLg provides this automatically).

---

## Setup

```bash
python3 -m venv venv
source venv/bin/activate                 # Windows: venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium     # only needed for post/login

cp .env.example .env                      # then edit WP_BASE_URL etc.
```

---

## Quick start

```bash
# Phase 1 — pull all WordPress posts locally
python main.py fetch
python main.py list                       # what was fetched + Patreon status

# Phase 2 — Patreon
python main.py login                      # one-time: log in by hand, session saved

python main.py post --id 1234 --dry-run   # eyeball one as a DRAFT first
python main.py post --id 1234             # publish it (auto-backdated)
python main.py post --all                 # publish everything not yet posted
```

---

## Commands

All commands accept `--profile NAME` (see [Profiles](#multiple-sites-profiles)).

| Command | What it does |
|---|---|
| `fetch` | Download all published WordPress posts → `data/` (Markdown + media + metadata). Safe to re-run; refreshes existing posts. |
| `list`  | Show stored posts with their Patreon status (`✓` posted / `·` not). |
| `login` | Open a visible browser to log in to Patreon; saves the session for reuse. |
| `post`  | Publish stored post(s) to Patreon, backdated. |

### `post` options

| Flag | Default | Meaning |
|---|---|---|
| `--id <wp_id>` | — | Publish a single post by its WordPress id. |
| `--all` | — | Publish every post not already posted (oldest first). |
| `--dry-run` | off | Build the post but leave it as an **auto-saved draft** (doesn't publish). |
| `--force` | off | Post even if the dedup state says it's already done. |
| `--headed` | off | Show the browser window (default is headless). |
| `--delay N` | `6` | Seconds to wait between posts in a batch. |
| `--profile NAME` | — | Use a named site profile. |

`--id` and `--all` are mutually exclusive.

> **Tip:** always `--dry-run` a new post type first to confirm layout, media and
> date look right in Patreon before publishing for real.

---

## How backdating works

Each stored post keeps the WordPress `date_gmt` (UTC). When posting, the poster:

1. Enables Patreon's **“Set publish date”** toggle.
2. Sets the **date** first, so the picker shows the correct timezone for that date.
3. Reads the picker's **GMT offset** (Patreon uses the *account's* timezone, which
   shifts with daylight saving) and converts the UTC time into it — re-adjusting
   the date if the conversion crosses midnight.
4. Fills the converted date and time.

The result: posts appear in the Patreon feed at their original moment in time.

---

## Multiple sites (profiles)

Each site/Patreon account is a **profile** with its own data dir and session:

| | env file | data dir | Patreon session |
|---|---|---|---|
| default | `.env` | `data/` | `patreon_state.json` |
| `--profile NAME` | `.env.NAME` | `data/NAME/` | `patreon_state_NAME.json` |

Set up a new site by creating `.env.NAME` (copy `.env.example`, set `WP_BASE_URL`),
then pass `--profile NAME` to any command:

```bash
python main.py fetch  --profile baker76
python main.py login  --profile baker76      # logs into THAT Patreon account
python main.py post   --profile baker76 --id <wp_id> --dry-run
python main.py post   --profile baker76 --all
```

Profiles are fully isolated — different sites never clobber each other's posts or
sessions.

---

## Configuration (`.env`)

| Variable | Required | Notes |
|---|---|---|
| `WP_BASE_URL` | yes | e.g. `https://www.example.com` |
| `WP_USERNAME` | no | WordPress user, for application-password auth |
| `WP_APP_PASSWORD` | no | Application password (paste with spaces as shown) |
| `DATA_DIR` | no | Overrides the default data dir for the profile |
| `PATREON_STATE_FILE` | no | Overrides the default session file for the profile |
| `PATREON_NEW_POST_URL` | no | New-post editor URL (default `https://www.patreon.com/posts/new`) |

**WordPress auth is optional** — anonymous access is enough to read *published*
posts. To read drafts/private posts or avoid rate limits, create an Application
Password in WordPress (`Users → Profile → Application Passwords`).

---

## Storage layout

```
data/                                 # (or data/<profile>/ for a named profile)
  state.json                          # { "posted": { "<wp_id>": {...} } }  ← dedup
  posts/
    <wp_id>-<slug>/
      meta.json                       # Patreon-ready metadata (images, youtube, date)
      post.md                         # markdown with frontmatter
      content.html                    # original rendered HTML
      media/                          # downloaded images
```

---

## Project structure

```
main.py                       # entry point
wp2patreon/
  config.py                   # profiles + .env loading
  wordpress.py                # WP REST API client
  content.py                  # HTML → Markdown, media + embed extraction
  fetch.py                    # fetch → local storage orchestration
  storage.py                  # data/ layout + dedup state
  patreon_poster.py           # Playwright browser automation
  cli.py                      # argument parsing + commands
```

---

## The Patreon part is fragile by nature

There's no official Patreon write API, so the poster automates the editor UI, and
Patreon changes that UI from time to time. To make maintenance easy:

- All locator strings live in **one place** — the `SEL` dict at the top of
  `wp2patreon/patreon_poster.py`. If a step breaks, update the relevant entry.
- On any failure (and after key steps) the poster saves a `patreon-*.png`
  screenshot next to your session file so you can see what the page looked like.
- Run with `--headed` to watch the automation and pinpoint what changed.

---

## Troubleshooting

- **“Could not find any locator for 'X'.”** — Patreon's editor changed. Open the
  matching `patreon-*.png` screenshot, find the new element, and update `SEL['X']`.
- **“Session looks expired / login page.”** — re-run `python main.py login`
  (`--profile NAME` if applicable).
- **A post failed mid-batch.** — it's logged with its `wp_id` and skipped; just
  re-run the same `post --all` command and dedup retries only the failures.
- **Member notifications.** — publishing a post notifies your patrons. A large
  backfill means many notifications; pace it with smaller batches if needed.

---

## Limitations

- Patreon has no official write API; posting depends on the current editor UI.
- Inline-image *placement* is approximate — images are uploaded and videos
  embedded, but exact in-body positioning from the original HTML isn't preserved.
- Only image binaries are downloaded from their URLs (there's no API for file
  bytes); all post data itself comes from the REST API.
