"""Check reproducibility, wheel RECORD and source correspondence for CI builds."""

import argparse
from base64 import urlsafe_b64encode
from csv import reader
from email.parser import BytesParser
from hashlib import file_digest, sha256
from io import StringIO
from pathlib import Path, PurePosixPath
from stat import S_IFMT, S_IFREG
from tarfile import TarError, open as open_tar
import tomllib
from zipfile import BadZipFile, ZipFile


REQUIRED_SDIST = {
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "PKG-INFO",
    "README.md",
    "SECURITY.md",
    "docs/CONTRACTS.md",
    "examples/replay.sh",
    "pyproject.toml",
    "skills/verify-anything/SKILL.md",
    "src/verify_anything/contract.schema.json",
    "tests/test_core.py",
    "uv.lock",
    ".github/build-constraints.txt",
    ".github/scripts/check_distribution.py",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def hash_file(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def check_path(name):
    path = PurePosixPath(name)
    require(path.parts and not path.is_absolute() and path.as_posix() == name, f"Unsafe archive path: {name!r}")
    require(".." not in path.parts and "\\" not in name, f"Unsafe archive path: {name!r}")
    private_names = {".git", ".venv", ".verify-anything", "__pycache__"}
    private_suffixes = {".docx", ".pyc", ".pyo"}
    require(
        not private_names.intersection(path.parts) and
        not any(part == ".env" or part.startswith(".env.") for part in path.parts)
        and path.suffix.lower() not in private_suffixes,
        f"Private or generated path in archive: {name!r}",
    )
    return path


def check_source_and_wheel(source_path, wheel_path):
    with open_tar(source_path, "r:gz") as source, ZipFile(wheel_path) as wheel:
        tar_members = source.getmembers()
        tar_paths = {check_path(member.name): member for member in tar_members}
        require(len(tar_paths) == len(tar_members), "Duplicate sdist paths.")
        expected_root = source_path.name.removesuffix(".tar.gz")
        require(all(path.parts[0] == expected_root for path in tar_paths), "Unexpected sdist root.")
        require(
            all(member.isfile() or member.isdir() for member in tar_members),
            "Sdist contains a non-file or non-directory member.",
        )
        source_files = {
            path.relative_to(expected_root).as_posix(): member
            for path, member in tar_paths.items() if member.isfile()
        }
        require(REQUIRED_SDIST <= source_files.keys(), f"Missing sdist files: {sorted(REQUIRED_SDIST - source_files.keys())}")
        project = tomllib.loads(source.extractfile(source_files["pyproject.toml"]).read().decode())["project"]

        members = wheel.infolist()
        names = {check_path(member.filename).as_posix() for member in members}
        require(len(names) == len(members), "Duplicate wheel paths.")
        require(
            all(S_IFMT(member.external_attr >> 16) in {0, S_IFREG} for member in members),
            "Wheel contains a non-regular member.",
        )
        records = [name for name in names if name.endswith(".dist-info/RECORD")]
        require(len(records) == 1, "Wheel must contain exactly one RECORD.")
        record = records[0]
        metadata_dir = record.removesuffix("/RECORD")
        require(all(name.startswith(("verify_anything/", f"{metadata_dir}/")) for name in names), "Unexpected wheel member.")
        require("verify_anything/contract.schema.json" in names, "Wheel omitted the contract schema.")
        require(f"{metadata_dir}/licenses/LICENSE" in names, "Wheel omitted the license.")
        metadata = BytesParser().parsebytes(wheel.read(f"{metadata_dir}/METADATA"))
        require(metadata["Name"] == project["name"], "Project name disagrees with wheel metadata.")
        require(metadata["Version"] == project["version"], "Project version disagrees with wheel metadata.")

        rows = list(reader(StringIO(wheel.read(record).decode("utf-8"), newline="")))
        require(all(len(row) == 3 for row in rows), "Invalid wheel RECORD columns.")
        require(len(rows) == len(names) and {row[0] for row in rows} == names, "Wheel RECORD coverage mismatch.")
        for name, digest, size in rows:
            if name == record:
                require(not digest and not size, "Wheel RECORD entry must omit its digest and size.")
                continue
            content = wheel.read(name)
            encoded = urlsafe_b64encode(sha256(content).digest()).rstrip(b"=").decode("ascii")
            require(digest == f"sha256={encoded}" and size == str(len(content)), f"Wheel RECORD mismatch: {name}")
            if name.startswith("verify_anything/"):
                source_name = f"src/{name}"
                require(source_name in source_files, f"Missing corresponding sdist source: {source_name}")
                source_content = source.extractfile(source_files[source_name]).read()
                require(source_content == content, f"Wheel content differs from sdist: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    try:
        first = {item.name: item for item in args.first.iterdir()}
        second = {item.name: item for item in args.second.iterdir()}
        sources = [item for item in first.values() if item.name.endswith(".tar.gz")]
        wheels = [item for item in first.values() if item.name.endswith(".whl")]
        require(len(first) == 2 and len(sources) == len(wheels) == 1, "Expected one wheel and one sdist.")
        require(first.keys() == second.keys(), "Rebuild emitted different distribution filenames.")
        for name, artifact in sorted(first.items()):
            digest = hash_file(artifact)
            require(digest == hash_file(second[name]), f"Rebuild changed artifact bytes: {name}")
            print(f"{digest}  {name}")
        check_source_and_wheel(sources[0], wheels[0])
        print("Verified matching rebuilds, wheel RECORD and corresponding source files.")
    except (BadZipFile, KeyError, OSError, TarError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
