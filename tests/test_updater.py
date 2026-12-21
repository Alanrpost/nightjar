import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import updater


def _fake_response(payload_json: bytes):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return payload_json

    return FakeResponse()


def test_check_for_update_finds_newer_release(monkeypatch):
    payload = (
        b'{"tag_name": "v1.2.0", "assets": ['
        b'{"name": "Nightjar-Setup.exe", "browser_download_url": "https://example.com/setup.exe"}'
        b"]}"
    )
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: _fake_response(payload)
    )

    info = updater.check_for_update("1.1.0")
    assert info is not None
    assert info.version == "1.2.0"
    assert info.download_url == "https://example.com/setup.exe"


def test_check_for_update_returns_none_when_up_to_date(monkeypatch):
    payload = b'{"tag_name": "v1.1.0", "assets": []}'
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: _fake_response(payload)
    )

    assert updater.check_for_update("1.1.0") is None
    assert updater.check_for_update("1.2.0") is None


def test_check_for_update_returns_none_without_exe_asset(monkeypatch):
    payload = b'{"tag_name": "v1.2.0", "assets": [{"name": "notes.txt"}]}'
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: _fake_response(payload)
    )

    assert updater.check_for_update("1.1.0") is None


def test_check_for_update_swallows_network_errors(monkeypatch):
    def raise_error(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(updater.urllib.request, "urlopen", raise_error)

    assert updater.check_for_update("1.1.0") is None


def test_download_installer_writes_file(tmp_path, monkeypatch):
    content = b"binary-content"

    class ChunkedFakeResponse:
        def __init__(self):
            self._remaining = content

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            chunk, self._remaining = self._remaining[:size], self._remaining[size:]
            return chunk

    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: ChunkedFakeResponse()
    )

    dest = tmp_path / "Nightjar-Setup-1.2.0.exe"
    updater.download_installer("https://example.com/setup.exe", dest)
    assert dest.read_bytes() == content


def test_download_installer_cleans_up_on_failure(tmp_path, monkeypatch):
    def raise_error(*a, **k):
        raise OSError("connection reset")

    monkeypatch.setattr(updater.urllib.request, "urlopen", raise_error)

    dest = tmp_path / "Nightjar-Setup-1.2.0.exe"
    with pytest.raises(updater.UpdateError):
        updater.download_installer("https://example.com/setup.exe", dest)
    assert not dest.exists()


# --- integrity checks --------------------------------------------------------

import hashlib  # noqa: E402

INSTALLER = b"pretend-installer-bytes" * 1000
INSTALLER_SHA = hashlib.sha256(INSTALLER).hexdigest()


def _installer_response(body: bytes, content_length: int | None):
    class Response:
        def __init__(self):
            self._remaining = body
            self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            chunk, self._remaining = self._remaining[:size], self._remaining[size:]
            return chunk

    return Response()


def test_check_for_update_reads_sha256_digest(monkeypatch):
    payload = (
        b'{"tag_name": "v9.0.0", "assets": [{"name": "Nightjar-Setup.exe", '
        b'"browser_download_url": "https://example.com/setup.exe", '
        b'"digest": "sha256:' + INSTALLER_SHA.upper().encode() + b'"}]}'
    )
    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *a, **k: _fake_response(payload))
    info = updater.check_for_update("1.0.0")
    assert info.sha256 == INSTALLER_SHA


def test_check_for_update_ignores_malformed_digest(monkeypatch):
    payload = (
        b'{"tag_name": "v9.0.0", "assets": [{"name": "Nightjar-Setup.exe", '
        b'"browser_download_url": "https://example.com/setup.exe", "digest": "md5:abc"}]}'
    )
    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *a, **k: _fake_response(payload))
    assert updater.check_for_update("1.0.0").sha256 == ""


def test_download_accepts_matching_checksum_and_length(tmp_path, monkeypatch):
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        lambda *a, **k: _installer_response(INSTALLER, len(INSTALLER)),
    )
    dest = tmp_path / "setup.exe"
    updater.download_installer("https://example.com/setup.exe", dest, expected_sha256=INSTALLER_SHA)
    assert dest.read_bytes() == INSTALLER


def test_download_rejects_and_deletes_on_checksum_mismatch(tmp_path, monkeypatch):
    tampered = INSTALLER[:-1] + b"!"
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        lambda *a, **k: _installer_response(tampered, len(tampered)),
    )
    dest = tmp_path / "setup.exe"
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.download_installer("https://example.com/setup.exe", dest, expected_sha256=INSTALLER_SHA)
    assert not dest.exists()


def test_download_rejects_and_deletes_truncated_file(tmp_path, monkeypatch):
    cut = INSTALLER[: len(INSTALLER) // 2]
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        lambda *a, **k: _installer_response(cut, len(INSTALLER)),
    )
    dest = tmp_path / "setup.exe"
    with pytest.raises(updater.UpdateError, match="incomplete"):
        updater.download_installer("https://example.com/setup.exe", dest)
    assert not dest.exists()


def test_download_without_digest_still_succeeds(tmp_path, monkeypatch):
    # No digest from GitHub must not block updates - only the length is checked.
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: _installer_response(INSTALLER, None)
    )
    dest = tmp_path / "setup.exe"
    updater.download_installer("https://example.com/setup.exe", dest, expected_sha256="")
    assert dest.read_bytes() == INSTALLER


# --- website fallback (API rate-limited) -------------------------------------

import urllib.error  # noqa: E402


class _WebResponse:
    def __init__(self, final_url: str = "", body: bytes = b""):
        self._final_url = final_url
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._final_url

    def read(self, size=-1):
        return self._body if size < 0 else self._body[:size]


def _rate_limited_api(latest_url: str, checksum_body: bytes | None, seen: list | None = None):
    """urlopen stand-in: the API answers 403, the website answers."""

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        if seen is not None:
            seen.append((request.get_method(), url))
        if url == updater.RELEASES_API_URL:
            raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
        if url == updater.RELEASES_WEB_LATEST_URL:
            return _WebResponse(final_url=latest_url)
        if url.endswith(updater.CHECKSUM_ASSET_NAME):
            if checksum_body is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return _WebResponse(body=checksum_body)
        raise AssertionError(f"unexpected request {url}")

    return fake_urlopen


def test_rate_limited_api_falls_back_to_website(monkeypatch):
    seen = []
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        _rate_limited_api(
            "https://github.com/Alanrpost/nightjar/releases/tag/v9.0.1",
            f"{INSTALLER_SHA}  Nightjar-Setup.exe\n".encode(),
            seen,
        ),
    )
    info = updater.check_for_update("1.4.10")
    assert info is not None
    assert info.version == "9.0.1"
    assert info.download_url == (
        "https://github.com/Alanrpost/nightjar/releases/download/v9.0.1/Nightjar-Setup.exe"
    )
    assert info.sha256 == INSTALLER_SHA
    # Only the redirect matters, so the page itself is not downloaded.
    assert ("HEAD", updater.RELEASES_WEB_LATEST_URL) in seen


def test_website_fallback_up_to_date(monkeypatch):
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        _rate_limited_api("https://github.com/Alanrpost/nightjar/releases/tag/v1.4.10", None),
    )
    assert updater.check_for_update("1.4.10") is None
    assert updater.check_for_update("1.4.11") is None


def test_website_fallback_without_checksum_file(monkeypatch):
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        _rate_limited_api("https://github.com/Alanrpost/nightjar/releases/tag/v1.5.0", None),
    )
    info = updater.check_for_update("1.4.10")
    assert info is not None and info.version == "1.5.0"
    assert info.sha256 == ""  # length-only check, as with a missing API digest


def test_website_fallback_ignores_garbage_checksum(monkeypatch):
    monkeypatch.setattr(
        updater.urllib.request, "urlopen",
        _rate_limited_api(
            "https://github.com/Alanrpost/nightjar/releases/tag/v1.5.0", b"<html>Not here</html>"
        ),
    )
    assert updater.check_for_update("1.4.10").sha256 == ""


@pytest.mark.parametrize(
    "final_url",
    [
        "https://github.com/Alanrpost/nightjar/releases",  # no releases yet
        "https://github.com/login?return_to=/releases/latest",
        "https://github.com/Alanrpost/nightjar/releases/tag/nightly-build",
        "https://github.com/Alanrpost/nightjar/releases/tag/v1.5.0%2F..%2Fevil",
    ],
)
def test_website_fallback_rejects_unexpected_redirects(monkeypatch, final_url):
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", _rate_limited_api(final_url, None)
    )
    assert updater.check_for_update("1.4.10") is None


def test_api_answer_without_tag_uses_website(monkeypatch):
    def fake_urlopen(request, timeout=None):
        if request.full_url == updater.RELEASES_API_URL:
            return _fake_response(b'{"message": "Not Found"}')
        if request.full_url == updater.RELEASES_WEB_LATEST_URL:
            return _WebResponse(final_url="https://github.com/Alanrpost/nightjar/releases/tag/v2.0.0")
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
    assert updater.check_for_update("1.4.10").version == "2.0.0"
