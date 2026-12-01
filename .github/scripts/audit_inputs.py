"""Derive dependency audit inputs from an exact candidate wheel and source archive."""

import argparse
from email.parser import BytesParser
from hashlib import sha256
import json
from pathlib import Path
import re
from shlex import split
from tarfile import TarError, open as open_tar
import tomllib
from zipfile import BadZipFile, ZipFile

from check_distribution import check_source_and_wheel, hash_file, require


PIN = re.compile(r"[a-z0-9][a-z0-9_.-]*==[0-9][a-zA-Z0-9.!+-]*")
HASH_OPTION = re.compile(r"--hash=sha256:[0-9a-f]{64}")


def build_pins(text):
    pins = []
    for line in text.replace("\\\n", " ").splitlines():
        tokens = split(line, comments=True)
        if tokens:
            pin, *hashes = tokens
            require(PIN.fullmatch(pin) and hashes and all(HASH_OPTION.fullmatch(item) for item in hashes),
                    "Build constraints must use exact versions and SHA-256 hashes.")
            pins.append(pin)
    require(pins and len(pins) == len(set(pins)), "Expected distinct, pinned build dependencies.")
    return sorted(pins)


def read_inputs(wheel, wheel_sha, source, source_sha):
    require(hash_file(wheel) == wheel_sha, "Wheel SHA-256 differs from its pin.")
    require(hash_file(source) == source_sha, "Source archive SHA-256 differs from its pin.")
    check_source_and_wheel(source, wheel)

    with open_tar(source, "r:gz") as archive:
        root = source.name.removesuffix(".tar.gz")
        project_file = archive.extractfile(f"{root}/pyproject.toml").read()
        lock_file = archive.extractfile(f"{root}/uv.lock").read()
        build_file = archive.extractfile(f"{root}/.github/build-constraints.txt").read()
    configuration = tomllib.loads(project_file.decode())
    project = configuration["project"]
    extras = project.get("optional-dependencies", {})
    core = project.get("dependencies", [])
    with ZipFile(wheel) as archive:
        metadata_name = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        metadata = BytesParser().parsebytes(archive.read(metadata_name))

    direct_pins = [*core, *(pin for requirements in extras.values() for pin in requirements)]
    require(all(PIN.fullmatch(pin) for pin in direct_pins), "Project requirements must use exact versions.")
    expected_metadata = [*core, *(f"{pin}; extra == '{name}'" for name, requirements in extras.items()
                                  for pin in requirements)]
    require(sorted(metadata.get_all("Provides-Extra", [])) == sorted(extras)
            and sorted(metadata.get_all("Requires-Dist", [])) == sorted(expected_metadata),
            "Wheel dependency metadata differs from the source project.")

    packages = tomllib.loads(lock_file.decode())["package"]
    own = [row for row in packages if row["name"] == project["name"]]
    require(len(own) == 1 and own[0]["version"] == project["version"],
            "Lockfile does not identify the candidate package.")
    runtime = sorted({f"{row['name']}=={row['version']}" for row in packages if row["name"] != project["name"]})
    require(all(PIN.fullmatch(pin) for pin in runtime) and set(direct_pins) <= set(runtime),
            "Lockfile omits exact pinned direct project dependencies.")
    build = build_pins(build_file.decode())
    require(set(configuration["build-system"]["requires"]) <= set(build),
            "Build constraints omit a direct build dependency.")
    return {
        "schema_version": 1, "name": project["name"], "version": project["version"],
        "wheel": {"filename": wheel.name, "sha256": wheel_sha},
        "source": {"filename": source.name, "sha256": source_sha},
        "inputs_sha256": {"pyproject.toml": sha256(project_file).hexdigest(), "uv.lock": sha256(lock_file).hexdigest(),
                          ".github/build-constraints.txt": sha256(build_file).hexdigest()},
        "core_requires": core, "optional_requires": extras,
        "runtime_lock_pins": runtime, "build_constraint_pins": build,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wheel", "source", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("wheel-sha256", "source-sha256"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        report = read_inputs(args.wheel, args.wheel_sha256, args.source, args.source_sha256)
        args.out.mkdir()
        for filename, field in (("runtime.txt", "runtime_lock_pins"), ("build.txt", "build_constraint_pins")):
            (args.out / filename).write_text("".join(f"{pin}\n" for pin in report[field]), encoding="utf-8")
        (args.out / "inventory.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (BadZipFile, KeyError, OSError, StopIteration, TarError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
