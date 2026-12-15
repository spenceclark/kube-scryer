"""Synthetic cluster facts for spike 5 (shaped like spike 4's kind fixtures, plus a crash loop).

These are both the tool results the model sees and the oracle generated programs are checked
against. Quantities stay raw Kubernetes strings on purpose (mixed units).
"""

from typing import Any

PODS: dict[str, list[dict[str, Any]]] = {
    "shop": [
        {
            "name": "web-6bd9c-47nhg",
            "owner": "web",
            "status": "Running",
            "ready": True,
            "restarts": 0,
        },
        {
            "name": "web-6bd9c-9shlf",
            "owner": "web",
            "status": "Running",
            "ready": True,
            "restarts": 0,
        },
        {
            "name": "web-6bd9c-xgp68",
            "owner": "web",
            "status": "Running",
            "ready": True,
            "restarts": 0,
        },
        {
            "name": "api-bf587-842kn",
            "owner": "api",
            "status": "Running",
            "ready": True,
            "restarts": 0,
        },
        {
            "name": "api-bf587-b79td",
            "owner": "api",
            "status": "Running",
            "ready": True,
            "restarts": 2,
        },
        {
            "name": "checkout-65cfc-8742r",
            "owner": "checkout",
            "status": "Running",
            "ready": False,
            "restarts": 0,
            "reason": "Readiness probe failed: connection refused",
        },
        {
            "name": "checkout-65cfc-b5z2r",
            "owner": "checkout",
            "status": "Running",
            "ready": False,
            "restarts": 0,
            "reason": "Readiness probe failed: connection refused",
        },
        {
            "name": "cart-7f9d8-q2x4z",
            "owner": "cart",
            "status": "CrashLoopBackOff",
            "ready": False,
            "restarts": 17,
            "reason": "Back-off restarting failed container",
        },
    ],
    "platform": [
        {
            "name": "metrics-agent-dd597-ks4sz",
            "owner": "metrics-agent",
            "status": "Running",
            "ready": True,
            "restarts": 0,
        },
        {
            "name": "queue-78646-ltwl8",
            "owner": "queue",
            "status": "Pending",
            "ready": False,
            "restarts": 0,
            "reason": "0/1 nodes are available: 1 Insufficient cpu",
        },
    ],
}

# Per-pod requests/limits per deployment; usage is unavailable (no metrics API) except where set.
WORKLOADS: dict[str, list[dict[str, Any]]] = {
    "shop": [
        {
            "name": "web",
            "replicas": 3,
            "cpu_request": "50m",
            "cpu_limit": "100m",
            "memory_request": "32Mi",
            "memory_limit": "64Mi",
        },
        {
            "name": "api",
            "replicas": 2,
            "cpu_request": "0.25",
            "cpu_limit": "500m",
            "memory_request": "256Mi",
            "memory_limit": "0.5Gi",
        },
        {
            "name": "checkout",
            "replicas": 2,
            "cpu_request": "100m",
            "cpu_limit": None,
            "memory_request": "64Mi",
            "memory_limit": None,
        },
        {
            "name": "cart",
            "replicas": 1,
            "cpu_request": "200m",
            "cpu_limit": "1",
            "memory_request": "128Mi",
            "memory_limit": "256Mi",
        },
    ],
    "platform": [
        {
            "name": "metrics-agent",
            "replicas": 1,
            "cpu_request": "50m",
            "cpu_limit": None,
            "memory_request": "64Mi",
            "memory_limit": None,
        },
        {
            "name": "queue",
            "replicas": 1,
            "cpu_request": "64",
            "cpu_limit": None,
            "memory_request": "128Mi",
            "memory_limit": None,
        },
    ],
}

SERVICES: dict[str, list[dict[str, Any]]] = {
    "shop": [
        {"name": "web", "ready_endpoints": 3, "not_ready_endpoints": 0},
        {"name": "checkout", "ready_endpoints": 0, "not_ready_endpoints": 2},
        {"name": "legacy", "ready_endpoints": 0, "not_ready_endpoints": 0},
        {"name": "api", "ready_endpoints": 2, "not_ready_endpoints": 0},
    ],
    "platform": [{"name": "queue", "ready_endpoints": 0, "not_ready_endpoints": 0}],
}
