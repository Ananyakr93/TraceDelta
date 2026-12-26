"""Portable launcher: no pip/build step for the dashboard. Python 3.13 x64."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import sysconfig
import threading
import time
import webbrowser

ROOT = Path(__file__).resolve().parent
PORTABLE = ROOT / "portable"


def platform_paths():
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 13):
        raise RuntimeError("This portable edition uses standard 64-bit CPython 3.13.")
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        raise RuntimeError("Use standard Python 3.13, not the experimental free-threaded edition.")
    plat = sysconfig.get_platform().lower()
    if sys.platform == "win32" and plat == "win-amd64":
        return PORTABLE / "vendor-windows-x64", PORTABLE / "research-windows-x64", ROOT / "bin" / "fixture.exe"
    if sys.platform.startswith("linux") and plat == "linux-x86_64":
        return PORTABLE / "vendor-linux-x64", PORTABLE / "research-linux-x64", ROOT / "bin" / "fixture"
    raise RuntimeError(f"This portable edition requires x64 Windows with 64-bit Python 3.13 (detected {plat}).")


def activate(vendor, research):
    if not vendor.is_dir():
        raise RuntimeError(f"Bundled Python libraries were not found at {vendor.name}. Re-extract the entire ZIP.")
    # Never install or import dependencies from the user's global Python setup.
    sys.path.insert(0, str(vendor))
    if research.is_dir():
        sys.path.insert(1, str(research))
    sys.path.insert(0, str(ROOT / "engine"))


def reserve_socket(preferred):
    # Reserve the actual socket, not just a port number, to avoid a check/bind race.
    for port in range(preferred, min(65536, preferred + 20)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            sock.listen(128)
            return sock
        except OSError:
            sock.close()
    raise RuntimeError(f"Local ports {preferred} through {min(65535, preferred+19)} are busy. Close the other application or use --port.")


def browser_after_ready(server, url):
    deadline = time.monotonic() + 30
    while not server.started and not server.should_exit and time.monotonic() < deadline:
        time.sleep(0.1)
    if server.started:
        try:
            if not webbrowser.open(url, new=2):
                print("Open this address manually:", url, flush=True)
        except Exception:
            print("Open this address manually:", url, flush=True)


def enable_research(research):
    # The regular offline dashboard never calls this path. Only advanced ML,
    # PostgreSQL and OTLP tooling requires the optional internet download.
    if (PORTABLE / "python313") in Path(sys.executable).resolve().parents:
        raise RuntimeError("The bundled interpreter is sufficient for the dashboard. Optional research installation requires your standard Python 3.13 with pip enabled.")
    print("Installing optional research tools in this project folder only.", flush=True)
    research.mkdir(parents=True, exist_ok=True)
    requirements = PORTABLE / "requirements-research.txt"
    subprocess.run(
        [sys.executable, "-I", "-m", "pip", "install", "--disable-pip-version-check",
         "--no-input", "--no-cache-dir", "--only-binary=:all:", "--target", str(research),
         "--no-deps", "--upgrade", "-r", str(requirements)],
        check=True, cwd=ROOT,
    )
    env = dict(os.environ)
    cmd = [sys.executable, "-I", "-S", "-B", "-c",
           "import sys; sys.path[:0]=sys.argv[1:]; import numpy, sklearn, psycopg; "
           "from opentelemetry.proto.collector.trace.v1 import trace_service_pb2; "
           "print('Research imports OK')",
           str(research), str(platform_paths()[0])]
    subprocess.run(cmd, check=True, env=env, cwd=ROOT)
    print("Optional tools ready. The dashboard launcher is unchanged.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--enable-research", action="store_true")
    parser.add_argument("--cli", nargs=argparse.REMAINDER, help="Pass commands to the original TraceDelta CLI.")
    args = parser.parse_args()
    os.chdir(ROOT)
    # The isolated lab uses loopback only; do not send its internal requests through a system proxy.
    no_proxy = os.environ.get("NO_PROXY", os.environ.get("no_proxy", ""))
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = ",".join(filter(None, [no_proxy, "127.0.0.1", "localhost", "::1"]))
    vendor, research, fixture = platform_paths()
    activate(vendor, research)
    if args.enable_research:
        enable_research(research)
        return
    if not fixture.is_file():
        raise RuntimeError("Bundled Go executable is missing. Extract the entire ZIP. If Windows security flagged it, do not disable protection; inspect the alert.")
    if args.cli is not None:
        from tracedelta.cli import app
        sys.argv = ["tracedelta", *args.cli]
        app()
        return
    from tracedelta.api import make_app
    import uvicorn
    if args.check:
        from fastapi import __version__ as fastapi_version
        print(f"Python: {sys.version.split()[0]}, FastAPI: {fastapi_version}")
        with fixture.open("rb") as handle:
            print("Go fixture SHA256:", hashlib.file_digest(handle, "sha256").hexdigest())
        print("Portable dashboard files are available.")
        return
    if not 1024 <= args.port <= 65535:
        raise ValueError("Port must be between 1024 and 65535.")
    runpy.run_path(str(ROOT / "scripts" / "seed_examples.py"), run_name="__main__")
    with reserve_socket(args.port) as sock:
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        app = make_app(str(fixture), ROOT / "data")
        config = uvicorn.Config(app, host="127.0.0.1", port=port, workers=1, log_level="info", timeout_keep_alive=120)
        server = uvicorn.Server(config)
        print(f"\nTraceDelta dashboard: {url}\nKeep this window open while working. Press Ctrl+C to stop.\n", flush=True)
        if not args.no_browser:
            threading.Thread(target=browser_after_ready, args=(server, url), daemon=True).start()
        server.run(sockets=[sock])
        if not server.started:
            raise RuntimeError("The local dashboard could not start; see the error above.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nTraceDelta stopped.")
    except Exception as exc:
        print(f"\nTraceDelta could not start: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
