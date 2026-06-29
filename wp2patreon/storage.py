"""Local storage layout and the dedup state file.

Layout under DATA_DIR:

    data/
      state.json                       # which WP posts have been pushed to Patreon
      posts/
        <wp_id>-<slug>/
          meta.json                    # machine-readable, Patreon-ready metadata
          post.md                      # human-readable markdown (frontmatter + body)
          content.html                 # original rendered HTML (for re-conversion)
          media/
            featured.jpg
            img-01-....png
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator


def slugify(value: str, fallback: str = "post") -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or fallback


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.posts_dir = self.root / "posts"
        self.state_file = self.root / "state.json"
        self.posts_dir.mkdir(parents=True, exist_ok=True)

    # --- per-post directories ------------------------------------------------
    def post_dir(self, wp_id: int, slug: str) -> Path:
        return self.posts_dir / f"{wp_id}-{slugify(slug, str(wp_id))}"

    def save_post(self, meta: dict[str, Any], markdown: str, raw_html: str) -> Path:
        pdir = self.post_dir(meta["wp_id"], meta["slug"])
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "meta.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (pdir / "post.md").write_text(markdown, encoding="utf-8")
        (pdir / "content.html").write_text(raw_html, encoding="utf-8")
        return pdir

    def iter_meta(self) -> Iterator[dict[str, Any]]:
        for meta_file in sorted(self.posts_dir.glob("*/meta.json")):
            try:
                yield json.loads(meta_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue

    def load_meta(self, wp_id: int) -> dict[str, Any] | None:
        for meta in self.iter_meta():
            if meta.get("wp_id") == wp_id:
                return meta
        return None

    # --- dedup state ---------------------------------------------------------
    def _load_state(self) -> dict[str, Any]:
        if self.state_file.exists():
            try:
                return json.loads(self.state_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return {"posted": {}}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_file.write_text(
            json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def is_posted(self, wp_id: int) -> bool:
        return str(wp_id) in self._load_state().get("posted", {})

    def get_posted(self, wp_id: int) -> dict[str, Any] | None:
        return self._load_state().get("posted", {}).get(str(wp_id))

    def mark_posted(self, wp_id: int, info: dict[str, Any]) -> None:
        state = self._load_state()
        state.setdefault("posted", {})[str(wp_id)] = info
        self._save_state(state)
