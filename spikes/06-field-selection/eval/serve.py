"""The real app for one arm of the comparison, recording every request to the model provider.

    python serve.py ARM PORT      (run.py starts these)

Recordings go to .local/ARM/requests.jsonl. They hold the test cluster's synthetic data only.
"""

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from kubescryer import agent
from kubescryer.api import create_app
from kubescryer.config import Settings, read_env
from kubescryer.tools import RunDeps
from pydantic_ai import RunContext
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset

LOCAL = Path(__file__).resolve().parents[1] / ".local"
MODEL = "claude-sonnet-5"
# The tools that answer one kind of question with ready-made rows. The "generic" arms go without.
TYPED = {
    "workload_health",
    "list_pods",
    "workload_resources",
    "pod_usage",
    "service_endpoints",
    "node_health",
}


@dataclass(frozen=True)
class Arm:
    field_selection: bool
    typed_tools: bool


ARMS = {
    "off": Arm(field_selection=False, typed_tools=True),  # the app as it is
    "on": Arm(field_selection=True, typed_tools=True),  # the app with the setting on
    "generic-off": Arm(field_selection=False, typed_tools=False),
    "generic-on": Arm(field_selection=True, typed_tools=False),
}


def without_typed(build: Any) -> Any:
    def keep(_ctx: RunContext[RunDeps], tool: ToolDefinition) -> bool:
        return tool.name not in TYPED

    def built() -> AbstractToolset[RunDeps]:
        return build().filtered(keep)

    return built


class Recorder(httpx2.AsyncHTTPTransport):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/messages"):
            with self.path.open("a", encoding="utf-8") as file:
                body = json.loads(await request.aread())
                file.write(json.dumps({"t": time.time(), "body": body}) + "\n")
        return await super().handle_async_request(request)


def main() -> None:
    name, port = sys.argv[1], int(sys.argv[2])
    arm = ARMS[name]
    home = LOCAL / name
    settings = Settings(home=home, port=port, field_selection=arm.field_selection)
    if not arm.typed_tools:
        agent.build_toolset = without_typed(agent.build_toolset)
        agent.build_field_toolset = without_typed(agent.build_field_toolset)
    http = httpx2.AsyncClient(
        transport=Recorder(home / "requests.jsonl"), timeout=httpx2.Timeout(300, connect=10)
    )
    model = AnthropicModel(
        MODEL, provider=AnthropicProvider(api_key=read_env("ANTHROPIC_API_KEY"), http_client=http)
    )
    uvicorn.run(create_app(settings, model), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
