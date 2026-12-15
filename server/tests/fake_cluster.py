"""A Kubernetes API double that enforces RBAC the way a namespace-scoped identity meets it."""

import json
from pathlib import Path
from typing import Any

import httpx
from kubescryer.cluster.client import KubeApi
from kubescryer.cluster.registry import Cluster
from kubescryer.cluster.session import ClusterSession

type Json = dict[str, Any]
READ = ["get", "list", "watch"]


def deployment(name: str, namespace: str, available: int, replicas: int = 1) -> Json:
    return {
        "metadata": {"name": name, "namespace": namespace},
        "spec": {
            "replicas": replicas,
            "template": {
                "spec": {
                    "containers": [
                        {
                            "name": "main",
                            "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}},
                        }
                    ]
                }
            },
        },
        "status": {
            "readyReplicas": available,
            "availableReplicas": available,
            "updatedReplicas": replicas,
        },
    }


class FakeCluster:
    """`readable` None means cluster-wide; otherwise the namespaces with a RoleBinding."""

    def __init__(self, readable: set[str] | None) -> None:
        self.readable = readable
        self.reads_secrets = False
        self.rules: list[Json] = [{"apiGroups": ["", "apps"], "resources": ["pods"], "verbs": READ}]
        self.namespaces = ["chaos", "restricted", "shop"]
        self.objects: dict[str, list[Json]] = {
            "deployments": [
                deployment("web", "shop", 1),
                deployment("broken", "chaos", 0),
                deployment("vault", "restricted", 0),
            ]
        }
        self.lists: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:  # noqa: PLR0911  (a small router)
        path = request.url.path
        if path.endswith("selfsubjectrulesreviews"):
            return httpx.Response(201, json={"status": {"resourceRules": self.rules}})
        if path.endswith("selfsubjectaccessreviews"):
            asked = json.loads(request.content)["spec"]["resourceAttributes"]
            reads = asked["verb"] == "list" and (
                asked["resource"] != "secrets" or self.reads_secrets
            )
            allowed = reads and self.allows(asked.get("namespace"))
            return httpx.Response(201, json={"status": {"allowed": allowed}})
        if path == "/api/v1/namespaces":
            return httpx.Response(
                200, json={"items": [{"metadata": {"name": n}} for n in self.namespaces]}
            )
        if path in {"/api/v1", "/apis"}:
            kinds = [("Secret", "secrets"), ("ConfigMap", "configmaps")]
            found = [
                {"kind": k, "name": n, "namespaced": True, "verbs": ["get", "list"]}
                for k, n in kinds
            ]
            return httpx.Response(200, json={"resources": found, "groups": []})
        parts = path.split("/")
        namespace = parts[parts.index("namespaces") + 1] if "namespaces" in parts else None
        self.lists.append(path)
        if not self.allows(namespace):
            return httpx.Response(403, json={"message": "forbidden"})
        if "secrets" in parts and not self.reads_secrets:
            return httpx.Response(403, json={"message": "forbidden"})
        if parts[-2] == "secrets":
            return httpx.Response(200, json=self.objects["secrets"][0])
        items = [
            o
            for o in self.objects.get(parts[-1], [])
            if namespace in {None, o["metadata"]["namespace"]}
        ]
        return httpx.Response(200, json={"items": items})

    def allows(self, namespace: str | None) -> bool:
        return self.readable is None or namespace in self.readable

    def session(self, cluster: Cluster | None = None) -> ClusterSession:
        cluster = cluster or Cluster(
            name="demo",
            server="https://k8s.test",
            token="t",
            cert_pem=None,
            key_pem=None,
            path=Path("none"),
        )
        api = KubeApi(
            cluster.model_copy(update={"server": "https://k8s.test"}),
            transport=httpx.MockTransport(self.handle),
        )
        return ClusterSession(cluster, Path("missing"), Path("missing"), api)
