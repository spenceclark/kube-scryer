"""How KubeScryer proves who it is: a token, a client certificate, or a sign-in plugin.

A plugin is a program named in the kubeconfig, such as `aws` or `gke-gcloud-auth-plugin`, that
answers with a short-lived credential. It runs as kubectl would run it. What it answers is kept in
memory until it expires or the cluster refuses it.
"""

import asyncio
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from kubescryer.cluster.registry import Cluster, ClusterError, ExecPlugin, encode, without_none

TIMEOUT = 120  # seconds; a plugin may open a browser and wait for the user
MARGIN = timedelta(seconds=30)  # the MCP server still has to use a credential after we hand it over


class SignInError(ClusterError):
    """`detail` is what the plugin itself said. It is for the user, and never for the model."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True)
class Credentials:
    token: str | None = field(default=None, repr=False)
    cert_pem: str | None = field(default=None, repr=False)
    key_pem: str | None = field(default=None, repr=False)
    expires: datetime | None = None

    @property
    def fresh(self) -> bool:
        return self.expires is None or datetime.now(UTC) + MARGIN < self.expires


class _Status(BaseModel):
    token: str | None = None
    cert_pem: str | None = Field(None, alias="clientCertificateData")
    key_pem: str | None = Field(None, alias="clientKeyData")
    expires: AwareDatetime | None = Field(None, alias="expirationTimestamp")


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    api_version: str = Field(alias="apiVersion")
    status: _Status


class SignIn:
    """The current credentials of one cluster, renewed when needed."""

    def __init__(self, cluster: Cluster) -> None:
        self._cluster = cluster
        self._lock = asyncio.Lock()
        self._current: Credentials | None = None
        if cluster.plugin is None:
            self._current = Credentials(cluster.token, cluster.cert_pem, cluster.key_pem)

    @property
    def token(self) -> str | None:
        """The token in use, if there is one by now."""
        return self._current.token if self._current else None

    async def credentials(self) -> Credentials:
        async with self._lock:  # so that parallel requests start the plugin once
            if self._current is None or not self._current.fresh:
                if self._cluster.plugin is None:
                    raise SignInError("This cluster has no way to sign in")
                self._current = await asyncio.to_thread(_run, self._cluster.plugin, self._cluster)
            return self._current

    def refused(self, used: Credentials) -> bool:
        """The cluster answered 401. True when signing in again could help."""
        if self._cluster.plugin is None:
            return False
        if self._current is used:
            self._current = None
        return True


def _run(plugin: ExecPlugin, cluster: Cluster) -> Credentials:
    name = Path(plugin.command).name
    program = shutil.which(plugin.command)
    # On Windows `which` also looks in the current folder, where anybody's file could be.
    if program is None or not Path(program).is_absolute():
        hint = plugin.install_hint or ""
        raise SignInError(f"The sign-in plugin {name!r} of this cluster is not installed", hint)
    env = os.environ | {v.name: v.value for v in plugin.env}
    env["KUBERNETES_EXEC_INFO"] = json.dumps(_request(plugin, cluster))
    try:
        done = subprocess.run(
            [program, *plugin.args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as e:
        raise SignInError(f"The sign-in plugin {name!r} did not answer in time") from e
    except OSError as e:
        raise SignInError(f"The sign-in plugin {name!r} could not be started", str(e)) from e
    if done.returncode:
        said = done.stderr.decode(errors="replace").strip()
        raise SignInError(
            f"The sign-in plugin {name!r} failed. You may have to sign in again with it, in a "
            "terminal",
            said[-500:],
        )
    return _read(done.stdout, plugin, name)


def _request(plugin: ExecPlugin, cluster: Cluster) -> dict[str, object]:
    spec: dict[str, object] = {"interactive": False}
    if plugin.provide_cluster_info:
        spec["cluster"] = without_none(
            {
                "server": cluster.server,
                "certificate-authority-data": encode(cluster.ca_pem),
                "config": plugin.cluster_config,
            }
        )
    return {"apiVersion": plugin.api_version, "kind": "ExecCredential", "spec": spec}


def _read(output: bytes, plugin: ExecPlugin, name: str) -> Credentials:
    unusable = f"The sign-in plugin {name!r} gave an answer that cannot be used"
    try:
        answer = _Answer.model_validate_json(output)
    except ValidationError:
        raise SignInError(unusable) from None  # the error would quote the credential
    status = answer.status
    complete = bool(status.cert_pem) == bool(status.key_pem)
    if answer.api_version != plugin.api_version or not complete:
        raise SignInError(unusable)
    if not status.token and not status.cert_pem:
        raise SignInError(unusable)
    return Credentials(status.token, status.cert_pem, status.key_pem, status.expires)
