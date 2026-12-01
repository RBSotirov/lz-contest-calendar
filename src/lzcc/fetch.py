"""HTTP client wrapper with conditional requests and an on-disk raw response cache."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from lzcc import __version__

TIMEOUT_SECONDS = 30.0


def build_user_agent(callsign: str, contact_url: str) -> str:
    """The User-Agent that identifies the operator to contestcalendar.com."""
    return f"lz-contest-calendar/{__version__} ({callsign}; +{contact_url})"


class FetchError(Exception):
    """The page could not be fetched and no cached copy exists."""


@dataclass(frozen=True)
class FetchResult:
    text: str
    from_cache: bool
    error: str | None


def atomic_write(path: Path, data: bytes) -> None:
    """Write `data` to `path` via a temp file in the same directory and `os.replace`."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


class Fetcher:
    def __init__(self, client: httpx.Client, cache_dir: Path, *, user_agent: str) -> None:
        self._client = client
        self._user_agent = user_agent
        self._raw_dir = cache_dir / "raw"

    def get(self, url: str) -> FetchResult:
        body_path, meta_path = self._cache_paths(url)
        cached = self._read_cache(body_path, meta_path)

        headers = {"User-Agent": self._user_agent}
        if cached is not None:
            _, meta = cached
            if meta.get("etag"):
                headers["If-None-Match"] = meta["etag"]
            if meta.get("last_modified"):
                headers["If-Modified-Since"] = meta["last_modified"]

        try:
            response = self._client.get(url, headers=headers, timeout=TIMEOUT_SECONDS, follow_redirects=True)
        except httpx.HTTPError as exc:
            return self._fallback(url, cached, f"{type(exc).__name__}: {exc}")

        if response.status_code == 304 and cached is not None:
            return FetchResult(text=cached[0], from_cache=True, error=None)
        if response.status_code == 200:
            text = response.text
            self._store(body_path, meta_path, text, response)
            return FetchResult(text=text, from_cache=False, error=None)
        return self._fallback(url, cached, f"HTTP {response.status_code}")

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        stem = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self._raw_dir / f"{stem}.html", self._raw_dir / f"{stem}.json"

    @staticmethod
    def _read_cache(body_path: Path, meta_path: Path) -> tuple[str, dict[str, Any]] | None:
        try:
            text = body_path.read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        return text, meta if isinstance(meta, dict) else {}

    def _store(self, body_path: Path, meta_path: Path, text: str, response: httpx.Response) -> None:
        self._raw_dir.mkdir(parents=True, exist_ok=True)
        meta = {
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "fetched_at": datetime.now(UTC).isoformat(),
            "status": response.status_code,
        }
        atomic_write(body_path, text.encode("utf-8"))
        atomic_write(meta_path, json.dumps(meta).encode("utf-8"))

    @staticmethod
    def _fallback(url: str, cached: tuple[str, dict[str, Any]] | None, error: str) -> FetchResult:
        if cached is None:
            raise FetchError(f"{url}: {error}")
        return FetchResult(text=cached[0], from_cache=True, error=error)
