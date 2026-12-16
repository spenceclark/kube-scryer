"""What the user lets the model see, on top of what RBAC allows. Chosen on the Settings page.

With something off, the tools refuse to read it, and `withhold` takes what other objects say about
it out of every result: a pod spec or an event names the Secrets and ConfigMaps it uses, and a
container's termination message can be the end of its log. Fields are recognised by their names.
Free text is matched by pattern, so there it is best effort, like the redaction of credentials.
"""

import json
import re
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict

from kubescryer.cluster.client import Json

type Shared = Literal["configmaps", "secret_names", "pod_logs"]

LABELS: dict[Shared, str] = {
    "configmaps": "ConfigMaps",
    "secret_names": "Secret names",
    "pod_logs": "pod logs",
}
WITHHELD = "[not shared]"
_NAME = r"[a-z0-9](?:[\w.-]*[a-z0-9])?"
_NAME_FIELDS = {"name", "secretName"}


class _Kind:
    """How objects and messages refer to one kind."""

    def __init__(self, kind: str, plural: str, word: str, field: str) -> None:
        self.kind = kind
        self.plural = plural
        self.field = re.compile(field, re.I)
        start = rf"(?<![\w/.-])(?:{word})"
        self.patterns = [
            # secret "db", secret resource "db", Secret "shop"/"db". A cut message can lack the end.
            re.compile(
                rf"({start}(?:\s+(?:resource|named))?[\s:/]+[\"'])[^\"']+(\"/\"[^\"]+)?", re.I
            ),
            re.compile(rf"({start}/){_NAME}(?:/{_NAME})?", re.I),  # Secret/db
            re.compile(rf"({start}\s+){_NAME}/{_NAME}", re.I),  # Secret shop/db
            re.compile(
                rf"({start}\s+)(?!(?:was|is|key)\b){_NAME}"
                r"(?=\s+(?:was )?(?:not found|not registered|does not exist))",
                re.I,
            ),
            re.compile(rf"(/{plural}/){_NAME}(?=[\s\"':?]|$)", re.I),  # the path of an API call
        ]


_SECRET = _Kind("Secret", "secrets", "secrets?", r"secret|certificateRef")
_CONFIGMAP = _Kind("ConfigMap", "configmaps", r"config[ -]?maps?", r"config-?map")
_SECRET.patterns.append(re.compile(r"(image pull secrets? \()[^)]*", re.I))
# --configmap=shop/settings. For Secrets the redaction of credentials already covers this.
_CONFIGMAP.patterns.append(
    re.compile(
        rf"([\w.-]*config-?map[\w.-]*[\"']?\s*[=:]\s*[\"']?)(?!\d+\b){_NAME}(?:/{_NAME})?", re.I
    )
)
# The kubelet does not say whether this is a Secret or a ConfigMap.
_UNREGISTERED = re.compile(r"(object \")[^\"]+\"/\"[^\"]+(?=\" not registered)", re.I)


class Sharing(BaseModel):
    model_config = ConfigDict(frozen=True)

    configmaps: bool = True
    secret_names: bool = True
    pod_logs: bool = True

    def on(self) -> set[Shared]:
        return {name for name in LABELS if getattr(self, name)}

    def off(self) -> list[Shared]:
        return [name for name in LABELS if not getattr(self, name)]

    def withhold(self, value: Any) -> Any:
        """The same data without what is off. Applied to whole objects, before anything is cut."""
        if not self.off():
            return value
        chosen = ((_SECRET, self.secret_names), (_CONFIGMAP, self.configmaps))
        return _Cleaner([kind for kind, on in chosen if not on], self.pod_logs).clean(value)


class _Cleaner:
    def __init__(self, kinds: list[_Kind], pod_logs: bool) -> None:
        self.kinds = kinds
        self.pod_logs = pod_logs
        self.hidden: set[str] = set()

    def clean(self, value: Any) -> Any:
        return self._volumes(self._clean(value)) if self.kinds else self._clean(value)

    def _clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._text(value)
        if isinstance(value, list):
            return [self._clean(v) for v in cast(list[Any], value)]
        if not isinstance(value, dict):
            return value
        item = cast(Json, value)
        named = any(item.get("kind") == k.kind for k in self.kinds)
        listed = any(k.plural in (item.get("resources") or ()) for k in self.kinds)
        # {name, key} picks one key of a Secret or ConfigMap, whatever the field is called.
        picks = {"name", "key"} <= item.keys() <= {"name", "key", "optional"}
        cleaned: Json = {}
        for key, inner in item.items():
            if any(k.field.search(key) for k in self.kinds):
                cleaned[key] = self._clean(self._reference(inner))
            elif (key == "name" and (named or (picks and self.kinds))) or (
                key == "resourceNames" and listed
            ):
                cleaned[key] = self._hide(inner)
            elif key == "terminated" and not self.pod_logs and isinstance(inner, dict):
                ended = cast(Json, inner)
                message = {"message": WITHHELD} if ended.get("message") else {}
                cleaned[key] = self._clean({**ended, **message})
            else:
                cleaned[key] = self._clean(inner)
        return cleaned

    def _hide(self, value: Any) -> str:
        if isinstance(value, str) and value:
            self.hidden.add(value)
        return WITHHELD

    def _reference(self, value: Any) -> Any:
        """The value of a field such as secretName, secretKeyRef or imagePullSecrets."""
        if isinstance(value, str):  # counts and quotas are no names
            return value if not value or re.fullmatch(r"[\d/ ]+", value) else self._hide(value)
        if isinstance(value, list):
            return [self._reference(v) for v in cast(list[Any], value)]
        if isinstance(value, dict):
            item = cast(Json, value)
            return {k: self._hide(v) if k in _NAME_FIELDS else v for k, v in item.items()}
        return value

    def _text(self, value: str) -> str:
        if value[:1] in {"{", "["}:  # some annotations hold a whole object
            try:
                return json.dumps(self._clean(json.loads(value)), separators=(",", ":"))
            except ValueError:
                pass
        for kind in self.kinds:
            for pattern in kind.patterns:
                value = pattern.sub(rf"\1{WITHHELD}", value)
        return _UNREGISTERED.sub(rf"\1{WITHHELD}", value) if self.kinds else value

    def _volumes(self, value: Any, *, inside: bool = False) -> Any:
        """Volumes are often named after the Secret or ConfigMap they hold. Only looked for there:
        elsewhere the same name is usually the workload's own."""
        if isinstance(value, str) and inside:
            for name in sorted(self.hidden, key=len, reverse=True):
                value = re.sub(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", WITHHELD, value)
            return value
        if isinstance(value, list):
            return [self._volumes(v, inside=inside) for v in cast(list[Any], value)]
        if isinstance(value, dict):
            return {
                k: self._volumes(v, inside=inside or k in {"volumes", "volumeMounts"})
                for k, v in cast(Json, value).items()
            }
        return value
