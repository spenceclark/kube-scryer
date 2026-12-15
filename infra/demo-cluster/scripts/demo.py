"""Spin the KubeScryer demo cluster up and down: `uv run demo up | down | status | verify`.

The three Terraform stacks (cluster, platform, workloads) are applied in order and destroyed in
reverse. Credentials:

- DIGITALOCEAN_TOKEN for Terraform's DigitalOcean provider and doctl.
- The Spaces key pair (SPACES_ACCESS_KEY_ID / SPACES_SECRET_ACCESS_KEY) for the state backend,
  passed to Terraform as AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY.

Each is read from the environment first, then from an env file (--env-file, $DEMO_ENV_FILE or
infra/demo-cluster/.env). Only those three names are read from the file, and no value is printed.

kubectl is only ever run with --context do-ams3-scryer-demo, and the context is saved without
becoming current, so nothing here can act on another cluster in ~/.kube/config.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence"
STACKS = ("cluster", "platform", "workloads")
CLUSTER_NAME = "scryer-demo"
CONTEXT = f"do-ams3-{CLUSTER_NAME}"
TAG = "kubescryer"
READONLY_KUBECONFIG = ROOT / "scryer-readonly.kubeconfig"
SCOPED_KUBECONFIG = ROOT / "scryer-scoped.kubeconfig"
ADMIN_KUBECONFIG = ROOT / "scryer-admin.kubeconfig"
CLUSTER_ID_FILE = ROOT / ".cluster-id"
FILE_KEYS = ("DIGITALOCEAN_TOKEN", "SPACES_ACCESS_KEY_ID", "SPACES_SECRET_ACCESS_KEY")


class DemoError(Exception):
    """A step failed; the message says which."""


@dataclass
class Timings:
    steps: list[tuple[str, float]] = field(default_factory=lambda: [])

    def run(self, label: str, *cmd: str, env: dict[str, str]) -> None:
        start = time.monotonic()
        run(*cmd, env=env)
        self.steps.append((label, time.monotonic() - start))

    def report(self) -> str:
        lines = [f"  {label:<28} {secs / 60:5.1f} min" for label, secs in self.steps]
        total = sum(secs for _, secs in self.steps)
        lines.append(f"  {'total':<28} {total / 60:5.1f} min")
        return "\n".join(lines)


# --------------------------------------------------------------------------- environment


def read_env_file(path: Path) -> dict[str, str]:
    """Read only FILE_KEYS from a dotenv-style file; ignore everything else in it."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key = key.strip()
        if key in FILE_KEYS:
            values[key] = value.strip().strip("'\"")
    return values


def build_env(env_file: Path | None) -> dict[str, str]:
    env = dict(os.environ)
    candidates = [env_file] if env_file else []
    if extra := env.get("DEMO_ENV_FILE"):
        candidates.append(Path(extra))
    candidates.append(ROOT / ".env")
    for path in candidates:
        if path.is_file():
            for key, value in read_env_file(path).items():
                env.setdefault(key, value)
            break

    env.setdefault("AWS_ACCESS_KEY_ID", env.get("SPACES_ACCESS_KEY_ID", ""))
    env.setdefault("AWS_SECRET_ACCESS_KEY", env.get("SPACES_SECRET_ACCESS_KEY", ""))
    missing = [
        name
        for name in ("DIGITALOCEAN_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
        if not env.get(name)
    ]
    if missing:
        raise DemoError(
            f"missing credentials: {', '.join(missing)} "
            "(set them, or point --env-file at a file with the Spaces key pair)"
        )
    env["TF_IN_AUTOMATION"] = "1"
    return env


def require_tools(*names: str) -> None:
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise DemoError(f"not on PATH: {', '.join(missing)}")


# --------------------------------------------------------------------------- process helpers


def run(*cmd: str, env: dict[str, str], check: bool = True) -> int:
    print(f"\n$ {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=ROOT, env=env, check=False)
    if check and result.returncode != 0:
        raise DemoError(f"command failed ({result.returncode}): {' '.join(cmd)}")
    return result.returncode


def capture(*cmd: str, env: dict[str, str]) -> str:
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise DemoError(f"command failed ({result.returncode}): {' '.join(cmd)}\n{result.stderr}")
    return result.stdout


def doctl_json(*args: str, env: dict[str, str]) -> list[dict[str, Any]]:
    out = capture("doctl", *args, "--output", "json", env=env).strip()
    if not out or out == "null":
        return []
    data = json.loads(out)
    if isinstance(data, list):
        return cast(list[dict[str, Any]], data)
    return [cast(dict[str, Any], data)]


def tf_args(stack: str, *args: str) -> list[str]:
    cmd = ["terraform", f"-chdir={stack}", *args]
    tfvars = ROOT / "terraform.tfvars"
    if args and args[0] in {"plan", "apply", "destroy"} and tfvars.is_file():
        cmd.append("-var-file=../terraform.tfvars")
    if args and args[0] in {"init", "plan", "apply", "destroy"} and not sys.stdout.isatty():
        cmd.append("-no-color")  # readable when the output is saved as evidence
    return cmd


def kubectl(*args: str) -> list[str]:
    return ["kubectl", "--context", CONTEXT, *args]


# --------------------------------------------------------------------------- commands


def cmd_up(env: dict[str, str], start_at: str) -> None:
    require_tools("terraform", "doctl", "kubectl")
    timings = Timings()
    for stack in STACKS[STACKS.index(start_at) :]:
        run(*tf_args(stack, "init", "-input=false"), env=env)
        timings.run(
            f"apply {stack}", *tf_args(stack, "apply", "-auto-approve", "-input=false"), env=env
        )
        if stack == "cluster":
            cluster_id = capture(*tf_args("cluster", "output", "-raw", "cluster_id"), env=env)
            CLUSTER_ID_FILE.write_text(cluster_id.strip() + "\n", encoding="utf-8")
            # Saved for kubectl and Lens, but never made the current context.
            run(
                "doctl", "kubernetes", "cluster", "kubeconfig", "save", CLUSTER_NAME,
                "--set-current-context=false", env=env,
            )  # fmt: skip

    print("\nTimings:\n" + timings.report())
    urls = capture(*tf_args("workloads", "output", "-json", "urls"), env=env)
    print("\nURLs:")
    for name, url in cast(dict[str, str], json.loads(urls)).items():
        print(f"  {name:<8} {url}")
    print(f"\nAdmin context: {CONTEXT} (not current; pass --context)")
    print(f"KubeScryer should use: {READONLY_KUBECONFIG}")
    print(f"Namespace-scoped identity (no restricted, no -A): {SCOPED_KUBECONFIG}")
    print(f"Full access (cluster-admin, shows the warning): {ADMIN_KUBECONFIG}")
    print("\nAdd them to KubeScryer (from server/; tokens are new on every `demo up`):")
    for path in (READONLY_KUBECONFIG, SCOPED_KUBECONFIG, ADMIN_KUBECONFIG):
        name = path.stem.replace("scryer", "demo")
        print(f"  uv run kubescryer clusters add {path} --name {name}")


def cmd_down(env: dict[str, str], fast: bool, keep_volumes: bool) -> int:
    require_tools("terraform", "doctl", "kubectl")
    cluster_id = known_cluster_id(env)
    timings = Timings()
    if fast:
        destroy_cluster_only(env, timings)
    else:
        for stack in reversed(STACKS):
            run(*tf_args(stack, "init", "-input=false"), env=env)
            try:
                timings.run(
                    f"destroy {stack}",
                    *tf_args(stack, "destroy", "-auto-approve", "-input=false"),
                    env=env,
                )
            except DemoError as exc:
                if stack == "cluster":
                    raise
                # Seen twice: the metrics-server release fails to uninstall ("failed to delete
                # release") after all its objects are gone. Deleting the cluster removes
                # everything the upper stacks made, so finish that way instead of stopping.
                print(f"\nwarning: {exc}\nfalling back to destroying the cluster directly")
                destroy_cluster_only(env, timings)
                break

    remove_context(env)
    if cluster_id:
        wait_for_droplets(env, cluster_id)
        if not keep_volumes:
            delete_orphan_volumes(env, cluster_id)
    print("\nTimings:\n" + timings.report())
    return cmd_verify(env, cluster_id)


def destroy_cluster_only(env: dict[str, str], timings: Timings) -> None:
    """Destroy the cluster stack, then forget what the two upper stacks still list.

    The cluster takes everything inside it along, and destroy_all_associated_resources removes
    the load balancer and attached volumes, so nothing the upper states list survives.
    """
    run(*tf_args("cluster", "init", "-input=false"), env=env)
    timings.run(
        "destroy cluster", *tf_args("cluster", "destroy", "-auto-approve", "-input=false"), env=env
    )
    for stack in ("workloads", "platform"):
        run(*tf_args(stack, "init", "-input=false"), env=env)
        addresses = capture(*tf_args(stack, "state", "list"), env=env).split()
        if addresses:
            run(*tf_args(stack, "state", "rm", *addresses), env=env)
    READONLY_KUBECONFIG.unlink(missing_ok=True)
    SCOPED_KUBECONFIG.unlink(missing_ok=True)
    ADMIN_KUBECONFIG.unlink(missing_ok=True)


def wait_for_droplets(env: dict[str, str], cluster_id: str, timeout: float = 600) -> None:
    """DigitalOcean deletes a cluster's droplets a minute or two after the cluster is gone."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        left = [
            d
            for d in doctl_json("compute", "droplet", "list", env=env)
            if f"k8s:{cluster_id}" in cast(list[str], d.get("tags") or [])
        ]
        if not left:
            return
        print(f"waiting for DigitalOcean to delete {len(left)} droplet(s)...", flush=True)
        time.sleep(15)


def delete_orphan_volumes(env: dict[str, str], cluster_id: str, timeout: float = 300) -> None:
    """Delete unattached volumes the cluster's CSI driver made (tag k8s:<cluster id>).

    destroy_all_associated_resources does not reliably take them: on the first build run the
    Retain-class `backups` volume survived, on the second all five PVC volumes did. Waits until
    they are gone, because DigitalOcean strips a volume's tags while deleting it and the check
    could no longer tell it apart.
    """
    doomed: set[str] = set()
    for volume in doctl_json("compute", "volume", "list", env=env):
        tags = cast(list[str], volume.get("tags") or [])
        if f"k8s:{cluster_id}" in tags and not volume.get("droplet_ids"):
            print(f"deleting orphaned volume {volume['name']} ({volume['size_gigabytes']} GiB)")
            run(
                "doctl", "compute", "volume", "delete", str(volume["id"]), "--force",
                env=env, check=False,
            )  # fmt: skip
            doomed.add(str(volume["id"]))
    deadline = time.monotonic() + timeout
    while doomed and time.monotonic() < deadline:
        listed = {str(v["id"]) for v in doctl_json("compute", "volume", "list", env=env)}
        doomed &= listed
        if doomed:
            print(f"waiting for DigitalOcean to delete {len(doomed)} volume(s)...", flush=True)
            time.sleep(10)


def known_cluster_id(env: dict[str, str]) -> str | None:
    clusters = [
        c
        for c in doctl_json("kubernetes", "cluster", "list", env=env)
        if c.get("name") == CLUSTER_NAME
    ]
    if clusters:
        return str(clusters[0]["id"])
    if CLUSTER_ID_FILE.is_file():
        return CLUSTER_ID_FILE.read_text(encoding="utf-8").strip() or None
    return None


def remove_context(env: dict[str, str]) -> None:
    """Delete only the scryer-demo entries from ~/.kube/config, by name."""
    for kind, name in (
        ("delete-context", CONTEXT),
        ("delete-cluster", CONTEXT),
        ("delete-user", f"{CONTEXT}-admin"),
    ):
        run("kubectl", "config", kind, name, env=env, check=False)


def cmd_verify(env: dict[str, str], cluster_id: str | None) -> int:
    """List anything billable that belongs to scryer-demo; write evidence; 1 if any remain."""
    require_tools("doctl", "kubectl")
    lines: list[str] = [
        f"# Teardown check, {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}",
        f"cluster name {CLUSTER_NAME}, cluster id {cluster_id or 'unknown'}",
        "",
    ]
    leftovers: list[str] = []

    def section(title: str, items: list[dict[str, Any]], ours: list[dict[str, Any]]) -> None:
        lines.append(f"## {title}: {len(items)} in account, {len(ours)} from {CLUSTER_NAME}")
        for item in items:
            mark = "  LEFTOVER " if item in ours else "  other    "
            lines.append(mark + json.dumps(summary(item)))
        leftovers.extend(f"{title}: {summary(i)}" for i in ours)

    def tagged(item: dict[str, Any]) -> bool:
        tags = cast(list[str], item.get("tags") or [])
        return TAG in tags or (cluster_id is not None and f"k8s:{cluster_id}" in tags)

    clusters = doctl_json("kubernetes", "cluster", "list", env=env)
    section("clusters", clusters, [c for c in clusters if c.get("name") == CLUSTER_NAME])

    droplets = doctl_json("compute", "droplet", "list", env=env)
    section("droplets", droplets, [d for d in droplets if tagged(d)])

    volumes = doctl_json("compute", "volume", "list", env=env)
    section("volumes", volumes, [v for v in volumes if tagged(v)])
    unattached = [v for v in volumes if not v.get("droplet_ids")]
    lines.append(f"   unattached volumes (any owner): {len(unattached)}")

    lbs = doctl_json("compute", "load-balancer", "list", env=env)
    section(
        "load balancers",
        lbs,
        [
            lb
            for lb in lbs
            if str(lb.get("name", "")).startswith(CLUSTER_NAME)
            or (cluster_id is not None and lb.get("tag") == f"k8s:{cluster_id}")
        ],
    )

    snapshots = doctl_json("compute", "snapshot", "list", env=env)
    section("snapshots", snapshots, [s for s in snapshots if tagged(s)])

    contexts = capture("kubectl", "config", "get-contexts", "-o", "name", env=env).split()
    lines.append(f"## kube contexts: {', '.join(contexts) or 'none'}")
    if CONTEXT in contexts:
        leftovers.append(f"kube context {CONTEXT}")

    lines.append("")
    lines.append("RESULT: " + ("CLEAN" if not leftovers else f"{len(leftovers)} LEFTOVER(S)"))
    lines.extend(f"  - {item}" for item in leftovers)
    text = "\n".join(lines) + "\n"
    print(text)

    EVIDENCE.mkdir(exist_ok=True)
    out = EVIDENCE / f"teardown-verify-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.txt"
    out.write_text(text, encoding="utf-8")
    print(f"written: {out.relative_to(ROOT)}")
    return 1 if leftovers else 0


def summary(item: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "name", "size_gigabytes", "status", "ip", "tags", "tag", "droplet_ids")
    return {k: item[k] for k in keys if item.get(k) not in (None, [], "")}


def cmd_status(env: dict[str, str]) -> None:
    require_tools("doctl", "kubectl")
    run("doctl", "kubernetes", "cluster", "list", env=env)
    run(*kubectl("get", "nodes", "-L", "pool", "-o", "wide"), env=env, check=False)
    run(
        *kubectl(
            "get", "pods", "-A", "--field-selector=status.phase!=Succeeded",
            "-o", "custom-columns=NS:.metadata.namespace,POD:.metadata.name,"
            "PHASE:.status.phase,RESTARTS:.status.containerStatuses[*].restartCount,"
            "WAITING:.status.containerStatuses[*].state.waiting.reason",
        ),
        env=env,
        check=False,
    )  # fmt: skip


# --------------------------------------------------------------------------- entry point


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="demo", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--env-file", type=Path, help="dotenv file with the Spaces key pair")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up", help="apply cluster, platform and workloads")
    up.add_argument("--from", dest="start_at", choices=STACKS, default="cluster")
    down = sub.add_parser("down", help="destroy everything, then verify")
    down.add_argument("--fast", action="store_true", help="destroy only the cluster stack")
    down.add_argument(
        "--keep-volumes",
        action="store_true",
        help="keep unattached volumes from this cluster (pg-backup's Retain volume)",
    )
    sub.add_parser("status", help="cluster, nodes and pods that are not Succeeded")
    sub.add_parser("verify", help="check that nothing billable from scryer-demo remains")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        env = build_env(cast(Path | None, args.env_file))
        command = cast(str, args.command)
        if command == "up":
            cmd_up(env, cast(str, args.start_at))
        elif command == "down":
            return cmd_down(env, cast(bool, args.fast), cast(bool, args.keep_volumes))
        elif command == "status":
            cmd_status(env)
        else:
            return cmd_verify(env, known_cluster_id(env))
    except DemoError as exc:
        print(f"\ndemo: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
