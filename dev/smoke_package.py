"""Check an installed KubeScryer: it must get the Kubernetes MCP server, start, and
serve its own web app.

    uv tool install PATH_TO_WHEEL
    uv run --no-project dev/smoke_package.py

Run it outside server/, so that the installed package is tested and not the source.
"""

import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = "8799"
BASE = f"http://127.0.0.1:{PORT}/"


def fetch(path: str) -> str:
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return response.read().decode()


def wait_for_page(server: subprocess.Popen[bytes]) -> str:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and server.poll() is None:
        try:
            return fetch("")
        except urllib.error.URLError:
            time.sleep(0.5)
    raise SystemExit("KubeScryer did not start")


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith("KS_")}
        mcp = Path(home) / "kubernetes-mcp-server.exe"  # Windows needs the suffix to run it
        env |= {"KS_HOME": home, "KS_PORT": PORT, "KS_MCP_BIN": str(mcp)}
        subprocess.run(["kubescryer", "mcp", "install"], env=env, check=True)
        subprocess.run([mcp, "--version"], check=True)
        server = subprocess.Popen(["kubescryer", "serve", "--no-browser"], env=env)
        try:
            page = wait_for_page(server)
            scripts = re.findall(r'src="/(assets/[^"]+\.js)"', page)
            if not scripts or not all(fetch(script) for script in scripts):
                raise SystemExit("The page has no script")
            if not fetch("licenses.md"):
                raise SystemExit("The licences of the bundled packages are missing")
        finally:
            server.terminate()
            server.wait(timeout=20)
    print("KubeScryer gets its MCP server, starts and serves its web app")


if __name__ == "__main__":
    main()
