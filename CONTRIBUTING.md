# Contributing to KubeScryer

Bug reports, ideas and pull requests are welcome.

- **Bugs and ideas:** open a [GitHub issue](https://github.com/spenceclark/kube-scryer/issues). For a larger change, open one before you write the code.
- **Keep clusters private:** leave cluster names, addresses, tokens and kubeconfigs out of issues, logs, screenshots and commits.
- **Licence:** contributions are accepted under the [Apache License 2.0](LICENSE), like the rest of the project.

## Run it from source

You need [uv](https://docs.astral.sh/uv/) and Node.js 24 or newer.

```shell
git clone https://github.com/spenceclark/kube-scryer.git
cd kube-scryer/web
npm ci
npm run build
cd ../server
uv sync
uv run kubescryer serve
```

To add a cluster, follow the [quick start](README.md#quick-start) from step 2, with `uv run kubescryer` in `server/` instead of `kubescryer`.

## Code and checks

The server is in `server/` (Python 3.14, FastAPI, Pydantic AI), the web app in `web/` (TypeScript, React, OpenUI). Python code is formatted and linted with Ruff and type-checked with Pyright in strict mode. Before opening a pull request, run these in `server/`:

```shell
uv run ruff format
uv run ruff check
uv run pyright
uv run pytest
```

and these in `web/`:

```shell
npm test
npm run build
```

The model's component prompt is generated from `web/src/library.ts`. After changing a component, run `npm run prompt` and commit `openui_prompt.txt`; the build fails when it is stale. Colours, fonts and logos are in the [style guide](docs/style-guide.md).

GitHub runs the same checks on every pull request.

Two rules hold for every change: KubeScryer never changes anything in a cluster, and Secret values never reach the model, the disk or the screen.

## Releases

[`release.yml`](.github/workflows/release.yml) builds the web app into the Python package, tests a clean install on Windows, macOS and Linux, and publishes it with Trusted Publishing.

- **Trial:** choose "Run workflow" on the Release workflow in GitHub Actions. It publishes a development version, such as `0.1.0.dev7`, to TestPyPI.
- **Release:** set the version with `uv version` in `server/`, commit it, and push a matching tag such as `v0.1.0`. It goes to PyPI, where a version can never be uploaded twice.

After a release, [`packages.yml`](.github/workflows/packages.yml) installs that version with Homebrew and Scoop on clean machines. If that works, it updates the [tap](https://github.com/spenceclark/homebrew-tap) and the [bucket](https://github.com/spenceclark/scoop-bucket) from the templates in [`packaging/`](packaging). Both install the exact versions in `server/uv.lock`. It needs a `TAP_PUSH_TOKEN` secret that can write to those two repositories, and only tests without it. To test a version from TestPyPI, run the workflow by hand.

The description on PyPI is [`server/README.md`](server/README.md), so update it together with the main README.

## A local test cluster

`dev/kind-up.sh` starts a free local cluster with healthy and deliberately broken workloads, and writes kubeconfigs for it to `dev/.local/`. It needs Bash, Docker, [kind](https://kind.sigs.k8s.io/), `kubectl` and Helm. `PROMETHEUS=0` leaves out Prometheus, and with it the need for Helm. From the repository root:

```shell
KIND=kind bash dev/kind-up.sh
```

It prints the commands that add the cluster to KubeScryer. To remove it:

```shell
KIND=kind bash dev/kind-down.sh
```

[`infra/demo-cluster`](infra/demo-cluster/README.md) builds a larger version on DigitalOcean with Terraform. It costs money while it runs, and you need to replace the Terraform state bucket with your own first.
