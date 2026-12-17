"""Getting the Kubernetes MCP server, a separate program that KubeScryer runs to read a cluster.

It comes from its own GitHub release. The sha256 of every file is kept here, so what is run is the
exact version KubeScryer was tested with, whatever happens to that release later.
"""

import hashlib
import os
import platform
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import httpx2

VERSION = "0.2.0"
RELEASE = f"https://github.com/containers/kubernetes-mcp-server/releases/download/v{VERSION}"
# Size and sha256 by system and processor, as shown on the release page.
FILES: dict[str, tuple[int, str]] = {
    "darwin-amd64": (
        91812240,
        "079d49ec1ab800dd3df0c3cc344fdf35d4b49ff8f22dfb2c81d1aa28eb76d3ac",
    ),
    "darwin-arm64": (
        86617554,
        "f3c10b5b0133d68496400631379d298cf45b33259f0c9fb7c95f4aad4f8b97a3",
    ),
    "linux-amd64": (
        89739426,
        "cac9b4475bc94d2ba40041b9c1fc828459ad8bbc77c8b1d3804f4ed6a3ef2e61",
    ),
    "linux-arm64": (
        83951778,
        "72b1c54c4781d291451daac7bde86b1aa3a1a6754563f4e0531e875c593f3705",
    ),
    "linux-ppc64le": (
        88604834,
        "23e94e9aca481ea1c00642efdf9c85e29e323040b3adffa95f2eef12df603f8c",
    ),
    "linux-s390x": (
        92143778,
        "199fdc30d14994948e6fd5ec190fda4c96fb2c180b6d89639a761130419a5d90",
    ),
    "windows-amd64": (
        91786240,
        "c4b1666e472652314683a96a2683d63463c98c1acbdaf564a9b6874bf9794f89",
    ),
    "windows-arm64": (
        84803072,
        "6e3efc4902526886960584fbeabf279e58300600d85bdb50ebadd41d5528ea1c",
    ),
}
SYSTEMS = {"win32": "windows"}  # the others have the same name in Python as in the release
PROCESSORS = {"x86_64": "amd64", "aarch64": "arm64"}

type Progress = Callable[[int, int], None]  # bytes so far, bytes in all


class InstallError(Exception):
    """Why there is no Kubernetes MCP server now, and what the user can do about it."""


@dataclass(frozen=True)
class Download:
    url: str
    size: int
    sha256: str


def download_for(system: str = sys.platform, machine: str | None = None) -> Download:
    """The file for this computer."""
    processor = (machine or platform.machine()).lower()
    name = f"{SYSTEMS.get(system, system)}-{PROCESSORS.get(processor, processor)}"
    if name not in FILES:
        raise InstallError(
            f"There is no Kubernetes MCP server v{VERSION} to download for {name}. "
            "Build it yourself and set KS_MCP_BIN to where it is."
        )
    size, sha256 = FILES[name]
    suffix = ".exe" if system == "win32" else ""
    return Download(f"{RELEASE}/kubernetes-mcp-server-{name}{suffix}", size, sha256)


def is_expected(path: Path, wanted: Download) -> bool:
    """Whether this is the very file KubeScryer would download."""
    if not path.is_file() or path.stat().st_size != wanted.size:
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == wanted.sha256


def install(
    path: Path,
    wanted: Download,
    progress: Progress = lambda _done, _size: None,
    transport: httpx2.BaseTransport | None = None,
) -> None:
    """Download it to `path`. Until all of it is there and checked, `path` stays as it was."""
    part = path.with_name(f"{path.name}.{os.getpid()}.part")
    by_hand = (
        f"You can also download {wanted.url} yourself, save it as {path} and make it executable."
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        found = _fetch(wanted, part, progress, transport)
        if found != wanted.sha256:
            raise InstallError(
                f"What came from {wanted.url} is not the file KubeScryer expects, so it was "
                "deleted. A proxy may have answered with a page of its own. "
                f"Expected sha256 {wanted.sha256}, got {found}."
            )
        part.chmod(0o755)
        part.replace(path)
    except (httpx2.HTTPError, httpx2.InvalidURL, ImportError, ValueError) as e:
        raise InstallError(
            f"The Kubernetes MCP server could not be downloaded: {_reason(e)}. {by_hand}"
        ) from e
    except OSError as e:
        raise InstallError(f"{path} could not be written: {e.strerror or e}.") from e
    finally:
        with suppress(OSError):  # or it would hide why this failed
            part.unlink()


def _fetch(
    wanted: Download, part: Path, progress: Progress, transport: httpx2.BaseTransport | None
) -> str:
    """Save the file as `part` and return its sha256."""
    digest = hashlib.sha256()
    done = 0
    # Unlike a cluster, GitHub may only be reachable through the proxy this computer is set up with,
    # and that proxy's certificate is in the system's store, which httpx2 uses.
    with (
        httpx2.Client(transport=transport, timeout=30, follow_redirects=True) as client,
        client.stream("GET", wanted.url) as response,
        part.open("wb") as file,
    ):
        response.raise_for_status()
        for chunk in response.iter_bytes():
            file.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if done > wanted.size:
                break  # not our file, whatever else is coming
            progress(done, wanted.size)
    return digest.hexdigest()


def _reason(error: Exception) -> str:
    """In our own words, because the error's can hold the proxy's address and password."""
    if isinstance(error, httpx2.HTTPStatusError):
        return f"the answer was HTTP {error.response.status_code}"
    if not isinstance(error, httpx2.HTTPError):
        return "the proxy this computer is set up with is of a kind KubeScryer cannot use"
    if "CERTIFICATE_VERIFY_FAILED" in str(error):
        return "the certificate is not one this computer trusts"
    if isinstance(error, httpx2.ProxyError):
        return "the proxy refused the connection"
    if isinstance(error, httpx2.TimeoutException):
        return "there was no answer in time"
    return "GitHub could not be reached. If you need a proxy, set HTTPS_PROXY"
