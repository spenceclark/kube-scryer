"""Launch kubernetes-mcp-server pinned to the disposable kind cluster, never the real kubeconfig.

Three layers keep the server away from ~/.kube/config:
1. The TOML config sets `kubeconfig` to a spike file.
2. The child gets a minimal env with KUBECONFIG set to the same file, and HOME/USERPROFILE
   pointed at an empty sandbox folder, so no default ~/.kube/config can be found.
3. `assert_kind_only` refuses to start unless that kubeconfig holds only kind contexts.
"""

from __future__ import annotations

import os
from pathlib import Path

from mcp.client.stdio import StdioServerParameters

SPIKE = Path(__file__).resolve().parent.parent
BIN = SPIKE / "bin" / "kubernetes-mcp-server.exe"
CLUSTER = SPIKE / "cluster"
SERVER = SPIKE / "server"
SANDBOX_HOME = SERVER / ".sandbox-home"

PROFILES = {
    # name: (config TOML, kubeconfig it must point at)
    "reader": (SERVER / "reader.toml", CLUSTER / "reader.kubeconfig"),
    "admin-guarded": (SERVER / "admin-guarded.toml", CLUSTER / "admin.kubeconfig"),
    "reader-yaml": (SERVER / "reader-yaml.toml", CLUSTER / "reader.kubeconfig"),
    "reader-nofilter": (SERVER / "reader-nofilter.toml", CLUSTER / "reader.kubeconfig"),
}


def assert_kind_only(kubeconfig: Path) -> None:
    text = kubeconfig.read_text(encoding="utf-8")
    contexts = [
        line.split(":", 1)[1].strip()
        for line in text.splitlines()
        if line.strip().startswith("- name:") or line.strip().startswith("name:")
    ]
    if "do-ams3-tally" in text or not any("kind-kubescryer" in c for c in contexts):
        raise SystemExit(f"refusing to start: {kubeconfig} is not the kind-only kubeconfig")


def server_params(profile: str) -> StdioServerParameters:
    config, kubeconfig = PROFILES[profile]
    assert_kind_only(kubeconfig)
    if str(kubeconfig).replace("\\", "/") not in config.read_text(encoding="utf-8"):
        raise SystemExit(f"refusing to start: {config} does not point at {kubeconfig}")
    SANDBOX_HOME.mkdir(exist_ok=True)
    env = {
        "KUBECONFIG": str(kubeconfig),
        "HOME": str(SANDBOX_HOME),
        "USERPROFILE": str(SANDBOX_HOME),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\WINDOWS"),
        "TEMP": os.environ.get("TEMP", ""),
    }
    return StdioServerParameters(command=str(BIN), args=["--config", str(config)], env=env)
