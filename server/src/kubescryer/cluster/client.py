"""A deliberately tiny Kubernetes API client: it can read, and ask what it is allowed to read.

There is no method here that could change a cluster. The only POSTs are access reviews, which
Kubernetes defines as questions and which create nothing.
"""

import ssl
from dataclasses import dataclass, field
from typing import Any, cast

import httpx

from kubescryer.cluster.registry import Cluster
from kubescryer.inspector.lookup import note_read

type Json = dict[str, Any]

PAGE = 500
MAX_ITEMS = 5_000


def sub(item: Json, name: str) -> Json:
    """A nested object, or an empty one when it is absent or null."""
    return cast(Json, item.get(name) or {})


class KubeError(Exception):
    """A failed API call, in words without server addresses."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Listing:
    items: list[Json] = field(default_factory=list[Json])
    truncated: bool = False


def _ssl_context(cluster: Cluster) -> ssl.SSLContext:
    context = ssl.create_default_context(cadata=cluster.ca_pem)
    # Cluster CAs are often missing the key-usage extensions that strict mode insists on.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


class KubeApi:
    def __init__(self, cluster: Cluster, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if cluster.token is None and transport is None:
            raise KubeError(0, "This identity has no token; KubeScryer needs a ServiceAccount")
        self._http = httpx.AsyncClient(
            base_url=cluster.server,
            headers={"Authorization": f"Bearer {cluster.token}", "Accept": "application/json"},
            verify=True if transport else _ssl_context(cluster),
            transport=transport,
            timeout=httpx.Timeout(20, connect=6),
            trust_env=False,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, **params: str) -> Json:
        return await self._send("GET", path, params=params)

    async def review(self, kind: str, spec: Json) -> Json:
        """Ask about our own permissions: kind is SelfSubjectAccessReview or ...RulesReview."""
        if kind not in {"SelfSubjectAccessReview", "SelfSubjectRulesReview"}:
            raise ValueError(kind)
        body = {"apiVersion": "authorization.k8s.io/v1", "kind": kind, "spec": spec}
        path = f"/apis/authorization.k8s.io/v1/{kind.lower()}s"
        return sub((await self._send("POST", path, json=body)), "status")

    async def list(self, path: str, **params: str) -> Listing:
        """Every page of a list, up to MAX_ITEMS."""
        found = Listing()
        token = ""
        while True:
            page = await self.get(
                path, limit=str(PAGE), **params, **({"continue": token} if token else {})
            )
            found.items += cast(list[Json], page.get("items") or [])
            token = str(sub(page, "metadata").get("continue") or "")
            if not token:
                return found
            if len(found.items) >= MAX_ITEMS:
                found.truncated = True
                return found

    async def _send(self, method: str, path: str, **kwargs: Any) -> Json:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as e:
            raise KubeError(0, "The cluster did not answer in time") from e
        except httpx.HTTPError as e:
            raise KubeError(0, "The cluster could not be reached") from e
        if response.is_success:
            body = cast(Json, response.json())
            if method == "GET":
                items = body.get("items")
                count = len(cast(list[Json], items)) if isinstance(items, list) else 1
                note_read(path, len(response.content), count)
            return body
        raise KubeError(response.status_code, _reason(response))


def _reason(response: httpx.Response) -> str:
    try:
        body: object = response.json()
    except ValueError:
        body = None
    message = cast(Json, body).get("message") if isinstance(body, dict) else None
    return str(message) if message else f"The Kubernetes API answered HTTP {response.status_code}"


def collection(group: str, version: str, resource: str, namespace: str | None) -> str:
    """The URL path of a resource list."""
    root = f"/apis/{group}/{version}" if group else f"/api/{version}"
    return f"{root}/namespaces/{namespace}/{resource}" if namespace else f"{root}/{resource}"
