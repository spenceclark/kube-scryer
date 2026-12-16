"""What one tool call read and what it decided, in numbers and fixed words."""

import re
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from opentelemetry.trace import Span
from pydantic_core import to_json

type Decision = Literal["allowed", "not_shared", "over_budget", "failed"]

# Lists of kinds and schemas: the same in most clusters, and not what a question is about.
_DISCOVERY = re.compile(r"/api/v1|/apis(/[^/]+){0,2}|/openapi/.*")

# A custom kind can be named after anything, such as a product nobody should know about yet.
KINDS = frozenset(
    {
        "ClusterRole",
        "ClusterRoleBinding",
        "ConfigMap",
        "CronJob",
        "DaemonSet",
        "Deployment",
        "Endpoints",
        "EndpointSlice",
        "Event",
        "HorizontalPodAutoscaler",
        "Ingress",
        "IngressClass",
        "Job",
        "Lease",
        "LimitRange",
        "Namespace",
        "NetworkPolicy",
        "Node",
        "PersistentVolume",
        "PersistentVolumeClaim",
        "Pod",
        "PodDisruptionBudget",
        "PriorityClass",
        "ReplicaSet",
        "ReplicationController",
        "ResourceQuota",
        "Role",
        "RoleBinding",
        "Secret",
        "Service",
        "ServiceAccount",
        "StatefulSet",
        "StorageClass",
        "VolumeAttachment",
    }
)
CUSTOM = "custom"


@dataclass
class Lookup:
    read_bytes: int = 0
    objects: int = 0
    uncounted: bool = False  # the MCP server answers in text, so its objects are not known
    kind: str | None = None
    schema_fetched: bool = False
    fields_selected: int | None = None
    fields_blocked: int = 0
    decision: Decision = "allowed"

    def record(self, span: Span, result: object) -> None:
        """Put the numbers on the tool call's span. `result` is what goes back to the model."""
        if not span.is_recording():
            return
        numbers: dict[str, str | int | bool] = {
            "kubescryer.policy.decision": self.decision,
            "kubescryer.projection.enabled": self.fields_selected is not None,
            "kubescryer.payload.projected_bytes": json_bytes(result),
        }
        if self.decision in {"allowed", "failed"}:
            numbers["kubescryer.payload.original_bytes"] = self.read_bytes
            if not self.uncounted:
                numbers["kubescryer.resource.count"] = self.objects
        if self.kind:
            numbers["kubescryer.resource.kind"] = self.kind
        if self.fields_selected is not None:
            numbers["kubescryer.projection.selected_field_count"] = self.fields_selected
            numbers["kubescryer.projection.blocked_field_count"] = self.fields_blocked
            numbers["kubescryer.schema.cache_hit"] = not self.schema_fetched
        span.set_attributes(numbers)


# Parallel tool calls run in tasks of their own, so each one sees its own lookup.
current_lookup: ContextVar[Lookup | None] = ContextVar("kubescryer_lookup", default=None)


def json_bytes(value: object) -> int:
    """Compact JSON in UTF-8, which is how Pydantic AI writes a tool result."""
    return len(to_json(value, fallback=str))


def note_read(path: str, size: int, objects: int) -> None:
    """Called for every answer of the Kubernetes API, with the size of its JSON."""
    if not (lookup := current_lookup.get()):
        return
    if not _DISCOVERY.fullmatch(path):
        lookup.read_bytes += size
        lookup.objects += objects
    elif path.startswith("/openapi/v3/"):
        lookup.schema_fetched = True


def note_mcp(result: object) -> None:
    """Called for every answer of the MCP server, which may have shortened it already."""
    if lookup := current_lookup.get():
        lookup.read_bytes += json_bytes(result)
        lookup.uncounted = True
