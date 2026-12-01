"""Measure how a trusted quick-start install command handles local HTTP failures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import platform
from shlex import quote
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

from .onboarding import GitHubWheel, canonical, child_environment
from .public_quick_start import _commands


OBSERVATION_LIMIT_SECONDS = 25


def compare(baseline, candidate, wheel):
    documents = {"baseline": baseline, "candidate": candidate}
    commands = {}
    for label, document in documents.items():
        command, marker, _ = _commands(document, wheel)[0].partition("verify_anything_recover()")
        if not marker or "verify_anything_install()" not in command:
            raise ValueError("both quick starts must define the documented install and recovery functions")
        commands[label] = command
    requests = {}
    release_connections = Event()

    class FailureHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests[self.path] = requests.get(self.path, 0) + 1
            if self.path.startswith("/stall/"):
                release_connections.wait()
                return
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    with TemporaryDirectory(prefix="verify-anything-pip-network-") as temporary, \
         ThreadingHTTPServer(("127.0.0.1", 0), FailureHandler) as server:
        directory = Path(temporary).resolve()
        environment = child_environment(directory)
        subprocess.run([sys.executable, "-I", "-m", "venv", ".venv"], cwd=directory, env=environment,
                       check=True, timeout=60)
        interpreter = directory / ".venv/bin/python"
        pip_version = subprocess.check_output([interpreter, "-I", "-m", "pip", "--version"],
                                              cwd=directory, env=environment, text=True, timeout=10).split()[1]
        listener = Thread(target=server.serve_forever, daemon=True)
        listener.start()

        def measure(mode, label):
            path = f"/{mode}/{label}/{wheel.name}"
            url = f"http://127.0.0.1:{server.server_port}{path}#sha256={wheel.digest}"
            command = f"{commands[label]}\nverify_anything_install {quote(url)}"
            started = perf_counter()
            with subprocess.Popen(["sh", "-c", command], cwd=directory, env=environment, start_new_session=True,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as process:
                try:
                    _, stderr = process.communicate(timeout=OBSERVATION_LIMIT_SECONDS)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.communicate()
                    status = "observation-limit"
                else:
                    marker = b"503" if mode == "status" else b"Read timed out"
                    if process.returncode == 0 or marker not in stderr:
                        raise ValueError(f"unexpected pip result for {mode}/{label}: {stderr.decode(errors='replace')}")
                    status = "http-503" if mode == "status" else "socket-read-timeout"
            return {"requests": requests[path], "elapsed_seconds": round(perf_counter() - started, 3), "status": status}

        try:
            with ThreadPoolExecutor(max_workers=4) as executor:
                pending = {mode: {label: executor.submit(measure, mode, label) for label in documents}
                           for mode in ("status", "stall")}
                results = {mode: {label: task.result() for label, task in cases.items()}
                           for mode, cases in pending.items()}
        finally:
            release_connections.set()
            server.shutdown()
    return {
        "schema_version": 1, "wheel": wheel.describe(),
        "readme_sha256": {label: sha256(document).hexdigest() for label, document in documents.items()},
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version(),
                 "pip": pip_version},
        "observation_limit_seconds": OBSERVATION_LIMIT_SECONDS, "samples_per_command_and_failure": 1,
        "results": results, "independent_onboarding_measured": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("repository", "version", "wheel-sha256"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        wheel = GitHubWheel(args.repository, args.version, args.wheel_sha256)
        report = compare(args.baseline.read_bytes(), args.candidate.read_bytes(), wheel)
        with args.out.open("xb") as output:
            output.write(canonical(report) + b"\n")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
