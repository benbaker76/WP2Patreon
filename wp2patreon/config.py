"""Configuration loaded from environment / .env file.

Multi-site support via profiles:
  * default profile  -> .env            , data/        , patreon_state.json
  * --profile NAME   -> .env.NAME       , data/NAME/   , patreon_state_NAME.json

DATA_DIR / PATREON_STATE_FILE in the env file override the per-profile defaults.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    profile: str | None
    wp_base_url: str
    wp_username: str | None
    wp_app_password: str | None
    data_dir: Path
    patreon_state_file: Path
    patreon_new_post_url: str

    @classmethod
    def load(cls, profile: str | None = None) -> "Config":
        if profile:
            env_file = _PROJECT_ROOT / f".env.{profile}"
            default_data = f"data/{profile}"
            default_state = f"patreon_state_{profile}.json"
        else:
            env_file = _PROJECT_ROOT / ".env"
            default_data = "data"
            default_state = "patreon_state.json"

        if env_file.exists():
            load_dotenv(env_file)

        base = os.environ.get("WP_BASE_URL", "").strip()
        if not base:
            hint = env_file.name if profile else ".env"
            raise SystemExit(
                f"WP_BASE_URL is not set. Create {hint} "
                f"(copy from .env.example) and fill it in."
            )

        def _resolve(value: str) -> Path:
            p = Path(value).expanduser()
            return p if p.is_absolute() else _PROJECT_ROOT / p

        return cls(
            profile=profile,
            wp_base_url=base.rstrip("/"),
            wp_username=os.environ.get("WP_USERNAME") or None,
            wp_app_password=os.environ.get("WP_APP_PASSWORD") or None,
            data_dir=_resolve(os.environ.get("DATA_DIR", default_data)),
            patreon_state_file=_resolve(
                os.environ.get("PATREON_STATE_FILE", default_state)
            ),
            patreon_new_post_url=os.environ.get(
                "PATREON_NEW_POST_URL", "https://www.patreon.com/posts/new"
            ).strip(),
        )

    @property
    def has_wp_auth(self) -> bool:
        return bool(self.wp_username and self.wp_app_password)
