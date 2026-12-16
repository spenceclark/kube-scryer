"""Cut a Kubernetes object down to chosen fields. Plain code: no model ever sees the original.

What may leave is decided twice: when a path is chosen, and again for every value below it, because
choosing a parent must not bring a forbidden child along.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, cast

from kubescryer.cluster.client import Json
from kubescryer.cluster.redact import text
from kubescryer.cluster.schema import EACH, Key, Node, Path, PathError, bind, parse_path, render

MAX_FIELDS = 25
MAX_ELEMENTS = 50
MAX_STRING = 600
BUILT_IN_GROUPS = {"", "apps", "batch", "autoscaling", "policy"} | {
    f"{name}.k8s.io"
    for name in (
        "networking",
        "discovery",
        "storage",
        "rbac.authorization",
        "scheduling",
        "coordination",
        "node",
        "metrics",
    )
}
# Events and logs have their own tools. Secrets stay out of field selection altogether.
BLOCKED_KINDS = {
    ("", "Secret"): "Secrets cannot be read with field selection",
    ("", "Event"): "Use recent_events for events",
    ("events.k8s.io", "Event"): "Use recent_events for events",
}
SAFE_ANNOTATIONS = {"deployment.kubernetes.io/revision", "kubernetes.io/ingress.class"}
_SENSITIVE = re.compile(
    r"pass(word|wd|phrase)?$|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential",
    re.IGNORECASE,
)
_REFERENCE = re.compile(r"(Ref|Refs|Name|Names|Namespace|Selector)$")  # names a thing, not a value
_ENDINGS: dict[Path, str] = {
    ("env", EACH, "value"): "environment variable values are not shown",
    ("httpHeaders", EACH, "value"): "header values are not shown",
    ("terminated", "message"): "this is container output; use pod_logs",
}
OPEN_ENDED = "its structure is not in the cluster's schema, so its contents are not shown"


@dataclass(frozen=True)
class Policy:
    """What field selection may send out about one kind, whatever the schema says exists."""

    group: str
    kind: str

    @property
    def blocked(self) -> str | None:
        return BLOCKED_KINDS.get((self.group, self.kind))

    def refuses(  # noqa: PLR0911  (one rule each)
        self, path: Path, node: Node, *, whole: bool
    ) -> str | None:
        """Why this must stay here. `whole` is false for a parent of the field that was chosen."""
        ending = next((why for end, why in _ENDINGS.items() if path[-len(end) :] == end), None)
        if ending:
            return ending
        if path[:2] == ("metadata", "managedFields"):
            return "bookkeeping of the API server"
        if path[:2] == ("metadata", "annotations"):
            chosen = path[2].name if len(path) > 2 and isinstance(path[2], Key) else None
            if chosen not in SAFE_ANNOTATIONS and (whole or chosen):
                return "annotations can hold anything, so they are not shown"
        if self.kind == "ConfigMap" and not self.group and path[:1] in {("data",), ("binaryData",)}:
            return "ConfigMap contents are not shown"
        if node.shape == "unknown":
            return OPEN_ENDED
        custom = self.group not in BUILT_IN_GROUPS and path[:1] != ("metadata",)
        if whole and node.shape == "map" and custom:
            return 'a map in a custom resource: name the exact key, like options["mode"]'
        return self._looks_secret(path, node)

    @staticmethod
    def _looks_secret(path: Path, node: Node) -> str | None:
        last = next((s for s in reversed(path) if s != EACH), "")
        name = last.name if isinstance(last, Key) else last
        while node.shape in {"array", "map"}:
            node = node.child(EACH if node.shape == "array" else Key(""))
        value = node.shape == "scalar" and node.schema.get("type") not in {"boolean", "integer"}
        if value and _SENSITIVE.search(name) and not _REFERENCE.search(name):
            return "its name suggests a credential"
        return None


@dataclass
class Tree:
    whole: bool = False
    below: dict[str | Key, Tree] = field(default_factory=dict[str | Key, "Tree"])

    def add(self, path: Path) -> None:
        tree = self
        for step in path:
            tree = tree.below.setdefault(step, Tree())
        tree.whole = True


class _Omitted:
    pass


_OMITTED = _Omitted()


@dataclass
class Selection:
    """The chosen fields of one kind, checked, and what was held back while applying them."""

    policy: Policy
    root: Node
    paths: list[str] = field(default_factory=list[str])
    withheld: dict[str, str] = field(default_factory=dict[str, str])
    cut: set[str] = field(default_factory=set[str])
    _tree: Tree = field(default_factory=Tree)

    def apply(self, item: Json) -> Json:
        """The chosen part of one object. An absent field stays absent; null, 0 and [] stay."""
        return cast(Json, self._pick(item, self.root, self._tree, ()))

    def add(self, path: Path, nodes: list[Node]) -> None:
        for i, node in enumerate(nodes, 1):
            here = path[:i]
            if reason := self.policy.refuses(here, node, whole=i == len(nodes)):
                self.withheld[render(here)] = reason
                return
        self.paths.append(render(path))
        self._tree.add(path)

    def _pick(self, value: Any, node: Node, tree: Tree, path: Path) -> Any:
        if value is None:
            return None
        if tree.whole:
            return self._whole(value, node, path)
        if node.shape == "array" and isinstance(value, list):
            found = self._elements(cast(list[Any], value), path)
            below = tree.below[EACH]
            return [self._pick(v, node.child(EACH), below, (*path, EACH)) for v in found]
        if isinstance(value, dict):
            item = cast(Json, value)
            picked: Json = {}
            for step, below in tree.below.items():
                name = step.name if isinstance(step, Key) else step
                if name in item:
                    got = self._pick(item[name], node.child(step), below, (*path, step))
                    if got is not _OMITTED:
                        picked[name] = got
            return picked
        return self._unexpected(path)

    def _whole(self, value: Any, node: Node, path: Path) -> Any:
        if path and (reason := self.policy.refuses(path, node, whole=True)):
            self.withheld[render(path)] = reason
            return _OMITTED
        if value is None:
            return None
        if node.shape == "array" and isinstance(value, list):
            found = self._elements(cast(list[Any], value), path)
            kept = [self._whole(v, node.child(EACH), (*path, EACH)) for v in found]
            return _OMITTED if _OMITTED in kept else kept
        if node.shape in {"object", "map"} and isinstance(value, dict):
            kept = dict[str, Any]()
            for name, below in cast(Json, value).items():
                step = Key(name) if node.shape == "map" else name
                if node.shape == "object" and name not in node.names:
                    # The undeclared name itself could be sensitive, so it is not repeated.
                    self.withheld[f"{render(path)} (undeclared fields)".strip()] = OPEN_ENDED
                    continue
                got = self._whole(below, node.child(step), (*path, step))
                if got is not _OMITTED:
                    kept[name] = got
            return kept
        if node.shape == "scalar" and not isinstance(value, dict | list):
            return self._scalar(value, path)
        return self._unexpected(path)

    def _elements(self, value: list[Any], path: Path) -> list[Any]:
        if len(value) > MAX_ELEMENTS:
            self.cut.add(f"{render(path)}: first {MAX_ELEMENTS} elements of each")
        return value[:MAX_ELEMENTS]

    def _scalar(self, value: Any, path: Path) -> Any:
        if not isinstance(value, str):
            return value
        if len(value) > MAX_STRING:
            self.cut.add(f"{render(path)}: first {MAX_STRING} characters of each")
        return text(value)[:MAX_STRING]

    def _unexpected(self, path: Path) -> Any:
        self.withheld[render(path)] = "the value does not match the cluster's schema"
        return _OMITTED


def select(policy: Policy, root: Node, fields: Iterable[str], *, namespaced: bool) -> Selection:
    """Check every path. One bad path refuses the whole request, so no gap goes unnoticed."""
    wanted = list(dict.fromkeys(fields))
    if len(wanted) > MAX_FIELDS:
        raise PathError(f"At most {MAX_FIELDS} fields in one request")
    selection = Selection(policy, root)
    identity = ["metadata.name", *(["metadata.namespace"] if namespaced else [])]
    problems: list[str] = []
    for path in [*identity, *wanted]:
        try:
            selection.add(*bind(root, parse_path(path)))
        except PathError as e:
            problems.append(str(e))
    if problems:
        raise PathError(". ".join(problems))
    selection.paths = [p for p in dict.fromkeys(selection.paths) if p not in identity]
    return selection
