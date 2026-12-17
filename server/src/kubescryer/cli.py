"""Command line: run the app and manage which clusters it may read."""

import argparse
import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from kubescryer.api import create_app
from kubescryer.cluster.identity import create_identity, manifests_text
from kubescryer.cluster.registry import (
    ClusterError,
    ClusterRegistry,
    prometheus_parts,
    read_context,
)
from kubescryer.config import Settings
from kubescryer.inference import Inference

PROMETHEUS_HELP = "the cluster's Prometheus service, for usage over time"


def _serve(args: argparse.Namespace, settings: Settings) -> None:
    try:
        Inference.parse(settings.model)
    except ValueError as e:
        sys.exit(f"KS_MODEL: {e}")
    if settings.otlp_endpoint:
        try:
            Inference.check_endpoint(settings.otlp_endpoint)
        except ValueError:
            sys.exit("KS_OTLP_ENDPOINT must be an address such as http://localhost:4318/v1/traces")
        print(f"While the inspector is on, traces without content go to {settings.otlp_endpoint}")
    logging.getLogger("fastmcp").setLevel(logging.CRITICAL)  # it repeats every refused call
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
    if not settings.web_dist.is_dir():
        sys.exit(f"No web build at {settings.web_dist}. Run `npm ci` and `npm run build` in web/.")
    url = f"http://{settings.host}:{settings.port}/"
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, [url]).start()
    print(f"KubeScryer on {url} (Ctrl+C to stop)")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning")


def _clusters_add(args: argparse.Namespace, settings: Settings) -> None:
    cluster = read_context(Path(args.kubeconfig).expanduser().resolve(), args.context)
    if args.prometheus:
        prometheus_parts(args.prometheus)
        cluster = cluster.model_copy(update={"prometheus": args.prometheus})
    added = ClusterRegistry(settings.clusters_dir).add(cluster, args.name)
    print(f"Added {added.name} ({added.server})")
    if added.plugin:
        print(f"KubeScryer will run {added.plugin.command} to sign in, as kubectl does.")
    if added.plugin or added.cert_pem:
        print(
            "It can read whatever you can. To limit it, give it an identity of its own: "
            "kubescryer identity create --help"
        )


def _clusters_list(_args: argparse.Namespace, settings: Settings) -> None:
    for cluster in ClusterRegistry(settings.clusters_dir).all():
        print(f"{cluster.name}\t{cluster.server}")


def _clusters_remove(args: argparse.Namespace, settings: Settings) -> None:
    removed = ClusterRegistry(settings.clusters_dir).remove(args.name)
    print(f"Removed {args.name}" if removed else f"{args.name} is not registered")


def _identity_create(args: argparse.Namespace, _settings: Settings) -> None:
    if args.prometheus:
        prometheus_parts(args.prometheus)
    if args.dry_run:
        wanted = {"secrets": args.include_secrets, "prometheus": args.prometheus}
        print(manifests_text(args.namespace, **wanted))
        return
    scope = ", ".join(args.namespace) if args.namespace else "every namespace"
    print(
        f"This creates the read-only identity `kubescryer` in context {args.context} "
        f"({scope}). "
        + (
            "It can read Secrets. KubeScryer hides their values, but its token does not."
            if args.include_secrets
            else "It can read ConfigMaps but not Secrets."
        )
    )
    if args.prometheus:
        print(
            f"It can also query Prometheus at {args.prometheus}, which holds metrics of every "
            "namespace. KubeScryer only asks about the ones this identity can read."
        )
    if not args.yes and input("Create it? [y/N] ").strip().lower() != "y":
        sys.exit("Nothing was changed.")
    source = Path(args.kubeconfig).expanduser().resolve()
    written = create_identity(
        source,
        args.context,
        args.namespace,
        Path.cwd(),
        secrets=args.include_secrets,
        prometheus=args.prometheus,
    )
    print(f"Wrote {written.name}. It holds a token, so keep it out of git. Next:")
    print(f"  kubescryer clusters add {written.name}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kubescryer", description=__doc__)
    commands = parser.add_subparsers(required=True)

    serve = commands.add_parser("serve", help="start the app on loopback")
    serve.add_argument("--no-browser", action="store_true")
    serve.set_defaults(run=_serve)

    clusters = commands.add_parser("clusters", help="the clusters KubeScryer may read")
    actions = clusters.add_subparsers(required=True)
    add = actions.add_parser("add", help="copy one context from a kubeconfig file")
    add.add_argument("kubeconfig")
    add.add_argument("--context", help="required when the file has several")
    add.add_argument("--name", help="name shown in KubeScryer (default: the context name)")
    add.add_argument("--prometheus", metavar="NAMESPACE/SERVICE:PORT", help=PROMETHEUS_HELP)
    add.set_defaults(run=_clusters_add)
    actions.add_parser("list").set_defaults(run=_clusters_list)
    remove = actions.add_parser("remove")
    remove.add_argument("name")
    remove.set_defaults(run=_clusters_remove)

    identity = commands.add_parser("identity", help="the read-only identity KubeScryer uses")
    create = identity.add_subparsers(required=True).add_parser(
        "create", help="create it with kubectl, using your own admin access once"
    )
    create.add_argument("--kubeconfig", required=True, help="your own kubeconfig, only read")
    create.add_argument("--context", required=True)
    create.add_argument(
        "--namespace", action="append", default=[], help="repeat to allow only these namespaces"
    )
    create.add_argument(
        "--include-secrets",
        action="store_true",
        help="also allow reading Secrets, so KubeScryer can show their names, types and keys",
    )
    create.add_argument("--prometheus", metavar="NAMESPACE/SERVICE:PORT", help=PROMETHEUS_HELP)
    create.add_argument("--dry-run", action="store_true", help="print the manifests and stop")
    create.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    create.set_defaults(run=_identity_create)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        args.run(args, Settings())
    except ClusterError as e:
        sys.exit(str(e))
