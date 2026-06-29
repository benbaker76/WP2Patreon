"""Thin WordPress REST API client (read posts, with optional app-password auth)."""

from __future__ import annotations

from typing import Any, Iterator

import requests


class WordPressClient:
    def __init__(
        self,
        base_url: str,
        username: str | None = None,
        app_password: str | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "WP2Patreon/0.1 (+https://github.com/)"
        if username and app_password:
            # Application passwords are shown with spaces; requests sends them fine.
            self.session.auth = (username, app_password)

    @property
    def api_root(self) -> str:
        return f"{self.base_url}/wp-json/wp/v2"

    def check(self) -> dict[str, Any]:
        """Hit the API root so we fail fast with a clear message."""
        resp = self.session.get(f"{self.base_url}/wp-json", timeout=30)
        resp.raise_for_status()
        return resp.json()

    def iter_posts(
        self, per_page: int = 100, order: str = "asc"
    ) -> Iterator[dict[str, Any]]:
        """Yield published posts (oldest first by default), with `_embed` data."""
        page = 1
        while True:
            resp = self.session.get(
                f"{self.api_root}/posts",
                params={
                    "per_page": per_page,
                    "page": page,
                    "_embed": 1,
                    "orderby": "date",
                    "order": order,
                },
                timeout=60,
            )
            # WordPress returns 400 (rest_post_invalid_page_number) past the last page.
            if resp.status_code == 400 and page > 1:
                return
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                return
            yield from batch

            total_pages = int(resp.headers.get("X-WP-TotalPages", page))
            if page >= total_pages:
                return
            page += 1


def featured_media_url(post: dict[str, Any]) -> str | None:
    """Pull the featured image URL out of an _embed'd post, if any."""
    embedded = post.get("_embedded", {})
    media = embedded.get("wp:featuredmedia")
    if media and isinstance(media, list):
        return media[0].get("source_url")
    return None
