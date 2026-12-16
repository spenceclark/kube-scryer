"""Application settings. Everything comes from the environment; nothing here is a secret."""

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
MCP_SERVER = "kubernetes-mcp-server.exe" if os.name == "nt" else "kubernetes-mcp-server"


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ[name]).expanduser() if os.environ.get(name) else default


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Where things live and which model to use.

    `home` holds the database and the registered clusters. KubeScryer never reads
    `~/.kube/config`: a cluster exists for the app only after `kubescryer clusters add`.
    """

    home: Path = field(default_factory=lambda: _env_path("KS_HOME", Path.home() / ".kubescryer"))
    model: str = field(
        default_factory=lambda: os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")
    )
    web_dist: Path = field(default_factory=lambda: _env_path("KS_WEB_DIST", REPO / "web" / "dist"))
    mcp_binary: Path = field(
        default_factory=lambda: _env_path(
            "KS_MCP_BIN", Path.home() / ".kubescryer" / "bin" / MCP_SERVER
        )
    )
    # Experimental (spikes/06-field-selection): the model names the fields it needs.
    field_selection: bool = field(default_factory=lambda: _env_flag("KS_SCHEMA_FIELD_SELECTION"))
    host: str = "127.0.0.1"
    port: int = field(default_factory=lambda: int(os.environ.get("KS_PORT", "8765")))

    @property
    def database(self) -> Path:
        return self.home / "kubescryer.db"

    @property
    def clusters_dir(self) -> Path:
        return self.home / "clusters"


def load_user_api_key() -> None:
    """On Windows, pick up ANTHROPIC_API_KEY from the user environment if this shell lacks it.

    A shell started before the variable was set does not see it, which looks like a missing key.
    """
    if os.environ.get("ANTHROPIC_API_KEY") or os.name != "nt":
        return
    import winreg  # noqa: PLC0415  (Windows only)

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "ANTHROPIC_API_KEY")
    except OSError:
        return
    if isinstance(value, str) and value:
        os.environ["ANTHROPIC_API_KEY"] = value
