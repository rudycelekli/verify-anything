"""Compare the published release URL with a fresh query on the same asset."""

import argparse
from hashlib import sha256
from pathlib import Path
import platform
from secrets import token_hex
from time import perf_counter_ns
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .onboarding import GitHubWheel, canonical


MAX_BYTES = 5 * 1024 * 1024


class ReleaseRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        host = target.hostname or ""
        if target.scheme != "https" or (host != "github.com" and not host.endswith(".githubusercontent.com")):
            raise URLError("release redirect outside the approved HTTPS hosts")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _receive(response, digest):
    observed = response.read(MAX_BYTES + 1)
    status = response.getcode()
    actual = sha256(observed).hexdigest()
    result = {
        "http_status": status, "bytes": len(observed), "media_type": response.headers.get_content_type(),
        "response_host": urlsplit(response.geturl()).hostname,
    }
    if len(observed) > MAX_BYTES:
        return result | {"outcome": "body_limit_exceeded"}
    if status == 200 and actual == digest:
        outcome = "verified_wheel"
    elif b"jwt:expired" in observed.lower() or b"request has expired" in observed.lower():
        outcome = "expired_redirect"
    elif status != 200:
        outcome = "http_error"
    else:
        outcome = "unexpected_body"
    return result | {"outcome": outcome, "body_sha256": actual}


def _probe(url, digest):
    started = perf_counter_ns()
    opener = build_opener(ReleaseRedirects())
    try:
        try:
            response = opener.open(Request(url, headers={"Accept": "application/octet-stream"}), timeout=15)
        except HTTPError as error:
            response = error
        with response:
            result = _receive(response, digest)
    except (URLError, OSError):
        result = {"outcome": "transport_error"}
    return result | {"elapsed_ms": (perf_counter_ns() - started) / 1e6}


def compare(wheel, pairs):
    trials = []
    for i in range(pairs):
        urls = {"published": wheel.url, "fresh_query": f"{wheel.url}?verify-anything-probe={token_hex(12)}"}
        order = tuple(urls) if i % 2 == 0 else tuple(reversed(urls))
        trials.append({"order": list(order), "results": {mode: _probe(urls[mode], wheel.digest) for mode in order}})
    return {
        "schema_version": 1, "scope": "paired-public-release-download", "wheel": wheel.describe(),
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "trials": trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repository", "version", "wheel-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--pairs", type=int, choices=(2, 4), default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    wheel = GitHubWheel(args.repository, args.version, args.wheel_sha256)
    with args.out.open("xb") as handle:
        handle.write(canonical(compare(wheel, args.pairs)) + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
