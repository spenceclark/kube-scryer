"""Where the app runs and what it uses, from the environment. Nothing here is a secret.

What the user chooses on the Settings page is in the database: see `Preferences` in storage.py.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from kubescryer.inspector.records import Limits

WEB = Path(__file__).resolve().parent / "web"  # built by `npm run build`, not in git
MCP_SERVER = "kubernetes-mcp-server.exe" if os.name == "nt" else "kubernetes-mcp-server"


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ[name]).expanduser() if os.environ.get(name) else default


@dataclass(frozen=True)
class Settings:
    """Where things live and which model to use.

    `home` holds the database and the registered clusters. KubeScryer never reads
    `~/.kube/config`: a cluster exists for the app only after `kubescryer clusters add`.
    """

    home: Path = field(default_factory=lambda: _env_path("KS_HOME", Path.home() / ".kubescryer"))
    # PROVIDER:MODEL, until the user chooses on the Settings page.
    model: str = field(
        default_factory=lambda: os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")
    )
    web_dist: Path = field(default_factory=lambda: _env_path("KS_WEB_DIST", WEB))
    mcp_binary: Path = field(
        default_factory=lambda: _env_path(
            "KS_MCP_BIN", Path.home() / ".kubescryer" / "bin" / MCP_SERVER
        )
    )
    # With KS_MCP_BIN the user brings their own, which KubeScryer never replaces.
    own_mcp_binary: bool = field(default_factory=lambda: bool(os.environ.get("KS_MCP_BIN")))
    field_selection: bool = False  # until the user chooses on the Settings page
    # Where to send traces while the inspector is on, without any content. Unset: nowhere.
    otlp_endpoint: str | None = field(
        default_factory=lambda: os.environ.get("KS_OTLP_ENDPOINT") or None
    )
    inspector_limits: Limits = field(default_factory=Limits)
    host: str = "127.0.0.1"
    port: int = field(default_factory=lambda: int(os.environ.get("KS_PORT", "8765")))

    @property
    def database(self) -> Path:
        return self.home / "kubescryer.db"

    @property
    def clusters_dir(self) -> Path:
        return self.home / "clusters"


def read_env(name: str) -> str | None:
    """An environment variable. On Windows also one that was set after this process's shell started,
    which would otherwise look like a missing key."""
    if value := os.environ.get(name):
        return value
    if os.name != "nt":
        return None
    import winreg  # noqa: PLC0415  (Windows only)

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value if isinstance(value, str) and value else None
