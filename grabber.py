"""Site Grabber (website spider) and Batch URL expander for Polly IT Download Manager."""

from __future__ import annotations

import re
import string
import urllib.parse
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

import requests

from app_config import CATEGORIES
from downloader import USER_AGENT

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp", ".ico"}
ALL_DOWNLOADABLE_EXTS = set().union(*CATEGORIES.values()) | IMAGE_EXTS


class _LinkExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        for key in ("href", "src", "data-src", "poster"):
            val = attr_map.get(key)
            if val:
                self.links.append(val.strip())


def expand_batch_url(text: str) -> list[str]:
    """Expand IDM-style wildcard URLs like file_[01-10].zip or [a-z], plus multi-line lists."""
    results: list[str] = []
    seen: set[str] = set()

    def _expand_one(line: str) -> list[str]:
        num_match = re.search(r"\[(\d+)-(\d+)\]", line)
        if num_match:
            s_str, e_str = num_match.group(1), num_match.group(2)
            width = len(s_str) if s_str.startswith("0") else 0
            start, end = int(s_str), int(e_str)
            step = 1 if start <= end else -1
            out = []
            for i in range(start, end + step, step):
                token = f"{i:0{width}d}" if width else str(i)
                sub = line[: num_match.start()] + token + line[num_match.end() :]
                out.extend(_expand_one(sub))
            return out

        alpha_match = re.search(r"\[([a-zA-Z])-([a-zA-Z])\]", line)
        if alpha_match:
            c1, c2 = alpha_match.group(1), alpha_match.group(2)
            chars = string.ascii_lowercase if c1.islower() else string.ascii_uppercase
            i1, i2 = chars.index(c1), chars.index(c2)
            step = 1 if i1 <= i2 else -1
            out = []
            for idx in range(i1, i2 + step, step):
                sub = line[: alpha_match.start()] + chars[idx] + line[alpha_match.end() :]
                out.extend(_expand_one(sub))
            return out

        return [line]

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith(("http://", "https://")):
            continue
        for u in _expand_one(line):
            if u not in seen:
                seen.add(u)
                results.append(u)

    return results


def _matches_filter(url: str, filter_mode: str, custom_exts: set[str]) -> bool:
    path = urllib.parse.urlparse(url).path
    ext = Path(path).suffix.lower()
    if filter_mode in ("All Links", "Complete website"):
        return True
    if filter_mode in ("All Downloadable Files", "All files on the page"):
        return ext in ALL_DOWNLOADABLE_EXTS
    if filter_mode in ("Images", "All images from the page"):
        return ext in IMAGE_EXTS
    if filter_mode in ("Videos & Audio", "All videos & audio"):
        return ext in (CATEGORIES["Video"] | CATEGORIES["Music"])
    if filter_mode in ("Documents", "All documents / PDFs"):
        return ext in CATEGORIES["Documents"]
    if filter_mode == "Compressed":
        return ext in CATEGORIES["Compressed"]
    if filter_mode == "Programs":
        return ext in CATEGORIES["Programs"]
    if filter_mode == "Custom" and custom_exts:
        return ext in custom_exts
    return ext in ALL_DOWNLOADABLE_EXTS


def crawl_site_links(
    start_url: str,
    max_depth: int = 1,
    filter_mode: str = "All Downloadable Files",
    custom_exts_str: str = "",
    max_pages: int = 30,
    exclude_patterns: str = "",
    same_domain: bool = True,
    auth: tuple[str, str] | None = None,
    stop_check: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> list[str]:
    """Crawl a website up to max_depth and return matching downloadable URLs."""
    custom_exts = {
        (e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}")
        for e in re.split(r"[,;\s]+", custom_exts_str)
        if e.strip()
    }
    excludes = [p.strip().lower() for p in re.split(r"[,;\n]+", exclude_patterns) if p.strip()]
    base_host = urllib.parse.urlparse(start_url).netloc.lower()

    visited_pages: set[str] = set()
    found_files: list[str] = []
    found_set: set[str] = set()
    queue_urls: deque[tuple[str, int]] = deque([(start_url, 0)])
    headers = {"User-Agent": USER_AGENT}

    while queue_urls and len(visited_pages) < max_pages:
        if stop_check and stop_check():
            break
        url, depth = queue_urls.popleft()
        if url in visited_pages:
            continue
        if any(ex in url.lower() for ex in excludes):
            continue
        visited_pages.add(url)
        if on_progress:
            on_progress(f"Scanning ({len(visited_pages)}/{max_pages}): {url}")

        try:
            resp = requests.get(url, headers=headers, auth=auth, timeout=10, allow_redirects=True)
            ctype = resp.headers.get("Content-Type", "").lower()
            if "text/html" not in ctype:
                continue
            parser = _LinkExtractor()
            parser.feed(resp.text)
        except Exception:
            continue

        for raw in parser.links:
            abs_url = urllib.parse.urljoin(resp.url, raw).split("#")[0]
            parsed = urllib.parse.urlparse(abs_url)
            if parsed.scheme not in ("http", "https"):
                continue
            if any(ex in abs_url.lower() for ex in excludes):
                continue

            if _matches_filter(abs_url, filter_mode, custom_exts):
                if abs_url not in found_set:
                    found_set.add(abs_url)
                    found_files.append(abs_url)

            if depth < max_depth:
                host_ok = (not same_domain) or (parsed.netloc.lower() == base_host)
                if host_ok:
                    ext = Path(parsed.path).suffix.lower()
                    if ext in ("", ".html", ".htm", ".php", ".asp", ".aspx", ".jsp"):
                        if abs_url not in visited_pages:
                            queue_urls.append((abs_url, depth + 1))

    return found_files
