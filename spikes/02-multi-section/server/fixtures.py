"""Deterministic Kubernetes-like fixtures for spike 2, plus the quantity parsing the tools use."""

from decimal import Decimal

from pydantic import BaseModel


class Deployment(BaseModel):
    namespace: str
    name: str
    desired_replicas: int
    available_replicas: int


class ContainerRequests(BaseModel):
    namespace: str
    pod: str
    cpu_request: str
    memory_request: str


class Service(BaseModel):
    namespace: str
    name: str
    ready_endpoints: int
    not_ready_endpoints: int
    selector: dict[str, str]


DEPLOYMENTS = [
    Deployment(namespace="shop", name="frontend", desired_replicas=3, available_replicas=3),
    Deployment(namespace="shop", name="checkout", desired_replicas=2, available_replicas=0),
    Deployment(namespace="shop", name="cart", desired_replicas=2, available_replicas=1),
    Deployment(
        namespace="platform", name="ingress-gateway", desired_replicas=2, available_replicas=2
    ),
    Deployment(
        namespace="platform", name="metrics-agent", desired_replicas=1, available_replicas=1
    ),
    Deployment(namespace="batch", name="report-worker", desired_replicas=4, available_replicas=4),
]

REQUESTS = [
    ContainerRequests(
        namespace="shop", pod="frontend-1", cpu_request="250m", memory_request="256Mi"
    ),
    ContainerRequests(
        namespace="shop", pod="frontend-2", cpu_request="250m", memory_request="256Mi"
    ),
    ContainerRequests(
        namespace="shop", pod="frontend-3", cpu_request="250m", memory_request="256Mi"
    ),
    ContainerRequests(namespace="shop", pod="cart-1", cpu_request="0.5", memory_request="512Mi"),
    ContainerRequests(namespace="platform", pod="gw-1", cpu_request="1", memory_request="1Gi"),
    ContainerRequests(namespace="platform", pod="gw-2", cpu_request="1", memory_request="1Gi"),
    ContainerRequests(
        namespace="platform", pod="metrics-1", cpu_request="100m", memory_request="128Mi"
    ),
    ContainerRequests(namespace="batch", pod="report-1", cpu_request="2", memory_request="4Gi"),
    ContainerRequests(namespace="batch", pod="report-2", cpu_request="2", memory_request="4Gi"),
    ContainerRequests(namespace="batch", pod="report-3", cpu_request="2", memory_request="4Gi"),
    ContainerRequests(namespace="batch", pod="report-4", cpu_request="2", memory_request="4Gi"),
]

SERVICES = [
    Service(
        namespace="shop",
        name="frontend",
        ready_endpoints=3,
        not_ready_endpoints=0,
        selector={"app": "frontend"},
    ),
    Service(
        namespace="shop",
        name="checkout",
        ready_endpoints=0,
        not_ready_endpoints=2,
        selector={"app": "checkout"},
    ),
    Service(
        namespace="shop",
        name="legacy-search",
        ready_endpoints=0,
        not_ready_endpoints=0,
        selector={"app": "search-v1"},
    ),
    Service(
        namespace="platform",
        name="gateway",
        ready_endpoints=2,
        not_ready_endpoints=0,
        selector={"app": "gateway"},
    ),
]


def cpu_millicores(quantity: str) -> int:
    """Parse a Kubernetes CPU quantity ("250m", "0.5", "2") into millicores."""
    if quantity.endswith("m"):
        return int(quantity[:-1])
    return int(Decimal(quantity) * 1000)


_MEMORY_UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40}


def memory_mib(quantity: str) -> float:
    """Parse a binary-suffixed Kubernetes memory quantity into MiB."""
    for suffix, factor in _MEMORY_UNITS.items():
        if quantity.endswith(suffix):
            return int(quantity[: -len(suffix)]) * factor / 2**20
    return int(quantity) / 2**20
