"""A deliberately tiny Kubernetes API client: it can read, and ask what it is allowed to read.

There is no method here that could change a cluster. The only POSTs are access reviews, which
Kubernetes defines as questions and which create nothing.
"""

import ssl
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import httpx

from kubescryer.cluster.registry import Cluster
from kubescryer.cluster.signin import Credentials, SignIn, SignInError
from kubescryer.inspector.lookup import note_read

type Json = dict[str, Any]

PAGE = 500
MAX_ITEMS = 5_000


def sub(item: Json, name: str) -> Json:
    """A nested object, or an empty one when it is absent or null."""
    return cast(Json, item.get(name) or {})


class KubeError(Exception):
    """A failed API call, in words without server addresses.

    `detail` is for the user only: it can hold anything, so it never goes to the model.
    """

    def __init__(self, status: int, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


@dataclass
class Listing:
    items: list[Json] = field(default_factory=list[Json])
    truncated: bool = False


def _ssl_context(cluster: Cluster, credentials: Credentials) -> ssl.SSLContext:
    context = ssl.create_default_context(cadata=cluster.ca_pem)
    if credentials.cert_pem and credentials.key_pem:
        # Python can only load these from a file, so there is one for a moment.
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete_on_close=False) as file:
            file.write(f"{credentials.cert_pem}\n{credentials.key_pem}")
            file.close()
            try:
                # An empty password, so that an encrypted key fails instead of asking for one.
                context.load_cert_chain(Path(file.name), password="")
            except (ssl.SSLError, ValueError) as e:
                raise KubeError(0, "The client certificate of this cluster is not usable") from e
    # Cluster CAs are often missing the key-usage extensions that strict mode insists on.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


class KubeApi:
    def __init__(self, cluster: Cluster, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._cluster = cluster
        self._transport = transport
        self._sign_in = SignIn(cluster)
        # One connection pool per client certificate, because a connection keeps the one it has.
        self._pools: dict[str | None, httpx.AsyncClient] = {}

    @property
    def token(self) -> str | None:
        return self._sign_in.token

    async def credentials(self) -> Credentials:
        try:
            return await self._sign_in.credentials()
        except SignInError as e:
            raise KubeError(0, str(e), e.detail) from e

    def _pool(self, credentials: Credentials) -> httpx.AsyncClient:
        pool = self._pools.get(credentials.cert_pem)
        if pool is None:
            pool = self._pools[credentials.cert_pem] = httpx.AsyncClient(
                base_url=self._cluster.server,
                headers={"Accept": "application/json"},
                verify=True if self._transport else _ssl_context(self._cluster, credentials),
                transport=self._transport,
                timeout=httpx.Timeout(20, connect=6),
                trust_env=False,
            )
        return pool

    async def close(self) -> None:
        for pool in self._pools.values():
            await pool.aclose()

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
            response = await self._request(method, path, **kwargs)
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

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Send it, and once more with a new sign-in when the cluster no longer accepts this one."""
        response = await self._attempt(used := await self.credentials(), method, path, **kwargs)
        if response.status_code == 401 and self._sign_in.refused(used):
            response = await self._attempt(await self.credentials(), method, path, **kwargs)
        return response

    async def _attempt(
        self, credentials: Credentials, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        token = credentials.token
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return await self._pool(credentials).request(method, path, headers=headers, **kwargs)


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
