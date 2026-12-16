"""What a collector receives for one question, written to evidence/trace.json.

uv run --project server python spikes/07-inference-inspector/eval/trace.py
"""

import asyncio
import json
import threading
from dataclasses import replace
from typing import Any

import httpx
import uvicorn
from bench import LOCAL, OUT, PORT, ask
from fakes import FakeProvider, cluster
from google.protobuf.json_format import MessageToDict
from kubescryer.api import create_app
from serve import prepare
from tests.test_inspector import Collector


async def main() -> None:
    collector = Collector()
    threading.Thread(target=collector.server.serve_forever, daemon=True).start()
    settings = replace(
        prepare(LOCAL / "trace", FakeProvider(0.3, 0.01), PORT), otlp_endpoint=collector.url
    )
    app = create_app(settings, connect=cluster().session)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    serving = asyncio.create_task(server.serve())
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=60) as client:
        while not server.started:  # noqa: ASYNC110 (uvicorn has no event for it)
            await asyncio.sleep(0.05)
        await client.get("/")  # sets the cookie
        await ask(client, "content")  # captured content must not be exported either
    server.should_exit = True
    await serving
    spans: list[dict[str, Any]] = [MessageToDict(span) for span in collector.spans()]
    path = OUT.with_name("trace.json")
    path.write_text(json.dumps(spans, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    asyncio.run(main())
