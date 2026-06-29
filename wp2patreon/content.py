"""Convert WordPress rendered HTML to Markdown, extracting media.

Responsibilities:
  * download inline <img> files locally and rewrite them to relative paths
  * turn <iframe> YouTube/Vimeo embeds into plain watch URLs (Patreon and
    most markdown renderers auto-embed a bare video URL)
  * produce clean markdown plus structured lists of images / video URLs so the
    Patreon poster knows exactly what to upload and what to paste.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify as html_to_md

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
_VIMEO_HOSTS = {"vimeo.com", "www.vimeo.com", "player.vimeo.com"}

# Content-Type -> extension, used when the URL has no usable extension.
_CT_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
}


@dataclass
class ConvertedPost:
    markdown: str
    images: list[str] = field(default_factory=list)  # relative paths, e.g. "media/img-01.png"
    youtube: list[str] = field(default_factory=list)  # canonical watch URLs
    other_embeds: list[str] = field(default_factory=list)


def normalize_youtube(url: str) -> str | None:
    """Return a canonical https://www.youtube.com/watch?v=ID URL, or None."""
    if not url:
        return None
    p = urlparse(url)
    host = p.netloc.lower()
    if host in _VIMEO_HOSTS:
        m = re.search(r"/(\d+)", p.path)
        return f"https://vimeo.com/{m.group(1)}" if m else url
    if host not in _YOUTUBE_HOSTS:
        return None
    if host.endswith("youtu.be"):
        vid = p.path.strip("/").split("/")[0]
    elif p.path.startswith("/embed/"):
        vid = p.path.split("/embed/")[1].split("/")[0]
    elif p.path.startswith("/shorts/"):
        vid = p.path.split("/shorts/")[1].split("/")[0]
    else:
        from urllib.parse import parse_qs

        vid = parse_qs(p.query).get("v", [""])[0]
    vid = vid.split("?")[0].split("&")[0]
    return f"https://www.youtube.com/watch?v={vid}" if vid else url


def _safe_name(url: str, index: int) -> str:
    name = os.path.basename(urlparse(url).path) or f"image-{index:02d}"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return f"img-{index:02d}-{name}"


def _download(url: str, media_dir: Path, index: int, session: requests.Session) -> str | None:
    """Download an image into media_dir. Returns the saved file name or None."""
    try:
        resp = session.get(url, timeout=60, stream=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"    ! failed to download image {url}: {exc}")
        return None

    fname = _safe_name(url, index)
    if not os.path.splitext(fname)[1]:
        ct = resp.headers.get("Content-Type", "").split(";")[0].strip()
        fname += _CT_EXT.get(ct, ".img")

    media_dir.mkdir(parents=True, exist_ok=True)
    dest = media_dir / fname
    with open(dest, "wb") as fh:
        for chunk in resp.iter_content(8192):
            fh.write(chunk)
    return fname


def convert(
    html: str,
    *,
    base_url: str,
    media_dir: Path,
    session: requests.Session,
    featured_url: str | None = None,
) -> ConvertedPost:
    soup = BeautifulSoup(html or "", "html.parser")
    result = ConvertedPost(markdown="")

    # 1. iframes -> plain video URLs (replace node with a paragraph of text).
    for iframe in soup.find_all("iframe"):
        src = iframe.get("src", "")
        yt = normalize_youtube(src)
        replacement = soup.new_tag("p")
        if yt:
            result.youtube.append(yt)
            replacement.string = yt
        elif src:
            abs_src = urljoin(base_url, src)
            result.other_embeds.append(abs_src)
            replacement.string = abs_src
        iframe.replace_with(replacement)

    # 2. images -> download + rewrite to relative paths (deduped by URL).
    seen: dict[str, str] = {}
    index = 0
    for img in soup.find_all("img"):
        src = img.get("src")
        if not src and img.get("srcset"):
            src = img["srcset"].split(",")[0].strip().split(" ")[0]
        if not src:
            img.decompose()
            continue
        abs_url = urljoin(base_url, src)
        if abs_url in seen:
            rel = seen[abs_url]
        else:
            index += 1
            fname = _download(abs_url, media_dir, index, session)
            if not fname:
                img.decompose()
                continue
            rel = f"media/{fname}"
            seen[abs_url] = rel
            result.images.append(rel)
        img["src"] = rel
        for attr in ("srcset", "sizes", "loading", "decoding", "fetchpriority"):
            img.attrs.pop(attr, None)

    # 3. HTML -> Markdown.
    body_md = html_to_md(
        str(soup),
        heading_style="ATX",
        strip=["script", "style"],
        bullets="-",
    )
    body_md = re.sub(r"\n{3,}", "\n\n", body_md).strip()

    # 4. Featured image goes on top (downloaded separately by the caller path).
    if featured_url:
        index += 1
        fname = _download(featured_url, media_dir, index, session)
        if fname:
            rel = f"media/{fname}"
            result.images.insert(0, rel)
            body_md = f"![]({rel})\n\n{body_md}"

    result.markdown = body_md
    return result
