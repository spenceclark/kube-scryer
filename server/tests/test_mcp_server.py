"""Downloading the Kubernetes MCP server, from a GitHub played by a transport."""

import argparse
import hashlib
import os
import stat
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest
from kubescryer import cli
from kubescryer.cluster import mcp_server
from kubescryer.cluster.client import KubeError
from kubescryer.cluster.mcp_server import Download, InstallError, download_for, install
from kubescryer.cluster.registry import ClusterRegistry
from kubescryer.cluster.session import ClusterSession
from kubescryer.config import Settings

PROGRAM = b"program" * 50_000
WANTED = Download("https://github.test/server", len(PROGRAM), hashlib.sha256(PROGRAM).hexdigest())


def answering(content: bytes = PROGRAM, status: int = 200) -> httpx2.MockTransport:
    """A release page that redirects to where the files are, as GitHub's does."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "github.test":
            return httpx2.Response(302, headers={"location": "https://files.test/server"})
        return httpx2.Response(status, content=content)

    return httpx2.MockTransport(handle)


def failing(error: Exception) -> httpx2.MockTransport:
    def handle(_request: httpx2.Request) -> httpx2.Response:
        raise error

    return httpx2.MockTransport(handle)


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [
        ("win32", "AMD64", "windows-amd64.exe"),
        ("win32", "ARM64", "windows-arm64.exe"),
        ("darwin", "arm64", "darwin-arm64"),
        ("darwin", "x86_64", "darwin-amd64"),
        ("linux", "x86_64", "linux-amd64"),
        ("linux", "aarch64", "linux-arm64"),
    ],
)
def test_each_computer_gets_its_own_file(system: str, machine: str, name: str) -> None:
    assert download_for(system, machine).url.endswith(f"/v0.2.0/kubernetes-mcp-server-{name}")


def test_a_computer_without_a_file_is_told_so() -> None:
    with pytest.raises(InstallError, match=r"linux-riscv64.*KS_MCP_BIN"):
        download_for("linux", "riscv64")


def test_it_is_saved_where_it_can_be_run(tmp_path: Path) -> None:
    path = tmp_path / "new" / "server"
    seen: list[tuple[int, int]] = []
    install(path, WANTED, lambda done, size: seen.append((done, size)), answering())
    assert path.read_bytes() == PROGRAM
    assert mcp_server.is_expected(path, WANTED)
    assert seen[-1] == (len(PROGRAM), len(PROGRAM))
    assert list(path.parent.iterdir()) == [path]
    if os.name != "nt":
        assert path.stat().st_mode & stat.S_IXUSR


@pytest.mark.parametrize(
    "content", [b"<html>Sign in to the proxy</html>", PROGRAM[:-1], PROGRAM + b"x", PROGRAM[::-1]]
)
def test_anything_else_is_thrown_away(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "server"
    path.write_bytes(b"old")
    with pytest.raises(InstallError, match="not the file KubeScryer expects"):
        install(path, WANTED, transport=answering(content))
    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    ("transport", "reason"),
    [
        (answering(status=403), "HTTP 403"),
        (failing(httpx2.ProxyError("http://me:hunter2@proxy")), "proxy refused"),
        (failing(httpx2.ConnectTimeout("hunter2")), "no answer in time"),
        (failing(httpx2.ConnectError("hunter2")), "HTTPS_PROXY"),
        (failing(httpx2.ConnectError("CERTIFICATE_VERIFY_FAILED hunter2")), "certificate"),
    ],
)
def test_a_failed_download_says_why_and_what_to_do(
    tmp_path: Path, transport: httpx2.MockTransport, reason: str
) -> None:
    with pytest.raises(InstallError, match=reason) as failure:
        install(tmp_path / "server", WANTED, transport=transport)
    assert WANTED.url in str(failure.value)
    assert str(tmp_path / "server") in str(failure.value)
    assert "hunter2" not in str(failure.value)
    assert not list(tmp_path.iterdir())


def test_a_proxy_of_an_unknown_kind_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "gopher://me:hunter2@proxy")
    with pytest.raises(InstallError, match="of a kind KubeScryer cannot use") as failure:
        install(tmp_path / "server", WANTED)
    assert "hunter2" not in str(failure.value)


def test_a_folder_that_cannot_be_written_is_named(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    with pytest.raises(InstallError, match="could not be written"):
        install(tmp_path / "file" / "server", WANTED, transport=answering())


class Downloads:
    """Stands in for the real download behind the command line."""

    def __init__(self) -> None:
        self.paths: list[Path] = []
        self.error: InstallError | None = None

    def install(self, path: Path, _wanted: Download, *_progress: object) -> None:
        self.paths.append(path)
        if self.error:
            raise self.error


@pytest.fixture
def downloads(monkeypatch: pytest.MonkeyPatch) -> Downloads:
    fake = Downloads()
    monkeypatch.setattr(mcp_server, "install", fake.install)
    monkeypatch.setattr(mcp_server, "download_for", lambda: WANTED)
    return fake


def prepare(settings: Settings) -> None:
    cli._prepare_mcp_server(settings)  # pyright: ignore[reportPrivateUsage]


def run_install(settings: Settings) -> None:
    cli._mcp_install(argparse.Namespace(), settings)  # pyright: ignore[reportPrivateUsage]


def test_starting_downloads_only_what_is_missing(
    settings: Settings, downloads: Downloads, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(settings)
    assert downloads.paths == [settings.mcp_binary]
    settings.mcp_binary.write_bytes(PROGRAM)
    capsys.readouterr()
    prepare(settings)
    assert capsys.readouterr().out == ""
    settings.mcp_binary.write_bytes(b"another version")
    prepare(settings)
    assert "kubescryer mcp install" in capsys.readouterr().out
    assert len(downloads.paths) == 1


def test_starting_goes_on_without_it(
    settings: Settings, downloads: Downloads, capsys: pytest.CaptureFixture[str]
) -> None:
    downloads.error = InstallError("no network")
    prepare(settings)
    assert "no network" in capsys.readouterr().err


def test_the_users_own_server_is_left_alone(
    settings: Settings, downloads: Downloads, capsys: pytest.CaptureFixture[str]
) -> None:
    own = replace(settings, own_mcp_binary=True)
    prepare(own)
    assert "no such file" in capsys.readouterr().err
    own.mcp_binary.write_bytes(b"my own build")
    prepare(own)
    with pytest.raises(SystemExit, match="does not replace"):
        run_install(own)
    assert not downloads.paths


def test_install_replaces_another_version(settings: Settings, downloads: Downloads) -> None:
    settings.mcp_binary.write_bytes(b"another version")
    run_install(settings)
    assert downloads.paths == [settings.mcp_binary]
    settings.mcp_binary.write_bytes(PROGRAM)
    run_install(settings)
    assert len(downloads.paths) == 1


async def test_a_question_without_it_names_the_command(settings: Settings) -> None:
    cluster = ClusterRegistry(settings.clusters_dir).all()[0]
    session = ClusterSession(cluster, settings.mcp_binary, settings.home / "mcp")
    with pytest.raises(KubeError, match="kubescryer mcp install"):
        async with session.mcp():
            pass
