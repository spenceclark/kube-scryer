"""Which fields a resource has, according to the cluster's own OpenAPI documents.

Documents are fetched per API group and version, when first needed, and kept for this session only,
so one cluster's schemas are never used for another.
"""

import difflib
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal, cast

from kubescryer.cluster.client import Json, KubeApi, KubeError, sub
from kubescryer.log import log

INDEX_SECONDS = 300
MAX_DOCUMENTS = 16
MAX_DEPTH = 16
MAX_PATH = 300
MAX_HOPS = 8
REF = "#/components/schemas/"
EACH = "[]"  # a path step: every element of an array. No property can have this name.
_STEP = re.compile(r"""\.?([A-Za-z_$][\w$-]*)|(\[\])|\[(?:"([^"\\]+)"|'([^'\\]+)')\]""")

type Shape = Literal["object", "array", "map", "unknown", "scalar"]


@dataclass(frozen=True)
class Key:
    """A path step: one exact key of a map."""

    name: str


type Step = str | Key
type Path = tuple[Step, ...]


class PathError(Exception):
    """A path that this resource does not have, explained for whoever wrote it."""


def render(path: Path) -> str:
    text = ""
    for step in path:
        if isinstance(step, Key):
            text += f'["{step.name}"]'
        else:
            text += step if step == EACH else f".{step}"
    return text.removeprefix(".")


def parse_path(text: str) -> Path:
    """`spec.containers[].image` or `metadata.labels["app.kubernetes.io/name"]`, nothing more."""
    steps: list[Step] = []
    at = 0
    while at < len(text) and len(text) <= MAX_PATH and len(steps) < MAX_DEPTH:
        match = _STEP.match(text, at)
        if not match or (match[1] and text.startswith(".", at) == (at == 0)):
            break  # a name needs a dot before it, except the first
        key = match[3] or match[4]
        steps.append(Key(key) if key else match[1] or EACH)
        at = match.end()
    if at < len(text) or not steps or not isinstance(steps[0], str) or steps[0] == EACH:
        raise PathError(
            f"{text[:80]!r} is not a field path. Use dots, [] for each array element and "
            'labels["exact/key"] for a map key, at most 16 levels deep'
        )
    return tuple(steps)


@dataclass(frozen=True)
class Node:
    """One place in a schema, with references resolved only as far as anyone looks."""

    schema: Json
    components: Json

    @property
    def shape(self) -> Shape:  # noqa: PLR0911
        s = self.schema
        if s.get("properties"):
            return "object"
        if isinstance(s.get("items"), dict):
            return "array"
        if isinstance(s.get("additionalProperties"), dict):
            return "map"
        if s.get("type") in {"string", "integer", "number", "boolean"}:
            return "scalar"
        if s.get("x-kubernetes-int-or-string") or s.get("format") == "int-or-string":
            return "scalar"
        options = [*cast(list[Json], s.get("oneOf") or []), *cast(list[Json], s.get("anyOf") or [])]
        if options and all(o.get("type") in {"string", "integer", "number"} for o in options):
            return "scalar"
        return "unknown"

    @property
    def open_ended(self) -> bool:
        """The cluster keeps fields here that the schema does not describe."""
        return bool(self.schema.get("x-kubernetes-preserve-unknown-fields"))

    @property
    def label(self) -> str:
        match self.shape:
            case "array":
                return f"array of {self.child(EACH).label}"
            case "map":
                return f"map of {self.child(Key('')).label}"
            case "scalar":
                kind = str(self.schema.get("type") or "string or number")
                form = self.schema.get("format")
                return f"{kind} ({form})" if form == "date-time" else kind
            case shape:
                return shape

    @property
    def about(self) -> str:
        return str(self.schema.get("description") or "")

    @property
    def names(self) -> list[str]:
        return list(sub(self.schema, "properties"))

    def required(self, name: str) -> bool:
        return name in cast(list[str], self.schema.get("required") or [])

    def child(self, step: Step) -> Node:
        """The schema one step down: an empty one where this schema stops describing things.
        Raises KeyError when there is none."""
        undeclared = self.open_ended and step not in self.names
        if self.shape == "unknown" or (self.shape == "object" and undeclared):
            return Node({}, self.components)
        if step == EACH:
            found = self.schema["items"]
        elif isinstance(step, Key):
            found = self.schema["additionalProperties"]
        else:
            found = self.schema["properties"][step]
        return Node(_resolved(cast(Json, found), self.components), self.components)


def _resolved(schema: Json, components: Json) -> Json:
    """Follow references inside this document. Anything else, or a loop, becomes unknown."""
    for _ in range(MAX_HOPS):
        target = schema.get("$ref")
        wrapped = cast(list[Json], schema.get("allOf") or [])
        if target is None and len(wrapped) == 1:
            schema = {**wrapped[0], **{k: v for k, v in schema.items() if k != "allOf"}}
        elif target is None:
            return schema
        elif isinstance(target, str) and target.startswith(REF):
            own = {k: v for k, v in schema.items() if k == "description"}
            schema = {**sub(components, target.removeprefix(REF)), **own}
        else:
            return {}
    return {}


def bind(root: Node, path: Path) -> tuple[Path, list[Node]]:
    """Check a path against the schema. Returns its exact form and the node at each step.

    Two harmless shortcuts are filled in: `containers.image` for `containers[].image`, and
    `requests.cpu` for `requests["cpu"]`. Below a part with an unknown structure, anything goes.
    """
    exact: list[Step] = []
    nodes: list[Node] = []
    node = root
    for step in path:
        if node.shape == "array" and step != EACH:
            node = node.child(EACH)
            exact.append(EACH)
            nodes.append(node)
        if node.shape == "map" and isinstance(step, str) and step != EACH:
            step = Key(step)  # noqa: PLW2901
        known = isinstance(step, str) and step in node.names
        free = node.shape == "unknown" or (node.open_ended and node.shape == "object")
        fits = {"array": step == EACH, "map": isinstance(step, Key), "scalar": False}
        if not free and not fits.get(node.shape, known):
            raise PathError(_explain(node, tuple(exact), step))
        node = node.child(step)
        exact.append(step)
        nodes.append(node)
    return tuple(exact), nodes


def _explain(node: Node, parent: Path, step: Step) -> str:
    where = render(parent) or "the object"
    asked = render((step,))
    if node.shape != "object":
        hint = ' (write a map key that contains dots as ["the.key"])' if parent else ""
        return f"{where} is a {node.label}, so {asked} does not exist in it{hint}"
    close = difflib.get_close_matches(asked, node.names, n=3, cutoff=0.5)
    hint = f"; did you mean {' or '.join(close)}" if close else ""
    if len(node.names) <= 12 and not close:
        hint = f"; it has {', '.join(node.names)}"
    return f"This cluster's schema has no field {asked!r} in {where}{hint}"


def children(node: Node, path: Path, depth: int) -> Iterator[tuple[Path, Node, bool]]:
    """(path, schema, required) of the fields below, outermost first within each branch."""
    if node.shape == "array":
        node, path = node.child(EACH), (*path, EACH)
    if node.shape != "object":
        return
    for name in node.names:
        below = node.child(name)
        yield (*path, name), below, node.required(name)
        if depth > 1 and (path or name != "metadata"):  # the same for every kind, and long
            yield from children(below, (*path, name), depth - 1)


class SchemaCatalog:
    def __init__(self, api: KubeApi) -> None:
        self._api = api
        self._index: tuple[float, Json] | None = None
        self._documents: dict[str, tuple[str, Json]] = {}

    async def root(self, group: str, version: str, kind: str, *, refresh: bool = False) -> Node:
        """The schema of one kind. `refresh` asks the cluster whether it has changed."""
        key = f"apis/{group}/{version}" if group else f"api/{version}"
        components = await self._components(key, refresh=refresh)
        for schema in cast(dict[str, Json], components).values():
            for known in cast(list[Json], schema.get("x-kubernetes-group-version-kind") or []):
                if (known.get("group"), known.get("version"), known.get("kind")) == (
                    group,
                    version,
                    kind,
                ):
                    return Node(_resolved(schema, components), components)
        raise KubeError(404, f"This cluster publishes no schema for {kind}")

    async def _components(self, key: str, *, refresh: bool) -> Json:
        url = str(sub(await self._paths(refresh=refresh), key).get("serverRelativeURL") or "")
        path, _, query = url.partition("?")
        if not path.startswith("/openapi/v3/") or ".." in path:
            raise KubeError(404, f"This cluster publishes no schema for {key}")
        known = self._documents.pop(key, None)
        hit = known is not None and known[0] == url
        started = time.perf_counter()
        if known is None or not hit:
            version = query.removeprefix("hash=")
            body = await self._api.get(path, **({"hash": version} if version else {}))
            known = (url, sub(sub(body, "components"), "schemas"))
        self._documents[key] = known  # last in the dict: most recently used
        while len(self._documents) > MAX_DOCUMENTS:
            del self._documents[next(iter(self._documents))]
        ms = round((time.perf_counter() - started) * 1000)
        log("schema", document=key, cached=hit, ms=ms)
        return known[1]

    async def _paths(self, *, refresh: bool) -> Json:
        """The list of documents. Each address holds a hash, so a changed schema is noticed."""
        if refresh or self._index is None or time.monotonic() - self._index[0] > INDEX_SECONDS:
            try:
                body: Any = await self._api.get("/openapi/v3")
            except KubeError as e:
                raise KubeError(e.status, f"The cluster's schemas cannot be read: {e}") from e
            self._index = (time.monotonic(), sub(body, "paths"))
        return self._index[1]
