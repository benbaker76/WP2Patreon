"""Post to Patreon by driving a real browser with Playwright.

Patreon has no public write API, so we emulate a logged-in browser:

  1. `login()` opens a visible browser once; you log in by hand (handles
     captcha / 2FA). We save the session to a storage-state file.
  2. `PatreonPoster.create_post()` reuses that session to open the post editor,
     fill in the title/body, upload images, paste video URLs, set a backdated
     publish date, and publish.

IMPORTANT — selectors drift. Patreon changes its editor DOM regularly, so the
locator strings in `SEL` below are the single place you'll need to adjust. Run
with `headless=False` (the default for `post`) to watch it work, and check the
`*.png` screenshots written next to the state file when a step can't be found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# A realistic desktop UA + viewport so the editor renders identically whether
# the browser is headed or headless (the Settings panel needs the width).
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_VIEWPORT = {"width": 1440, "height": 900}

# --- Locators (edit these if Patreon's editor changes) ----------------------
SEL = {
    # The title field in the post editor.
    "title": [
        'textarea[aria-label*="title" i]',
        'input[aria-label*="title" i]',
        'textarea[placeholder*="title" i]',
        '[data-tag="post-title-field"] textarea',
    ],
    # The rich-text body (contenteditable).
    "body": [
        'div[role="textbox"]',
        'div[contenteditable="true"]',
        '[data-tag="post-text-editor"] [contenteditable="true"]',
    ],
    # Toolbar button that opens the image file chooser.
    "image_button": [
        'button:has-text("Image")',
        'button:has-text("Photo")',
        '[role="button"]:has-text("Image")',
    ],
    # Hidden <input type=file> fallback for image uploads.
    "image_input": [
        'input[type="file"][accept*="image" i]',
        'input[type="file"]',
    ],
    # Toolbar button for embedding a video by URL.
    "video_button": [
        'button:has-text("Video")',
        '[role="button"]:has-text("Video")',
    ],
    # In the media zone, the link that reveals a paste-a-URL field.
    "embed_url_link": [
        'text="embed URL"',
        'text=/embed\\s*url/i',
        'a:has-text("embed")',
    ],
    "embed_url_input": [
        'input[type="url"]',
        'input[placeholder*="url" i]',
        'input[placeholder*="link" i]',
        'input[placeholder*="paste" i]',
        'input[type="text"]',
    ],
    # The "Set publish date" row in the Settings panel (backdating).
    "set_date_label": [
        'text="Set publish date"',
        'text=/set\\s+publish\\s+date/i',
    ],
    "date_input": [
        'input[type="date"]',
        'input[aria-label*="date" i]',
        'input[placeholder*="date" i]',
    ],
    "time_input": [
        'input[type="time"]',
        'input[aria-label*="time" i]',
        'input[placeholder*="time" i]',
    ],
    # Publish / save buttons.
    "publish_button": [
        '[data-tag="make-a-post-action-publish"]',
        'button:has-text("Publish now")',
        'button:has-text("Publish")',
    ],
    "save_draft_button": [
        'button:has-text("Save draft")',
        'button:has-text("Save")',
    ],
}

PATREON_LOGIN_URL = "https://www.patreon.com/login"


def _import_playwright():
    try:
        from playwright.sync_api import sync_playwright

        return sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is required for Patreon posting.\n"
            "  pip install playwright\n"
            "  python -m playwright install chromium"
        )


@dataclass
class PostPayload:
    title: str
    body_paragraphs: list[str]
    image_paths: list[Path] = field(default_factory=list)
    youtube_urls: list[str] = field(default_factory=list)
    publish_at: datetime | None = None  # tz-aware UTC; None = publish now


def login(state_file: Path) -> None:
    """Open a visible browser for a manual login, then persist the session."""
    sync_playwright = _import_playwright()

    state_file.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(PATREON_LOGIN_URL)
        print(
            "\nA browser window has opened.\n"
            "  1. Log in to Patreon completely (including any 2FA).\n"
            "  2. Make sure you can see your creator home page.\n"
            "  3. Come back here and press Enter to save the session."
        )
        input("Press Enter once you are logged in... ")
        context.storage_state(path=str(state_file))
        browser.close()
    print(f"Saved Patreon session to {state_file}")


class PatreonPoster:
    def __init__(self, state_file: Path, headless: bool = False, slow_mo_ms: int = 150):
        self.state_file = Path(state_file)
        self.headless = headless
        self.slow_mo_ms = slow_mo_ms
        self._pw = None
        self._browser = None
        self._context = None
        self.page = None

    def __enter__(self) -> "PatreonPoster":
        sync_playwright = _import_playwright()

        if not self.state_file.exists():
            raise SystemExit(
                f"No Patreon session at {self.state_file}. Run `python main.py login` first."
            )
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.headless, slow_mo=self.slow_mo_ms
        )
        self._context = self._browser.new_context(
            storage_state=str(self.state_file),
            viewport=_VIEWPORT,
            user_agent=_USER_AGENT,
            locale="en-GB",
        )
        self.page = self._context.new_page()
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._context:
                # Refresh the stored session so it stays valid for next time.
                self._context.storage_state(path=str(self.state_file))
        finally:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()

    # --- helpers -------------------------------------------------------------
    def _candidate(self, selector: str, state: str):
        """Locator for `selector`. For 'visible' state, restrict to visible
        elements so a hidden DOM duplicate never shadows the real control."""
        loc = self.page.locator(selector)
        if state == "visible":
            loc = loc.filter(visible=True)
        return loc.first

    def _first(self, key: str, timeout: int = 8000, state: str = "visible"):
        """Return the first locator from SEL[key] reaching `state`."""
        last_exc = None
        for selector in SEL[key]:
            loc = self._candidate(selector, state)
            try:
                loc.wait_for(state=state, timeout=timeout)
                return loc
            except Exception as exc:  # noqa: BLE001 - try the next candidate
                last_exc = exc
        self._screenshot(f"missing-{key}")
        raise RuntimeError(
            f"Could not find any locator for '{key}'. Tried: {SEL[key]}. "
            f"Update SEL['{key}'] in patreon_poster.py. ({last_exc})"
        )

    def _maybe(self, key: str, timeout: int = 2500, state: str = "visible"):
        """Like _first but returns None instead of raising (optional steps)."""
        for selector in SEL[key]:
            loc = self._candidate(selector, state)
            try:
                loc.wait_for(state=state, timeout=timeout)
                return loc
            except Exception:
                continue
        return None

    def _screenshot(self, name: str) -> None:
        try:
            path = self.state_file.parent / f"patreon-{name}.png"
            self.page.screenshot(path=str(path), full_page=True)
            print(f"    (saved screenshot {path})")
        except Exception:
            pass

    # --- main flow -----------------------------------------------------------
    def create_post(self, payload: PostPayload, new_post_url: str, dry_run: bool = False) -> str:
        page = self.page
        print(f"  opening editor: {new_post_url}")
        page.goto(new_post_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)

        if "login" in page.url:
            self._screenshot("session-expired")
            raise SystemExit("Session looks expired. Re-run `python main.py login`.")

        print("  filling title")
        self._first("title").fill(payload.title)

        print("  filling body")
        body = self._first("body")
        body.click()
        for i, para in enumerate(payload.body_paragraphs):
            if i:
                page.keyboard.press("Enter")
            # insert_text drops the whole paragraph in one event (like a paste);
            # per-char typing timed out on long paragraphs (3000+ chars).
            page.keyboard.insert_text(para)

        for img in payload.image_paths:
            print(f"  uploading image: {img.name}")
            self._upload_image(img)

        for url in payload.youtube_urls:
            print(f"  embedding video: {url}")
            self._embed_video(url)

        if payload.publish_at:
            self._set_publish_date(payload.publish_at)

        if dry_run:
            # Patreon auto-saves drafts continuously ("Saved" indicator); we just
            # wait for that to settle rather than clicking a (nonexistent) button.
            print("  dry run -> leaving as an auto-saved draft (not publishing)")
            page.wait_for_timeout(3000)
            self._screenshot(f"draft-{payload.title[:30].strip().replace(' ', '_')}")
            return page.url

        print("  publishing")
        self._first("publish_button").click()
        page.wait_for_timeout(3000)
        self._confirm_publish()
        ok = self._verify_published()
        self._screenshot(f"published-{payload.title[:30].strip().replace(' ', '_')}")
        if not ok:
            raise RuntimeError(
                "Publish could not be confirmed — the post may still be a draft. "
                "Check the screenshot next to the session file and Patreon."
            )
        print("  published ✓")
        return page.url

    def _confirm_publish(self) -> bool:
        """Click the Publish button in the confirmation modal that appears after
        the first Publish click (e.g. 'Backdate this post?' -> Cancel/Publish)."""
        page = self.page
        for sel in (
            '[role="dialog"] button:has-text("Publish")',
            '[role="alertdialog"] button:has-text("Publish")',
            'button:has-text("Publish now")',
        ):
            btn = page.locator(sel).filter(visible=True).first
            try:
                btn.wait_for(state="visible", timeout=4000)
                btn.click()
                page.wait_for_timeout(4000)
                return True
            except Exception:
                continue
        # Fallback: when the modal is open there are two visible "Publish"
        # buttons; the modal's is the last one in DOM order.
        try:
            pubs = page.locator('button:has-text("Publish")').filter(visible=True)
            if pubs.count() >= 1:
                pubs.last.click()
                page.wait_for_timeout(4000)
                return True
        except Exception:
            pass
        return False

    def _verify_published(self) -> bool:
        """Best-effort check that the post actually went live (so we never mark a
        still-draft post as posted in the dedup state)."""
        page = self.page
        # The confirmation modal should have closed.
        try:
            page.get_by_text(re.compile("backdate this post", re.I)).filter(
                visible=True
            ).first.wait_for(state="hidden", timeout=8000)
        except Exception:
            pass
        # Positive signals that the editor switched to a published post.
        for sel in (
            "text=/your post is published/i",
            "text=/post published/i",
            'button:has-text("Update")',
            'button:has-text("View post")',
            'a:has-text("View post")',
        ):
            try:
                if page.locator(sel).filter(visible=True).first.is_visible(timeout=2000):
                    return True
            except Exception:
                continue
        # If the primary Publish button is still sitting there, it didn't publish.
        try:
            still = page.locator(
                '[data-tag="make-a-post-action-publish"]'
            ).filter(visible=True).first
            if still.is_visible(timeout=1500):
                return False
        except Exception:
            pass
        return True

    def _upload_image(self, img: Path) -> None:
        """Upload an image via the toolbar 'Image' button (file chooser),
        falling back to setting files on the hidden <input type=file>."""
        page = self.page
        btn = self._maybe("image_button", timeout=4000)
        if btn is not None:
            try:
                with page.expect_file_chooser(timeout=8000) as fc:
                    btn.click()
                fc.value.set_input_files(str(img))
                page.wait_for_timeout(4000)
                return
            except Exception:
                pass  # button didn't open a chooser; fall through to hidden input
        # Fallback: the input is hidden, so look it up in the 'attached' state.
        self._first("image_input", timeout=8000, state="attached").set_input_files(str(img))
        page.wait_for_timeout(4000)

    def _embed_video(self, url: str) -> None:
        """Embed a video as the post's main content via:
        Video toolbar button -> "embed URL" -> paste URL -> confirm."""
        page = self.page
        btn = self._maybe("video_button", timeout=4000)
        if btn is not None:
            try:
                btn.click()
                page.wait_for_timeout(1200)
                # The URL form is rendered visibility:hidden until the "embed URL"
                # button is clicked. get_by_role only sees the real (a11y-visible)
                # button, avoiding hidden duplicates.
                try:
                    page.get_by_role(
                        "button", name=re.compile(r"embed\s*url", re.I)
                    ).first.click(timeout=4000)
                except Exception:
                    link = self._maybe("embed_url_link", timeout=3000)
                    if link is not None:
                        link.click()
                page.wait_for_timeout(1200)
                url_field = self._first("embed_url_input", timeout=5000)
                url_field.fill(url)
                page.wait_for_timeout(500)
                url_field.press("Enter")
                # Pressing Enter embeds the video. Only click a confirm button if
                # it lives INSIDE the media dialog — never a global button (the
                # settings panel has an unrelated "Add" for collaborators that
                # would otherwise open the wrong modal).
                for label in ("Embed", "Insert", "Done"):
                    confirm = page.locator(
                        f'[data-tag="dialog-container"] button:has-text("{label}"), '
                        f'[role="dialog"] button:has-text("{label}")'
                    ).filter(visible=True).first
                    try:
                        if confirm.is_visible(timeout=1000):
                            confirm.click()
                            break
                    except Exception:
                        pass
                page.wait_for_timeout(4000)
                return
            except Exception as exc:
                self._screenshot("video-dialog")
                print(f"    ! video embed dialog failed ({exc}); see screenshot.")
        else:
            print("    ! 'Video' button not found; cannot embed automatically.")
        print(f"    ! embed this video by hand: {url}")

    def _dismiss_overlays(self) -> None:
        """Close any stray modal/popover that could intercept clicks."""
        page = self.page
        overlay = page.locator('[data-tag="dialog-container"]').filter(visible=True).first
        try:
            if overlay.is_visible(timeout=800):
                # Prefer an explicit close button, else press Escape.
                close = overlay.locator(
                    'button[aria-label*="close" i], button:has-text("✕")'
                ).first
                try:
                    close.click(timeout=1000)
                except Exception:
                    page.keyboard.press("Escape")
                page.wait_for_timeout(600)
        except Exception:
            pass

    def _set_publish_date(self, when: datetime) -> None:
        """Backdate via the Settings panel's 'Set publish date' toggle."""
        page = self.page
        print(f"  setting publish date -> {when.isoformat()}")
        self._dismiss_overlays()

        label = self._maybe("set_date_label", timeout=4000)
        if label is None:
            self._screenshot("no-date-label")
            print("    ! 'Set publish date' not found — set the date by hand.")
            return
        label.scroll_into_view_if_needed()

        # Flip the toggle switch that sits in the same row as the label.
        toggle = None
        for finder in (
            lambda: page.get_by_role("switch", name=re.compile("publish date", re.I)),
            lambda: label.locator(
                "xpath=ancestor::*[self::div or self::label][1]"
            ).get_by_role("switch"),
            lambda: label.locator("xpath=following::*[@role='switch'][1]"),
            lambda: label.locator(
                "xpath=ancestor::*[self::div][1]//input[@type='checkbox']"
            ),
        ):
            try:
                cand = finder().first
                cand.wait_for(state="visible", timeout=2000)
                toggle = cand
                break
            except Exception:
                continue
        if toggle is None:
            self._screenshot("no-date-toggle")
            print("    ! publish-date toggle not found — set the date by hand.")
            return
        toggle.click()
        page.wait_for_timeout(1500)

        date_loc = self._maybe("date_input", timeout=4000)
        time_loc = self._maybe("time_input", timeout=3000)
        if date_loc is None or time_loc is None:
            self._screenshot("date-fields-missing")
            print("    ! date/time fields not found — set them by hand.")
            return

        # Patreon's picker uses the account timezone, whose GMT offset depends on
        # the SELECTED date because of daylight saving (Pacific = GMT-7 in summer,
        # GMT-8 in winter). So set the date first, let the label update for that
        # date, then read the offset and convert the UTC time into it.
        date_loc.fill(when.strftime("%Y-%m-%d"))
        page.wait_for_timeout(700)
        offset_hours = self._detect_gmt_offset()
        local = when.astimezone(timezone(timedelta(hours=offset_hours)))
        print(f"    picker timezone GMT{offset_hours:+g} -> "
              f"{local.strftime('%Y-%m-%d %H:%M')} (= {when.strftime('%H:%M')} UTC)")

        # Re-fill the date in case the conversion shifted it across midnight,
        # then fill the converted time.
        if local.strftime("%Y-%m-%d") != when.strftime("%Y-%m-%d"):
            date_loc.fill(local.strftime("%Y-%m-%d"))
            page.wait_for_timeout(300)
        time_loc.fill(local.strftime("%H:%M"))
        self._screenshot("after-set-date")
        page.wait_for_timeout(800)

    def _detect_gmt_offset(self) -> float:
        """Read the 'GMT-7' / 'GMT+5:30' label near the time field; 0 if absent."""
        try:
            txt = self.page.locator("text=/GMT[+-]/").first.inner_text(timeout=2000)
        except Exception:
            return 0.0
        m = re.search(r"GMT\s*([+-])\s*(\d{1,2})(?::(\d{2}))?", txt)
        if not m:
            return 0.0
        sign = -1 if m.group(1) == "-" else 1
        return sign * (int(m.group(2)) + int(m.group(3) or 0) / 60)
