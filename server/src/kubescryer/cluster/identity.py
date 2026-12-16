"""Create the dedicated read-only identity, through the user's own kubectl.

Resources are listed one by one instead of "*", because RBAC has no deny rule and a wildcard
would include Secrets. Those are added only on request: KubeScryer hides their values, but whoever
holds the token could read them.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

from kubescryer.cluster.registry import (
    Cluster,
    ClusterError,
    kubeconfig_text,
    prometheus_parts,
    read_context,
)

NAME = "kubescryer"
READ = ["get", "list", "watch"]

NAMESPACED: dict[str, list[str]] = {
    "": [
        "pods",
        "pods/log",
        "services",
        "endpoints",
        "configmaps",
        "persistentvolumeclaims",
        "events",
        "serviceaccounts",
        "replicationcontrollers",
        "resourcequotas",
        "limitranges",
    ],
    "apps": ["deployments", "replicasets", "statefulsets", "daemonsets", "controllerrevisions"],
    "batch": ["jobs", "cronjobs"],
    "autoscaling": ["horizontalpodautoscalers"],
    "policy": ["poddisruptionbudgets"],
    "networking.k8s.io": ["ingresses", "networkpolicies"],
    "discovery.k8s.io": ["endpointslices"],
    "events.k8s.io": ["events"],
    "rbac.authorization.k8s.io": ["roles", "rolebindings"],
    "metrics.k8s.io": ["pods"],
}
CLUSTER_SCOPED: dict[str, list[str]] = {
    "": ["nodes", "namespaces", "persistentvolumes"],
    "storage.k8s.io": ["storageclasses", "csidrivers", "csinodes", "volumeattachments"],
    "scheduling.k8s.io": ["priorityclasses"],
    "networking.k8s.io": ["ingressclasses"],
    "apiregistration.k8s.io": ["apiservices"],
    "apiextensions.k8s.io": ["customresourcedefinitions"],
    "metrics.k8s.io": ["nodes"],
}

type Json = dict[str, Any]


def manifests(
    namespaces: list[str], *, secrets: bool = False, prometheus: str | None = None
) -> list[Json]:
    """Every object to apply. With `namespaces`, the namespaced role is bound only there.

    `prometheus` allows GET requests to that one service. Its answers are not limited by RBAC:
    KubeScryer only asks about namespaces the identity can read, but the token could ask for more.
    """
    namespaced = {**NAMESPACED, "": [*NAMESPACED[""], *(["secrets"] if secrets else [])]}
    rbac = "rbac.authorization.k8s.io"
    subject = {"kind": "ServiceAccount", "name": NAME, "namespace": NAME}

    def role(name: str, rules: dict[str, list[str]]) -> Json:
        return {
            "apiVersion": f"{rbac}/v1",
            "kind": "ClusterRole",
            "metadata": {"name": name},
            "rules": [
                {"apiGroups": [group], "resources": resources, "verbs": READ}
                for group, resources in rules.items()
            ],
        }

    def binding(role_name: str, namespace: str | None = None) -> Json:
        return {
            "apiVersion": f"{rbac}/v1",
            "kind": "RoleBinding" if namespace else "ClusterRoleBinding",
            "metadata": {"name": role_name, **({"namespace": namespace} if namespace else {})},
            "roleRef": {"apiGroup": rbac, "kind": "ClusterRole", "name": role_name},
            "subjects": [subject],
        }

    return [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAME}},
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {"name": NAME, "namespace": NAME},
        },
        # Deleting this Secret revokes the token.
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "kubernetes.io/service-account-token",
            "metadata": {
                "name": f"{NAME}-token",
                "namespace": NAME,
                "annotations": {"kubernetes.io/service-account.name": NAME},
            },
        },
        role(f"{NAME}-read", namespaced),
        role(f"{NAME}-read-cluster", CLUSTER_SCOPED),
        binding(f"{NAME}-read-cluster"),
        *(_prometheus_access(*prometheus_parts(prometheus), subject) if prometheus else []),
        *([binding(f"{NAME}-read", n) for n in namespaces] or [binding(f"{NAME}-read")]),
    ]


def _prometheus_access(namespace: str, service: str, subject: Json) -> list[Json]:
    rbac = "rbac.authorization.k8s.io"
    metadata = {"name": f"{NAME}-prometheus", "namespace": namespace}
    rule = {
        "apiGroups": [""],
        "resources": ["services/proxy"],
        "resourceNames": [service],
        "verbs": ["get"],
    }
    return [
        {"apiVersion": f"{rbac}/v1", "kind": "Role", "metadata": metadata, "rules": [rule]},
        {
            "apiVersion": f"{rbac}/v1",
            "kind": "RoleBinding",
            "metadata": metadata,
            "roleRef": {"apiGroup": rbac, "kind": "Role", "name": metadata["name"]},
            "subjects": [subject],
        },
    ]


def manifests_text(
    namespaces: list[str], *, secrets: bool = False, prometheus: str | None = None
) -> str:
    items = manifests(namespaces, secrets=secrets, prometheus=prometheus)
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": items}, indent=2)


def _kubectl(kubeconfig: Path, context: str, *args: str, stdin: str | None = None) -> str:
    command = ["kubectl", "--kubeconfig", str(kubeconfig), "--context", context, *args]
    try:
        done = subprocess.run(
            command, input=stdin, capture_output=True, text=True, timeout=90, check=False
        )
    except FileNotFoundError:
        raise ClusterError("kubectl is not installed or not on the PATH") from None
    except subprocess.TimeoutExpired:
        raise ClusterError("kubectl did not finish in time") from None
    if done.returncode:
        raise ClusterError(f"kubectl failed: {done.stderr.strip()}")
    return done.stdout


def create_identity(  # noqa: PLR0913  (each is a choice the user makes)
    kubeconfig: Path,
    context: str,
    namespaces: list[str],
    directory: Path,
    *,
    secrets: bool = False,
    prometheus: str | None = None,
) -> Path:
    """Apply the manifests and write a kubeconfig that signs in as the new identity."""
    kubectl = (kubeconfig, context)
    wanted = manifests_text(namespaces, secrets=secrets, prometheus=prometheus)
    _kubectl(*kubectl, "apply", "-f", "-", stdin=wanted)
    secret = f"secret/{NAME}-token"
    wait = ("wait", secret, "-n", NAME, "--for=jsonpath={.data.token}", "--timeout=60s")
    _kubectl(*kubectl, *wait)
    # kubectl decodes both, so nothing secret is passed on a command line.
    template = '{{.data.token | base64decode}}\n{{index .data "ca.crt" | base64decode}}'
    answer = _kubectl(*kubectl, "get", secret, "-n", NAME, "-o", f"go-template={template}")
    token, _, ca_pem = answer.partition("\n")
    server = _kubectl(
        *kubectl, "config", "view", "--minify", "-o", "jsonpath={.clusters[0].cluster.server}"
    )
    path = directory / f"{context.replace('/', '_').replace(':', '_')}-kubescryer.kubeconfig"
    identity = Cluster(
        name=context,
        server=server.strip(),
        ca_pem=ca_pem,
        token=token,
        cert_pem=None,
        key_pem=None,
        default_namespace=namespaces[0] if namespaces else None,
        prometheus=prometheus,
        path=path,
    )
    path.touch(mode=0o600)
    path.write_text(kubeconfig_text(identity), encoding="utf-8")
    return read_context(path).path
