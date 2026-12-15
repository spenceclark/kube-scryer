"""Command line: run the app and manage which clusters it may read."""

import argparse
import os
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from kubescryer.api import create_app
from kubescryer.cluster.registry import ClusterError, ClusterRegistry, read_context
from kubescryer.config import Settings, load_user_api_key


def _serve(args: argparse.Namespace, settings: Settings) -> None:
    load_user_api_key()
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
    cluster = read_context(Path(args.kubeconfig).resolve(), args.context)
    added = ClusterRegistry(settings.clusters_dir).add(cluster, args.name)
    print(f"Added {added.name} ({added.server})")


def _clusters_list(_args: argparse.Namespace, settings: Settings) -> None:
    for cluster in ClusterRegistry(settings.clusters_dir).all():
        print(f"{cluster.name}\t{cluster.server}")


def _clusters_remove(args: argparse.Namespace, settings: Settings) -> None:
    removed = ClusterRegistry(settings.clusters_dir).remove(args.name)
    print(f"Removed {args.name}" if removed else f"{args.name} is not registered")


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
    add.set_defaults(run=_clusters_add)
    actions.add_parser("list").set_defaults(run=_clusters_list)
    remove = actions.add_parser("remove")
    remove.add_argument("name")
    remove.set_defaults(run=_clusters_remove)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        args.run(args, Settings())
    except ClusterError as e:
        sys.exit(str(e))
