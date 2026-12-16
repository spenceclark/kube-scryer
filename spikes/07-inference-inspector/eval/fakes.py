"""A made-up cluster and a made-up model provider, so nothing here costs money or needs a cluster.

The provider is a real HTTP server that answers like the Anthropic API, always the same way: look up
the pods, look up the images by field, then write one program. Its delays are fixed.
"""

import json
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "server"))

from tests.fake_cluster import deployment
from tests.field_cluster import FieldCluster, pod

type Json = dict[str, Any]

WORKLOADS = {"cart": 6, "checkout": 8, "search": 10, "web": 16}
BROKEN = {"checkout-2": "CrashLoopBackOff", "search-7": "ImagePullBackOff"}


def _pod(owner: str, number: int) -> Json:
    name = f"{owner}-{number}"
    item = pod(name)
    item["metadata"] |= {
        "labels": {"app": owner},
        "annotations": {"example.test/team": "storefront"},
        "ownerReferences": [{"kind": "ReplicaSet", "name": f"{owner}-5f6d8", "controller": True}],
    }
    main = {
        "name": "main",
        "image": f"registry.example.test/{owner}:1.{number % 3}",
        "env": [{"name": "LOG_LEVEL", "value": "info"}],
        "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}},
    }
    item["spec"] = {"nodeName": f"node-{number % 3 + 1}", "containers": [main]}
    reason = BROKEN.get(name)
    state: Json = {"waiting": {"reason": reason}} if reason else {"running": {}}
    status = {"name": "main", "restartCount": 7 if reason else 0, "ready": not reason}
    item["status"] = {"phase": "Running", "containerStatuses": [status | {"state": state}]}
    return item


def cluster() -> FieldCluster:
    made = FieldCluster()
    made.namespaces = ["shop"]
    made.objects |= {
        "pods": [_pod(owner, n) for owner, count in WORKLOADS.items() for n in range(count)],
        "deployments": [
            deployment(o, "shop", c - (o in {"checkout", "search"}), c)
            for o, c in WORKLOADS.items()
        ],
    }
    return made


def program() -> str:
    pods = [
        {"name": n, "status": s, "ready": False, "restarts": 7, "owner": n.rpartition("-")[0]}
        for n, s in BROKEN.items()
    ] + [
        {"name": f"cart-{n}", "status": "Running", "ready": True, "restarts": 0, "owner": "cart"}
        for n in range(6)
    ]
    names = json.dumps(list(WORKLOADS))
    counts = json.dumps(list(WORKLOADS.values()))
    return "\n".join(
        [
            "root = Card([head, pods, table])",
            'head = CardHeader("2 of 40 pods in shop are not ready", "checkout and search")',
            f'pods = PodGrid({json.dumps(pods)}, "Pods with problems, and cart")',
            f'table = Table([Col("Workload", {names}), Col("Pods", {counts}, "number")])',
        ]
    )


CALLS: list[tuple[str, Json]] = [
    ("list_pods", {}),
    ("list_resources", {"kind": "Pod", "fields": ["spec.containers[].image"]}),
]


def _turn(body: Json) -> int:
    """How many tool results came after the last question."""
    turn = 0
    for message in body["messages"]:
        blocks: list[Json] = message["content"] if isinstance(message["content"], list) else []
        results = sum(b["type"] == "tool_result" for b in blocks)
        turn = turn + results if results else 0 if message["role"] == "user" else turn
    return turn


def _events(body: Json) -> Iterator[Json]:
    turn = _turn(body)
    offered = {t["name"]: t for t in body["tools"]}
    if turn < len(CALLS):
        name, arguments = CALLS[turn]
        if name == "list_resources" and "fields" not in str(offered[name]):
            name, arguments = "workload_health", {"show": "all"}  # without field selection
        block: Json = {"type": "tool_use", "id": f"toolu_{turn}", "name": name, "input": {}}
        pieces = [{"type": "input_json_delta", "partial_json": json.dumps(arguments)}]
        stop = "tool_use"
    else:
        block, stop, text = {"type": "text", "text": ""}, "end_turn", program()
        pieces = [{"type": "text_delta", "text": text[i : i + 24]} for i in range(0, len(text), 24)]
    size = len(json.dumps(body)) // 4  # a rough token count
    start = {"id": "m", "type": "message", "role": "assistant", "model": body["model"]}
    start |= {"content": [], "stop_reason": None, "stop_sequence": None}
    usage = {"input_tokens": size, "output_tokens": 1}
    yield {"type": "message_start", "message": start | {"usage": usage}}
    yield {"type": "content_block_start", "index": 0, "content_block": block}
    for piece in pieces:
        yield {"type": "content_block_delta", "index": 0, "delta": piece}
    yield {"type": "content_block_stop", "index": 0}
    delta = {"stop_reason": stop, "stop_sequence": None}
    yield {"type": "message_delta", "delta": delta, "usage": {"output_tokens": len(pieces) * 6}}
    yield {"type": "message_stop"}


class FakeProvider:
    def __init__(self, think: float, between: float) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                time.sleep(think)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for event in _events(body):
                    if event["type"] == "content_block_delta" and between:
                        time.sleep(between)
                    line = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    self.wfile.write(line.encode())
                    self.wfile.flush()

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
