"""Verify GitHub alpha release metadata and downloaded assets against approved CI bytes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from .onboarding import canonical


def verify(metadata, approved, download, *, tag, commit, draft, tag_commit=None):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+a[0-9]+", tag) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected an alpha tag and a full source commit SHA")
    if metadata["tagName"] != tag or metadata["isDraft"] is not draft or metadata["isPrerelease"] is not True:
        raise ValueError("GitHub release tag, draft status, or prerelease status differs")
    if draft and metadata["targetCommitish"] != commit:
        raise ValueError("draft targets a different source commit")
    if (not draft or tag_commit is not None) and tag_commit != commit:
        raise ValueError("public tag resolves to a different source commit")

    version = tag[1:]
    names = (f"verify_anything-{version}-py3-none-any.whl", f"verify_anything-{version}.tar.gz", "SHA256SUMS")
    assets = {}
    expected_sums = []
    for name in names:
        matching = [item for item in metadata["assets"] if item["name"] == name]
        if len(matching) != 1:
            raise ValueError(f"GitHub release needs exactly one asset named {name}")
        asset = matching[0]
        payload = (approved / name).read_bytes()
        digest = sha256(payload).hexdigest()
        if (asset["state"] != "uploaded" or type(asset["size"]) is not int
                or asset["size"] != len(payload) or asset["digest"] != f"sha256:{digest}"):
            raise ValueError(f"GitHub asset metadata differs for {name}")
        if (download / name).read_bytes() != payload:
            raise ValueError(f"downloaded bytes differ from the CI artifact for {name}")
        if name == "SHA256SUMS":
            if payload != "".join(expected_sums).encode():
                raise ValueError("SHA256SUMS does not describe the approved distributions")
        else:
            expected_sums.append(f"{digest}  {name}\n")
        assets[name] = {"sha256": digest, "size_bytes": len(payload)}
    return {"schema_version": 1, "tag": tag, "source_commit": commit, "draft": draft, "assets": assets}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("metadata", "approved", "download", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--tag-commit", help="resolved tag commit, required for published prereleases")
    args = parser.parse_args()
    try:
        result = verify(json.loads(args.metadata.read_bytes()), args.approved, args.download, tag=args.tag,
                        commit=args.commit, draft=args.draft, tag_commit=args.tag_commit)
        with args.out.open("xb") as output:
            output.write(canonical(result) + b"\n")
    except (OSError, TypeError, ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
