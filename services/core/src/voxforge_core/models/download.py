"""Resumable HTTP downloads with progress.

Spec section 9: "first-run model download shows accurate ETA and is resumable".
Both halves matter on the machines this project targets -- a 60 MB voice over a
slow connection is exactly the download that gets interrupted, and starting
again from zero is what makes people give up.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# The package is named httpx2 (the 2.x line); aliased so call sites read
# normally and a future rename touches one line.
import httpx2 as httpx

__all__ = ["DownloadError", "Progress", "download_file"]

_CHUNK = 256 * 1024


class DownloadError(RuntimeError):
    """A download failed in a way retrying will not fix."""


@dataclass(frozen=True, slots=True)
class Progress:
    """A progress report. Emitted often enough to animate a bar."""

    downloaded_bytes: int
    total_bytes: int | None
    #: Bytes per second, averaged over this download so far.
    rate_bytes_per_second: float
    #: Whether this run resumed a partial file.
    resumed: bool

    @property
    def fraction(self) -> float | None:
        """Completion 0..1, or ``None`` when the server gave no length."""
        if self.total_bytes is None or self.total_bytes <= 0:
            return None
        return min(1.0, self.downloaded_bytes / self.total_bytes)

    @property
    def eta_seconds(self) -> float | None:
        """Estimated time remaining.

        ``None`` rather than a guess when the total is unknown or nothing has
        transferred yet. Spec section 9 asks for an *accurate* ETA, and the
        honest answer to "how long?" before the first byte is "unknown".
        """
        if self.total_bytes is None or self.rate_bytes_per_second <= 0:
            return None
        remaining = max(0, self.total_bytes - self.downloaded_bytes)
        return remaining / self.rate_bytes_per_second


ProgressCallback = Callable[[Progress], None]


def download_file(
    url: str,
    destination: Path,
    *,
    expected_bytes: int | None = None,
    on_progress: ProgressCallback | None = None,
    client: httpx.Client | None = None,
    timeout: float = 60.0,
) -> Path:
    """Download ``url`` to ``destination``, resuming a partial file if present.

    Writes to ``destination`` with a ``.part`` suffix and renames on completion,
    so an interrupted run never leaves something that looks finished. The
    partial file is what a later call resumes from.

    Args:
        url: Resource to fetch.
        destination: Final path. Written atomically via a ``.part`` file.
        expected_bytes: Known size. Used to validate the result and to keep the
            percentage honest on a resumed download, where Content-Length
            describes the range rather than the resource.
        on_progress: Called for each chunk received.
        client: Injected in tests. Owned and closed by the caller when supplied.
        timeout: Per-operation timeout, when this function owns the client.

    Raises:
        DownloadError: on an HTTP error, or when the server ignores a range
            request in a way that would corrupt the resumed file.
    """
    partial = destination.with_suffix(destination.suffix + ".part")
    partial.parent.mkdir(parents=True, exist_ok=True)

    already = partial.stat().st_size if partial.is_file() else 0
    headers = {"Range": f"bytes={already}-"} if already > 0 else {}

    owns_client = client is None
    active = client if client is not None else httpx.Client(timeout=timeout)

    started = time.monotonic()
    downloaded = already

    try:
        with active.stream(
            "GET", url, headers=headers, follow_redirects=True
        ) as response:
            if response.status_code == 416:
                # Requested range beyond the end: the partial file is already
                # complete, or is longer than the resource. Either way, restart
                # rather than trying to reason about which.
                partial.unlink(missing_ok=True)
                raise DownloadError(
                    f"partial file for {url} is inconsistent with the server; "
                    "removed it, retry the download"
                )

            if response.status_code >= 400:
                raise DownloadError(f"HTTP {response.status_code} for {url}")

            resuming = already > 0 and response.status_code == 206
            if already > 0 and not resuming:
                # The server ignored the range and is sending the whole file.
                # Appending would duplicate the prefix, so start over.
                already = 0
                downloaded = 0
                partial.unlink(missing_ok=True)

            total = _total_bytes(response, already, expected_bytes)

            mode = "ab" if resuming else "wb"
            with partial.open(mode) as handle:
                for chunk in response.iter_bytes(_CHUNK):
                    handle.write(chunk)
                    downloaded += len(chunk)

                    if on_progress is not None:
                        elapsed = max(1e-6, time.monotonic() - started)
                        on_progress(
                            Progress(
                                downloaded_bytes=downloaded,
                                total_bytes=total,
                                # Measured over bytes moved *this run*, so a
                                # resumed download does not report a rate
                                # inflated by the bytes it already had.
                                rate_bytes_per_second=(downloaded - already) / elapsed,
                                resumed=resuming,
                            )
                        )
    except httpx.HTTPError as error:
        raise DownloadError(f"network error fetching {url}: {error}") from error
    finally:
        if owns_client:
            active.close()

    if expected_bytes is not None and downloaded != expected_bytes:
        raise DownloadError(
            f"{url}: expected {expected_bytes} bytes, received {downloaded}"
        )

    partial.replace(destination)
    return destination


def _total_bytes(
    response: httpx.Response, already: int, expected: int | None
) -> int | None:
    """Full resource size, accounting for a range response.

    ``Content-Length`` on a 206 is the length of the *range*, not of the
    resource, so a resumed download that used it directly would report a
    percentage against the wrong denominator and an ETA to match.
    """
    if expected is not None:
        return expected

    length = response.headers.get("content-length")
    if length is None:
        return None
    try:
        return int(length) + (already if response.status_code == 206 else 0)
    except ValueError:
        return None
