"""Cut a Kubernetes object down to chosen fields. Plain code: no model ever sees the original.

What may be seen is the same as everywhere in the app: `visible` hides the values of Secrets and
redacts credentials before anything is chosen, so no path can reach behind it.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, cast

from kubescryer.cluster.client import Json
from kubescryer.cluster.redact import HIDDEN, document
from kubescryer.cluster.schema import EACH, Key, Node, Path, PathError, bind, parse_path, render
from kubescryer.cluster.views import secret_row

MAX_FIELDS = 25
MAX_ELEMENTS = 50
MAX_STRING = 600
NOT_FOLLOWED = "[not shown: see not_shown]"  # never null or absent, which mean something else
# `document` drops these two, so asking for them would look as if they were not set.
_NOISE: dict[Path, str] = {
    ("metadata", "managedFields"): "bookkeeping of the API server",
    (
        "metadata",
        "annotations",
        Key("kubectl.kubernetes.io/last-applied-configuration"),
    ): "a copy of the object",
}


def visible(item: Json, kind: str, *, secret: bool) -> Json:
    """The object as any tool may show it. Of a Secret that is its name, type, keys and age:
    values also hide in its annotations."""
    if secret:
        row = secret_row(item)
        names = {"name": row["name"], "namespace": row["namespace"]}
        about = {**names, "creationTimestamp": row["created"]}
        return {"metadata": about, "type": row["type"], "data": dict.fromkeys(row["keys"], HIDDEN)}
    # Items of a list do not say their kind, and the rule for ConfigMaps needs it.
    return document({**item, "kind": kind})


@dataclass
class Tree:
    whole: bool = False
    below: dict[str | Key, Tree] = field(default_factory=dict[str | Key, "Tree"])

    def add(self, path: Path) -> None:
        tree = self
        for step in path:
            tree = tree.below.setdefault(step, Tree())
        tree.whole = True


@dataclass
class Selection:
    """The chosen fields of one kind, and what was left out while applying them."""

    paths: list[str] = field(default_factory=list[str])
    unchecked: list[str] = field(default_factory=list[str])
    withheld: dict[str, str] = field(default_factory=dict[str, str])
    cut: set[str] = field(default_factory=set[str])
    _tree: Tree = field(default_factory=Tree)

    def apply(self, item: Json) -> Json:
        """The chosen part of one object. An absent field stays absent; null, 0 and [] stay."""
        return cast(Json, self._pick(item, self._tree, ()))

    def add(self, path: Path, nodes: list[Node]) -> None:
        noise = next((why for start, why in _NOISE.items() if path[: len(start)] == start), None)
        if noise:
            self.withheld[render(path)] = noise
            return
        self.paths.append(render(path))
        if any(
            not node.schema and (parent.shape == "unknown" or parent.open_ended)
            for parent, node in pairwise(nodes)
        ):
            self.unchecked.append(render(path))
        self._tree.add(path)

    def _pick(self, value: Any, tree: Tree, path: Path) -> Any:
        if value is None:
            return None
        if tree.whole:
            return self._whole(value, path)
        if isinstance(value, list) and EACH in tree.below:
            found = self._elements(cast(list[Any], value), path)
            return [self._pick(v, tree.below[EACH], (*path, EACH)) for v in found]
        if isinstance(value, dict) and EACH not in tree.below:
            item = cast(Json, value)
            picked: Json = {}
            for step, below in tree.below.items():
                name = step.name if isinstance(step, Key) else step
                if name in item:
                    picked[name] = self._pick(item[name], below, (*path, step))
            return picked
        self.withheld[render(path)] = (
            "some values do not have the parts you named below this; ask for this path itself"
        )
        return NOT_FOLLOWED

    def _whole(self, value: Any, path: Path) -> Any:
        if isinstance(value, list):
            found = self._elements(cast(list[Any], value), path)
            return [self._whole(v, (*path, EACH)) for v in found]
        if isinstance(value, dict):
            return {
                k: self._whole(v, (*path, k if k.isidentifier() else Key(k)))
                for k, v in cast(Json, value).items()
            }
        if isinstance(value, str) and len(value) > MAX_STRING:
            self.cut.add(f"{render(path)}: first {MAX_STRING} characters of each")
            return value[:MAX_STRING]
        return value

    def _elements(self, value: list[Any], path: Path) -> list[Any]:
        if len(value) > MAX_ELEMENTS:
            self.cut.add(f"{render(path)}: first {MAX_ELEMENTS} elements of each")
        return value[:MAX_ELEMENTS]


def select(root: Node, fields: Iterable[str], *, namespaced: bool) -> Selection:
    """Check every path. One bad path refuses the whole request, so no gap goes unnoticed."""
    wanted = list(dict.fromkeys(fields))
    if len(wanted) > MAX_FIELDS:
        raise PathError(f"At most {MAX_FIELDS} fields in one request")
    selection = Selection()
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


def size(value: object) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode())
