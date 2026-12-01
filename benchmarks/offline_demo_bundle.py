"""Build and exercise a deterministic standalone demo archive for a published wheel."""

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import platform
from shlex import quote
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from .offline_install_comparison import _controls
from .onboarding import GitHubWheel, PinnedWheel, canonical, check_demo_replay, child_environment
from .public_quick_start import OFFLINE_PROXIES, _accepted_demo, _commands, _check_installed_wheel, _run, _shell_blocks


def _archive(document, wheel, release, license_bytes):
    install = _shell_blocks(document, "### Offline fallback")[0]
    if wheel.name != release.name or wheel.name not in install or wheel.digest not in install:
        raise ValueError("offline instructions must pin the approved release wheel")
    _, replay = _commands(document, release)
    if "RUN_ID" in replay:
        raise ValueError("standalone demo requires automatic selection of the accepted receipt")
    script = (
        '#!/bin/sh\nset -eu\ncd -- "$(dirname -- "$0")"\n'
        '(\n' + install + ') && (\n' + replay + ') > "${VERIFY_ANYTHING_DEMO_ENV:-.venv}/replay.json" &&\n'
        '  cat "${VERIFY_ANYTHING_DEMO_ENV:-.venv}/replay.json"\n'
    ).encode()
    instructions = (
        f"# Verify Anything {release.version} offline demo\n\n"
        "Use Python 3.11 or newer with venv and pip on Linux or macOS.\n"
        "Review the script, then run `sh run-demo.sh`. If needed, set\n"
        "`VERIFY_ANYTHING_PYTHON` to the path to a supported installed Python.\n"
        "The script installs the included hash-pinned wheel, saves three demo\n"
        "verdicts, and verifies the accepted receipt. It uses no package index.\n"
        "Find the reports in `.venv/demo.json` and `.venv/replay.json`.\n"
        "To repeat the demo, extract the archive into a new directory.\n"
    ).encode()
    files = {"LICENSE": license_bytes, "README.md": instructions, "run-demo.sh": script, wheel.name: wheel.content}
    files["SHA256SUMS"] = "".join(f"{sha256(content).hexdigest()}  {name}\n"
                                for name, content in sorted(files.items())).encode()
    output = BytesIO()
    with ZipFile(output, "w") as bundle:
        for name, content in sorted(files.items()):
            member = ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            bundle.writestr(member, content)
    return output.getvalue()


def _run_consumer_guide(document, root, bundle, release, environment):
    verify_archive, run_demo, *_ = _shell_blocks(document, "#### Standalone offline demo")
    name = f"verify-anything-{release.version}-offline-demo.zip"
    download = root / name
    download.write_bytes(bundle + b"changed")
    before = set(root.iterdir())
    try:
        _run(verify_archive, root, environment)
    except subprocess.CalledProcessError as error:
        if b"Demo ZIP SHA-256 mismatch" not in error.stderr:
            raise
    else:
        raise ValueError("the consumer guide accepted a changed demo archive")
    if set(root.iterdir()) != before:
        raise ValueError("the consumer guide created files before verifying the archive")
    download.write_bytes(bundle)
    _run(verify_archive, root, environment)
    return _run(run_demo, root, environment)[1]


def qualify(document, wheel, release, license_bytes, *, published_archive=None, consumer_guide=None):
    bundle = _archive(document, wheel, release, license_bytes)
    if published_archive is not None:
        with published_archive.open("rb") as source:
            published = source.read(len(bundle) + 1)
        if published != bundle:
            raise ValueError("published demo archive differs from the deterministic rebuild")
        bundle = published
    with TemporaryDirectory(prefix="verify-anything-bundled-demo-") as temporary:
        root = Path(temporary).resolve()
        execution = root / ("verify-anything-offline-demo" if consumer_guide else "offline demo")
        environment = child_environment(root) | OFFLINE_PROXIES | {"VERIFY_ANYTHING_PYTHON": sys.executable}
        with ZipFile(BytesIO(bundle)) as archive:
            if consumer_guide:
                elapsed = _run_consumer_guide(consumer_guide, root, bundle, release, environment)
            else:
                archive.extractall(execution)
                _, elapsed = _run(f"sh {quote(str(execution / 'run-demo.sh'))}", root, environment)
            controls = root / "negative controls"
            archive.extractall(controls)
        evidence = execution / ".venv"
        accepted = _accepted_demo((evidence / "demo.json").read_bytes())
        check_demo_replay((evidence / "replay.json").read_bytes(), accepted)
        _check_installed_wheel(execution, environment, release, ".venv", source_url=(execution / wheel.name).as_uri())
        _controls("sh run-demo.sh", controls, wheel, environment)
    return bundle, {
        "schema_version": 1, "wheel": release.describe(), "archive_sha256": sha256(bundle).hexdigest(),
        "source_readme_sha256": sha256(document).hexdigest(),
        "host": {"system": platform.system(), "python": platform.python_version(), "machine": platform.machine()},
        "accepted_replay": True, "changed_wheel_rejected": True, "existing_environment_preserved": True,
        "elapsed_ms": elapsed, "independent_onboarding_measured": False,
        **({"public_archive_matches_rebuild": True} if published_archive is not None else {}),
        **({"consumer_guide_verified": True, "consumer_guide_sha256": sha256(consumer_guide).hexdigest(),
            "changed_archive_rejected_before_extraction": True}
           if consumer_guide else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("readme", "license", "wheel", "archive", "report"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    for argument in ("repository", "version", "wheel-sha256"):
        parser.add_argument(f"--{argument}", required=True)
    parser.add_argument("--published-archive", type=Path, help="verify these downloaded ZIP bytes against the rebuild before running them")
    parser.add_argument("--consumer-guide", type=Path, help="exercise the documented commands against the published ZIP")
    args = parser.parse_args()
    if args.consumer_guide and not args.published_archive:
        parser.error("--consumer-guide requires --published-archive")
    try:
        release = GitHubWheel(args.repository, args.version, args.wheel_sha256)
        wheel = PinnedWheel.read(args.wheel, release.digest)
        bundle, report = qualify(args.readme.read_bytes(), wheel, release, args.license.read_bytes(),
                                 published_archive=args.published_archive,
                                 consumer_guide=args.consumer_guide.read_bytes() if args.consumer_guide else None)
        with args.archive.open("xb") as destination:
            destination.write(bundle)
        with args.report.open("xb") as destination:
            destination.write(canonical(report) + b"\n")
    except (IndexError, KeyError, OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
