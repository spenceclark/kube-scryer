import base64
import json
from pathlib import Path
from typing import Any

import pytest
from kubescryer.config import Settings


def kubeconfig(name: str, **user: str) -> str:
    return json.dumps(
        {
            "clusters": [
                {
                    "name": "c",
                    "cluster": {
                        "server": "https://127.0.0.1:1",
                        "certificate-authority-data": base64.b64encode(b"ca").decode(),
                    },
                }
            ],
            "users": [{"name": "u", "user": user or {"token": "t"}}],
            "contexts": [{"name": name, "context": {"cluster": "c", "user": "u"}}],
        }
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    clusters = tmp_path / "clusters"
    clusters.mkdir()
    (clusters / "demo.kubeconfig").write_text(kubeconfig("demo"), encoding="utf-8")
    return Settings(
        home=tmp_path, web_dist=tmp_path / "none", mcp_binary=tmp_path / "none", port=8765
    )


def sse_events(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
