"""Fetch all WordPress posts, convert to markdown, store locally."""

from __future__ import annotations

import html as html_lib

from .config import Config
from .content import convert
from .storage import Store, slugify
from .wordpress import WordPressClient, featured_media_url


def _normalize_utc(date_gmt: str) -> str:
    """WP returns naive GMT like '2025-05-09T10:34:39'; tag it as UTC."""
    if not date_gmt:
        return ""
    return date_gmt if date_gmt.endswith("Z") else date_gmt + "Z"


def _frontmatter(meta: dict) -> str:
    title = meta["title"].replace('"', "'")
    return (
        "---\n"
        f"wp_id: {meta['wp_id']}\n"
        f'title: "{title}"\n'
        f"slug: {meta['slug']}\n"
        f"date_gmt: {meta['date_gmt']}\n"
        f"date_local: {meta['date_local']}\n"
        f"source_url: {meta['source_url']}\n"
        f"status: {meta['status']}\n"
        "---\n\n"
    )


def fetch_all(cfg: Config) -> dict:
    wp = WordPressClient(cfg.wp_base_url, cfg.wp_username, cfg.wp_app_password)
    store = Store(cfg.data_dir)

    print(f"Fetching posts from {cfg.wp_base_url} "
          f"({'authenticated' if cfg.has_wp_auth else 'anonymous'}) ...")
    wp.check()

    counts = {"new": 0, "updated": 0, "total": 0}
    for post in wp.iter_posts():
        counts["total"] += 1
        wp_id = post["id"]
        slug = post.get("slug") or str(wp_id)
        title = html_lib.unescape(post["title"]["rendered"]).strip() or f"Untitled {wp_id}"
        raw_html = post["content"]["rendered"]

        pdir = store.post_dir(wp_id, slug)
        existed = (pdir / "meta.json").exists()
        media_dir = pdir / "media"

        converted = convert(
            raw_html,
            base_url=cfg.wp_base_url,
            media_dir=media_dir,
            session=wp.session,
            featured_url=featured_media_url(post),
        )

        meta = {
            "wp_id": wp_id,
            "title": title,
            "slug": slugify(slug, str(wp_id)),
            "date_gmt": _normalize_utc(post.get("date_gmt", "")),
            "date_local": post.get("date", ""),
            "source_url": post.get("link", ""),
            "status": post.get("status", ""),
            "images": converted.images,
            "youtube": converted.youtube,
            "other_embeds": converted.other_embeds,
        }
        markdown = _frontmatter(meta) + f"# {title}\n\n" + converted.markdown + "\n"
        store.save_post(meta, markdown, raw_html)

        counts["updated" if existed else "new"] += 1
        flag = "~" if existed else "+"
        media_note = (
            f"  [{len(converted.images)} img, {len(converted.youtube)} yt]"
            if (converted.images or converted.youtube)
            else ""
        )
        print(f"  {flag} {wp_id:>6}  {meta['date_gmt'][:10]}  {title[:60]}{media_note}")

    print(
        f"\nDone. {counts['total']} posts "
        f"({counts['new']} new, {counts['updated']} updated) -> {store.posts_dir}"
    )
    return counts
