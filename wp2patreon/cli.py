"""Command-line interface: fetch / list / login / post."""

from __future__ import annotations

import argparse
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .fetch import fetch_all
from .storage import Store


def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


_VIDEO_RE = re.compile(r"https?://(?:[\w.-]*\.)?(?:youtube\.com|youtu\.be|vimeo\.com)/\S+")


def _unescape_md(line: str) -> str:
    # markdownify backslash-escapes markdown punctuation (e.g. URLs get \_ ).
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!~>])", r"\1", line)


def _markdown_to_text(line: str) -> str:
    line = _unescape_md(line)
    line = re.sub(r"<(\S+?)>", r"\1", line)  # <autolinks>
    line = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", line)  # links
    line = re.sub(r"[*_]{1,3}([^*_]+)[*_]{1,3}", r"\1", line)  # bold/italic
    line = re.sub(r"^#{1,6}\s*", "", line)  # headings
    line = re.sub(r"^\s*[-*]\s+", "• ", line)  # bullets
    line = re.sub(r"^>\s?", "", line)  # quotes
    return line.strip()


def build_payload(store: Store, meta: dict):
    """Turn a stored post into a Patreon PostPayload."""
    from .patreon_poster import PostPayload

    pdir = store.post_dir(meta["wp_id"], meta["slug"])
    md = (pdir / "post.md").read_text(encoding="utf-8")

    # Drop YAML frontmatter and the leading "# title" heading (it becomes the
    # Patreon title field, so we must not repeat it in the body).
    body = re.sub(r"^---\n.*?\n---\n", "", md, count=1, flags=re.DOTALL).strip()
    body = re.sub(r"^#\s+.*(?:\n|$)", "", body, count=1).strip()

    youtube_set = set(meta.get("youtube", [])) | set(meta.get("other_embeds", []))
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n", body):
        lines = []
        for raw in block.splitlines():
            stripped = _unescape_md(raw.strip())
            if stripped.startswith("!["):  # image -> uploaded separately
                continue
            if stripped in youtube_set or _VIDEO_RE.fullmatch(stripped):
                continue  # video -> embedded separately
            text = _markdown_to_text(raw)
            if text:
                lines.append(text)
        if lines:
            paragraphs.append("\n".join(lines))

    image_paths = [pdir / rel for rel in meta.get("images", []) if (pdir / rel).exists()]

    return PostPayload(
        title=meta["title"],
        body_paragraphs=paragraphs,
        image_paths=image_paths,
        youtube_urls=list(meta.get("youtube", [])),
        publish_at=_parse_dt(meta.get("date_gmt", "")),
    )


# --- commands ----------------------------------------------------------------
def cmd_fetch(cfg: Config, args) -> None:
    fetch_all(cfg)


def cmd_list(cfg: Config, args) -> None:
    store = Store(cfg.data_dir)
    rows = sorted(store.iter_meta(), key=lambda m: m.get("date_gmt", ""))
    if not rows:
        print("No posts stored yet. Run `python main.py fetch` first.")
        return
    print(f"{'posted':6}  {'wp_id':>6}  {'date':10}  {'img':>3} {'yt':>2}  title")
    print("-" * 78)
    for m in rows:
        done = "  ✓" if store.is_posted(m["wp_id"]) else "  ·"
        print(
            f"{done:6}  {m['wp_id']:>6}  {m.get('date_gmt','')[:10]:10}  "
            f"{len(m.get('images',[])):>3} {len(m.get('youtube',[])):>2}  "
            f"{m['title'][:44]}"
        )
    n_posted = sum(1 for m in rows if store.is_posted(m["wp_id"]))
    print(f"\n{len(rows)} posts, {n_posted} posted to Patreon.")


def cmd_login(cfg: Config, args) -> None:
    from .patreon_poster import login

    login(cfg.patreon_state_file)


def cmd_post(cfg: Config, args) -> None:
    from .patreon_poster import PatreonPoster

    store = Store(cfg.data_dir)

    if args.id:
        targets = [m for m in store.iter_meta() if m["wp_id"] == args.id]
        if not targets:
            raise SystemExit(f"No stored post with wp_id {args.id}. Run fetch first.")
    elif args.all:
        targets = sorted(store.iter_meta(), key=lambda m: m.get("date_gmt", ""))
    else:
        raise SystemExit("Specify --id <wp_id> or --all.")

    pending = [m for m in targets if args.force or not store.is_posted(m["wp_id"])]
    skipped = len(targets) - len(pending)
    if skipped:
        print(f"Skipping {skipped} already-posted post(s) (use --force to repost).")
    if not pending:
        print("Nothing to post.")
        return

    print(f"Will post {len(pending)} post(s) to Patreon"
          f"{' (DRY RUN, saved as draft)' if args.dry_run else ''}.\n")

    mode = "headed" if args.headed else "headless"
    print(f"Browser mode: {mode}.\n")
    ok, failed = 0, []
    with PatreonPoster(cfg.patreon_state_file, headless=not args.headed) as poster:
        for i, m in enumerate(pending):
            print(f"[{m['wp_id']}] {m['title']}")
            try:
                payload = build_payload(store, m)
                url = poster.create_post(
                    payload, cfg.patreon_new_post_url, dry_run=args.dry_run
                )
                print(f"  -> {url}\n")
                if not args.dry_run:
                    store.mark_posted(
                        m["wp_id"],
                        {
                            "patreon_url": url,
                            "posted_at": datetime.now(timezone.utc).isoformat(),
                            "backdated_to": m.get("date_gmt", ""),
                            "title": m["title"],
                        },
                    )
                ok += 1
            except Exception as exc:  # one bad post must not abort the batch
                failed.append(m["wp_id"])
                print(f"  ! FAILED (wp_id {m['wp_id']}): {exc}\n")
            if i < len(pending) - 1:
                time.sleep(args.delay)

    print(f"Done. {ok} posted, {len(failed)} failed.")
    if failed:
        print(f"Failed wp_ids: {failed}")
        print("Re-run the same command to retry just the failures (dedup skips the rest).")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="wp2patreon", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    # Shared option: which site/account profile to use.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--profile",
        default=None,
        help="Site profile: uses .env.<profile>, data/<profile>/, "
        "patreon_state_<profile>.json (default: .env, data/, patreon_state.json)",
    )

    sub.add_parser("fetch", parents=[common],
                   help="Download all WordPress posts to local storage")
    sub.add_parser("list", parents=[common],
                   help="List stored posts and their Patreon status")
    sub.add_parser("login", parents=[common],
                   help="Open a browser to log in to Patreon and save the session")

    p_post = sub.add_parser("post", parents=[common],
                            help="Post stored post(s) to Patreon, backdated")
    g = p_post.add_mutually_exclusive_group()
    g.add_argument("--id", type=int, help="WordPress post id to publish")
    g.add_argument("--all", action="store_true", help="Publish all not-yet-posted posts")
    p_post.add_argument("--dry-run", action="store_true", help="Save as draft, don't publish")
    p_post.add_argument("--force", action="store_true", help="Repost even if already posted")
    p_post.add_argument(
        "--headed", action="store_true",
        help="Show the browser window (default: headless)",
    )
    p_post.add_argument(
        "--delay", type=float, default=6.0,
        help="Seconds to wait between posts in a batch (default: 6)",
    )

    args = parser.parse_args(argv)
    cfg = Config.load(getattr(args, "profile", None))
    if cfg.profile:
        print(f"[profile: {cfg.profile}]  site={cfg.wp_base_url}  data={cfg.data_dir}")

    {
        "fetch": cmd_fetch,
        "list": cmd_list,
        "login": cmd_login,
        "post": cmd_post,
    }[args.command](cfg, args)


if __name__ == "__main__":
    main()
