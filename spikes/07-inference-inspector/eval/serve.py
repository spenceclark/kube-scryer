"""The real app on the made-up cluster and provider, to look at in a browser.

uv run --project server python spikes/07-inference-inspector/eval/serve.py PORT
"""

import os
import shutil
import sys
from pathlib import Path

import uvicorn
from fakes import FakeProvider, cluster
from kubescryer.api import create_app
from kubescryer.config import Settings
from kubescryer.inference import Inference
from kubescryer.storage import Store
from tests.conftest import kubeconfig

LOCAL = Path(__file__).resolve().parents[1] / ".local"


def prepare(home: Path, provider: FakeProvider, port: int, fields: bool = True) -> Settings:
    """An empty home with one cluster, the fake provider chosen and the inspector on."""
    shutil.rmtree(home, ignore_errors=True)
    (home / "clusters").mkdir(parents=True)
    (home / "clusters" / "demo.kubeconfig").write_text(kubeconfig("demo"), encoding="utf-8")
    os.environ["FAKE_TOKEN"] = "made-up-token"
    settings = Settings(home=home, port=port, field_selection=fields)
    store = Store(settings.database)
    chosen = Inference(
        provider="anthropic", endpoint=provider.url, token_env="FAKE_TOKEN", model="claude-sonnet-5"
    )
    store.set_inference(chosen)
    store.acknowledge("demo", chosen.label)
    store.set_preference("inspector", True)
    return settings


def main() -> None:
    port = int(sys.argv[1])
    settings = prepare(LOCAL / "browser", FakeProvider(0.8, 0.03), port)
    app = create_app(settings, connect=cluster().session)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
