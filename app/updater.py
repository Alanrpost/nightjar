"""Check GitHub Releases for a newer build and download its installer.

The app can't overwrite its own running executable, so applying an update
means: download the new Nightjar-Setup.exe, hand it off as a separate
process, then quit - Inno Setup does the actual file replacement and
relaunches the app once this process is no longer holding its files open."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

RELEASES_API_URL = "https://api.github.com/repos/Alanrpost/nightjar/releases/latest"
# Fallback when the API refuses: GitHub's API allows only 60 anonymous
# requests an hour per IP, and every client behind one VPN server shares that
# server's IP. The plain website has no such limit: /releases/latest
# redirects to /releases/tag/<tag>, and assets download by a fixed URL.
RELEASES_WEB_LATEST_URL = "https://github.com/Alanrpost/nightjar/releases/latest"
RELEASE_ASSET_URL = "https://github.com/Alanrpost/nightjar/releases/download/{tag}/{name}"
INSTALLER_ASSET_NAME = "Nightjar-Setup.exe"
# Published next to the installer ("<sha256>  Nightjar-Setup.exe"), so the
# fallback path can still verify the download.
CHECKSUM_ASSET_NAME = INSTALLER_ASSET_NAME + ".sha256"
USER_AGENT = "Nightjar-updater"

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_TAG_IN_PATH_RE = re.compile(r"/releases/tag/([^/]+)/?$")
_VERSION_TAG_RE = re.compile(r"^[vV]?\d+(?:\.\d+)*$")


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    version: str
    download_url: str
    # Expected SHA-256 of the installer, from the release asset's "digest"
    # field. Empty if GitHub didn't provide one - then only the length is checked.
    sha256: str = ""


def _parse_digest(value) -> str:
    """'sha256:<64 hex>' -> '<64 hex>'; anything else -> ''."""
    if not isinstance(value, str) or not value.lower().startswith("sha256:"):
        return ""
    digest = value.split(":", 1)[1].strip().lower()
    return digest if _SHA256_HEX_RE.match(digest) else ""


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for chunk in version.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def check_for_update(current_version: str, timeout: float = 5.0) -> UpdateInfo | None:
    """Return info about a newer release, or None if already up to date or the
    check couldn't complete (no internet, GitHub unreachable, ...) - this runs
    unattended at startup and must never raise."""
    request = urllib.request.Request(
        RELEASES_API_URL,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        # Rate limit (403/429), API outage... - ask the website instead.
        return _check_via_website(current_version, timeout)
    if not isinstance(data, dict) or not data.get("tag_name"):
        return _check_via_website(current_version, timeout)

    latest_version = str(data.get("tag_name", "")).strip()
    if not latest_version or _version_tuple(latest_version) <= _version_tuple(current_version):
        return None

    download_url = ""
    sha256 = ""
    for asset in data.get("assets", []):
        if str(asset.get("name", "")).lower().endswith(".exe"):
            download_url = asset.get("browser_download_url", "")
            sha256 = _parse_digest(asset.get("digest"))
            break
    if not download_url:
        return None

    return UpdateInfo(
        version=latest_version.lstrip("vV"), download_url=download_url, sha256=sha256
    )


def _latest_tag_from_website(timeout: float) -> str:
    """The tag /releases/latest redirects to, or '' if that fails. A HEAD
    request: only the final URL matters, not the page."""
    request = urllib.request.Request(
        RELEASES_WEB_LATEST_URL, headers={"User-Agent": USER_AGENT}, method="HEAD"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl()
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return ""
    match = _TAG_IN_PATH_RE.search(urllib.parse.urlsplit(final_url or "").path)
    if not match:
        return ""
    tag = urllib.parse.unquote(match.group(1))
    return tag if _VERSION_TAG_RE.match(tag) else ""


def _checksum_from_website(tag: str, timeout: float) -> str:
    """SHA-256 from the release's checksum file, or '' if it's missing or
    malformed (then the download is checked by length only, as when the API
    gives no digest)."""
    url = RELEASE_ASSET_URL.format(tag=tag, name=CHECKSUM_ASSET_NAME)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read(4096).decode("ascii", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return ""
    words = text.split()
    digest = words[0].lower() if words else ""
    return digest if _SHA256_HEX_RE.match(digest) else ""


def _check_via_website(current_version: str, timeout: float) -> UpdateInfo | None:
    tag = _latest_tag_from_website(timeout)
    if not tag or _version_tuple(tag) <= _version_tuple(current_version):
        return None
    return UpdateInfo(
        version=tag.lstrip("vV"),
        download_url=RELEASE_ASSET_URL.format(tag=tag, name=INSTALLER_ASSET_NAME),
        sha256=_checksum_from_website(tag, timeout),
    )


def _content_length(response) -> int | None:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        return int(headers.get("Content-Length"))
    except (TypeError, ValueError):
        return None


def download_installer(
    url: str, dest_path: Path, timeout: float = 120.0, expected_sha256: str = ""
) -> None:
    """Stream the installer to dest_path, then verify it before anyone runs it:
    the byte count must match Content-Length (catches a cut-off download), and
    the SHA-256 must match expected_sha256 when one is given. The installer
    runs elevated, so a file that fails either check is deleted, never kept.
    Raises UpdateError on any failure."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    hasher = hashlib.sha256()
    received = 0
    expected_length: int | None = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            expected_length = _content_length(response)
            with dest_path.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                    hasher.update(chunk)
                    received += len(chunk)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        dest_path.unlink(missing_ok=True)
        raise UpdateError(f"Failed to download the update: {exc}") from exc

    if expected_length is not None and received != expected_length:
        dest_path.unlink(missing_ok=True)
        raise UpdateError(
            f"The update download was incomplete ({received} of {expected_length} bytes)"
        )
    if expected_sha256 and hasher.hexdigest() != expected_sha256.lower():
        dest_path.unlink(missing_ok=True)
        raise UpdateError("The downloaded update failed its checksum check and was deleted")
