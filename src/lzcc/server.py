"""Read-only HTTP server for the generated output directory.

Only ``GET`` and ``HEAD`` are served; every other standard method answers 405. Paths are percent-decoded
once, checked segment by segment (no ``..``, no dot-files, no NUL or backslash) and the resolved file must
stay inside the output directory (symlink escapes included). Directories are never listed. Request lines are
not logged because the private ICS token is part of the path. The one exception to "output directory only" is
the shipped ``/favicon.svg``, ``/favicon.ico`` and ``/robots.txt``, which come from ``templates/``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from lzcc.render import TEMPLATES_DIR, inline_hashes, render_starting_pages

log = logging.getLogger(__name__)

ALLOWED_METHODS = "GET, HEAD"

# extension -> (Content-Type, Cache-Control or None)
_TYPES: dict[str, tuple[str, str | None]] = {
    ".html": ("text/html; charset=utf-8", "max-age=300"),
    ".ics": ("text/calendar; charset=utf-8", "no-cache"),
    ".json": ("application/json", None),
}

# Site files shipped with the code, not generated: request path -> (file in templates/, Content-Type, Cache-Control)
_STATIC: dict[str, tuple[str, str, str]] = {
    "/favicon.svg": ("favicon.svg", "image/svg+xml", "max-age=86400"),
    "/favicon.ico": ("favicon.ico", "image/x-icon", "max-age=86400"),
    "/robots.txt": ("robots.txt", "text/plain; charset=utf-8", "max-age=86400"),
}


def _build_csp() -> str:
    script, style = inline_hashes()
    return (
        f"default-src 'none'; script-src 'sha256-{script}'; style-src 'sha256-{style}'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def _split_path(raw_path: str) -> tuple[list[str], bool] | None:
    """``(segments, trailing_slash)`` for a safe request path, ``None`` when it must be refused."""
    path = unquote(urlsplit(raw_path).path)
    if "\x00" in path or "\\" in path:
        return None
    segments = [s for s in path.split("/") if s]
    if any(s.startswith(".") for s in segments):  # covers "..", "." and dot-files
        return None
    return segments, path.endswith("/") or not segments


class _Handler(BaseHTTPRequestHandler):
    server_version = "lzcc"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    output_dir: Path
    csp: str
    starting_pages: dict[tuple[str, ...], bytes]
    stale_after: timedelta | None
    started_at: datetime
    clock: Callable[[], datetime]
    timeout = 30  # idle and slow connections must not hold a thread forever

    # -- plumbing -------------------------------------------------------------------------

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        """Request lines carry the ICS token; never log them."""

    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy", self.csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def _respond(
        self,
        status: int,
        body: bytes = b"",
        content_type: str = "text/plain; charset=utf-8",
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: HTTPStatus) -> None:
        self._respond(status, f"{status.value} {status.phrase}\n".encode("ascii"))

    # -- methods --------------------------------------------------------------------------

    def do_GET(self) -> None:
        self._serve()

    def do_HEAD(self) -> None:
        self._serve()

    def _method_not_allowed(self) -> None:
        self.close_connection = True  # an unread request body must not leak into the next request
        self._respond(HTTPStatus.METHOD_NOT_ALLOWED, b"405 Method Not Allowed\n", extra={"Allow": ALLOWED_METHODS})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _method_not_allowed

    # -- serving --------------------------------------------------------------------------

    def _serve(self) -> None:
        try:
            self._serve_path()
        except (OSError, RuntimeError):  # over-long names, unreadable directories, symlink loops
            self._error(HTTPStatus.NOT_FOUND)

    def _serve_path(self) -> None:
        if urlsplit(self.path).path == "/healthz":
            self._healthz()
            return
        static = _STATIC.get(urlsplit(self.path).path)
        if static is not None:
            name, content_type, cache = static
            self._respond(HTTPStatus.OK, (TEMPLATES_DIR / name).read_bytes(), content_type, {"Cache-Control": cache})
            return
        parsed = _split_path(self.path)
        if parsed is None:
            self._error(HTTPStatus.FORBIDDEN)
            return
        segments, trailing_slash = parsed
        root = self.output_dir.resolve()
        if self._first_start(root, segments, trailing_slash):
            return
        candidate = (root.joinpath(*segments)).resolve()
        if not candidate.is_relative_to(root):
            self._error(HTTPStatus.NOT_FOUND)
            return
        if candidate.is_dir():
            if not trailing_slash:
                location = "/" + "/".join(quote(s) for s in segments) + "/"
                self._respond(HTTPStatus.MOVED_PERMANENTLY, extra={"Location": location})
                return
            candidate = (candidate / "index.html").resolve()
            if not candidate.is_relative_to(root):
                self._error(HTTPStatus.NOT_FOUND)
                return
        elif trailing_slash and segments:
            self._error(HTTPStatus.NOT_FOUND)
            return
        self._send_file(candidate)

    def _first_start(self, root: Path, segments: list[str], trailing_slash: bool) -> bool:
        """Answer for a language landing page that has not been generated yet; False when not applicable."""
        key = tuple(segments)
        page = self.starting_pages.get(key)
        if page is not None and trailing_slash and not root.joinpath(*segments, "index.html").is_file():
            self._respond(
                HTTPStatus.SERVICE_UNAVAILABLE,
                page,
                "text/html; charset=utf-8",
                {"Retry-After": "60", "Cache-Control": "no-store"},
            )
            return True
        if page is not None and not trailing_slash and segments and not root.joinpath(*segments).is_dir():
            self._respond(
                HTTPStatus.MOVED_PERMANENTLY, extra={"Location": "/" + "/".join(quote(s) for s in segments) + "/"}
            )
            return True
        return False

    def _send_file(self, path: Path) -> None:
        kind = _TYPES.get(path.suffix.lower())
        if kind is None or not path.is_file():
            self._error(HTTPStatus.NOT_FOUND)
            return
        try:
            body = path.read_bytes()
        except OSError:
            self._error(HTTPStatus.NOT_FOUND)
            return
        content_type, cache = kind
        self._respond(HTTPStatus.OK, body, content_type, {"Cache-Control": cache} if cache else None)

    def _healthz(self) -> None:
        """The status file with a live `stale` value: 200 when fresh, 503 when stale or unreadable."""
        headers = {"Cache-Control": "no-store"}
        try:
            data = json.loads((self.output_dir / "status.json").read_bytes())
        except (OSError, ValueError):  # unreadable, empty or invalid JSON (UnicodeDecodeError is a ValueError)
            data = None
        if not isinstance(data, dict):
            payload = json.dumps({"status": "unavailable"}).encode("ascii")
            self._respond(HTTPStatus.SERVICE_UNAVAILABLE, payload, "application/json", headers)
            return
        stale = self.stale_after is not None and is_stale(
            data.get("last_success"), now=self.clock(), started_at=self.started_at, max_age=self.stale_after
        )
        data["stale"] = stale
        payload = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        self._respond(HTTPStatus.SERVICE_UNAVAILABLE if stale else HTTPStatus.OK, payload, "application/json", headers)


def is_stale(last_success: object, *, now: datetime, started_at: datetime, max_age: timedelta) -> bool:
    """True when the last successful refresh (or, lacking a usable one, the process start) is too old.

    A `last_success` that is not an ISO-8601 string counts as absent; a naive one is taken as UTC.
    Exactly `max_age` old is still fresh.
    """
    reference = started_at
    if isinstance(last_success, str):
        try:
            parsed = datetime.fromisoformat(last_success)
        except ValueError:
            parsed = None
        if parsed is not None:
            reference = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return now - reference > max_age


def _utcnow() -> datetime:
    return datetime.now(UTC)


def make_server(
    output_dir: Path,
    port: int,
    *,
    stale_after: timedelta | None = None,
    started_at: datetime | None = None,
    clock: Callable[[], datetime] = _utcnow,
) -> ThreadingHTTPServer:
    """A read-only server for ``output_dir`` on ``port`` (``0`` picks a free port); not yet serving.

    ``/healthz`` answers 503 once the calendar is older than ``stale_after`` (see `is_stale`); ``None``
    never reports stale. ``started_at`` defaults to the construction time.
    """
    attrs = {
        "output_dir": Path(output_dir),
        "csp": _build_csp(),
        "starting_pages": {
            tuple(s for s in path.removesuffix("index.html").split("/") if s): page
            for path, page in render_starting_pages().items()
        },
        "stale_after": stale_after,
        "started_at": clock() if started_at is None else started_at,
        "clock": staticmethod(clock),
    }
    handler = type("Handler", (_Handler,), attrs)
    return ThreadingHTTPServer(("0.0.0.0", port), handler)
