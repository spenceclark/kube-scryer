"""Best-effort removal of credentials from cluster text before it reaches the model or the disk."""

import re
from typing import Any, cast

from kubescryer.cluster.client import Json

HIDDEN = "[redacted]"
_SENSITIVE = r"pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential"
_NAME = re.compile(rf"(?:{_SENSITIVE})", re.IGNORECASE)
_PATTERNS = [
    # key=value, "key": "value", --key value
    (
        re.compile(rf"([\w.-]*(?:{_SENSITIVE})[\w.-]*[\"']?\s*[=:]\s*[\"']?)[^\s\"',;&]+", re.I),
        r"\1",
    ),
    (re.compile(rf"(--[\w-]*(?:{_SENSITIVE})[\w-]*\s+)[^\s-]\S*", re.I), r"\1"),
    (re.compile(r"(\b(?:Bearer|Basic)\s+)[\w.~+/=-]{8,}", re.I), r"\1"),
    (re.compile(r"(://[^/\s:@]*:)[^/\s@]+(?=@)"), r"\1"),
]
_PEM = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----).*?(?:-----END|\Z)", re.S)
_JWT = re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*")
_NOISE = {"managedFields", "kubectl.kubernetes.io/last-applied-configuration"}


def text(value: str) -> str:
    for pattern, keep in _PATTERNS:
        value = pattern.sub(keep + HIDDEN, value)
    return _JWT.sub(HIDDEN, _PEM.sub(rf"\1 {HIDDEN} -----END", value))


def document(value: Any) -> Any:
    """A Kubernetes object without noise, and without literal credentials in env or strings."""
    if isinstance(value, dict):
        item = cast(Json, value)
        if _NAME.search(str(item.get("name", ""))) and isinstance(item.get("value"), str):
            item = {**item, "value": HIDDEN}
        if item.get("kind") == "ConfigMap" and isinstance(item.get("data"), dict):
            data = cast(Json, item["data"])
            item = {**item, "data": {k: HIDDEN if _NAME.search(k) else v for k, v in data.items()}}
        return {k: document(v) for k, v in item.items() if k not in _NOISE}
    if isinstance(value, list):
        return [document(v) for v in cast(list[Any], value)]
    return text(value) if isinstance(value, str) else value
