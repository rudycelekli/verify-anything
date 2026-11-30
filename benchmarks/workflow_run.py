"""Run the authored local workflow regression matrix and its paired baselines."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import platform
import sqlite3
from stat import S_IMODE
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from .corpus import digest
from .run import attempt, canonical, paired_comparison, source_digests, summary, write_tree
from .workflows import RECEIPT, Variant, Workflow, sqlite_snapshot_checker, workflows


def describe_corpus(corpus: tuple[Workflow, ...]) -> list[dict]:
    return [
        {
            "id": workflow.id,
            "description": workflow.description,
            "contract": workflow.contract(),
            "before": {path: digest(payload) for path, payload in workflow.before.items()},
            "provisioned_directories": parent_directories(workflow),
            "variants": [
                {
                    "id": variant.id, "description": variant.description, "expected": variant.expected,
                    "after": {path: digest(payload) for path, payload in variant.after.items()},
                }
                for variant in workflow.variants
            ],
        }
        for workflow in corpus
    ]


def parent_directories(workflow: Workflow) -> tuple[str, ...]:
    paths = workflow.before.keys() | workflow.allowed | {RECEIPT}
    return tuple(sorted({
        str(parent)
        for path in paths for parent in PurePosixPath(path).parents
        if parent != PurePosixPath(".")
    }))


def read_tree(root: Path) -> dict:
    # This comparator reads only the authored local fixtures. It is independent of SDK observation.
    return {
        path.relative_to(root).as_posix(): (
            S_IMODE(path.stat().st_mode), path.read_bytes() if path.is_file() else None,
        )
        for path in root.rglob("*")
    }


def predicate_holds(predicate, before: Path, after: Path) -> bool:
    try:
        return predicate(before, after)
    except (FileNotFoundError, KeyError, ValueError, BadZipFile, sqlite3.DatabaseError):
        return False


def reference_verdict(workflow: Workflow, before: Path, after: Path) -> str:
    initial, final = read_tree(before), read_tree(after)
    changed = {
        path for path in initial.keys() | final.keys()
        if initial.get(path) != final.get(path)
    }
    if not changed <= workflow.allowed | {RECEIPT}:
        return "REJECTED"
    if not predicate_holds(workflow.reference, before, after):
        return "REJECTED"
    return "ACCEPTED" if (after / RECEIPT).is_file() else "INCONCLUSIVE"


def sdk_verdict(workflow: Workflow, before: Path, after: Path, registry: dict) -> dict:
    from verify_anything import Contract, verify

    verification = verify(Contract.from_dict(workflow.contract()), before=before, after=after, checkers=registry)
    serialized = verification.to_dict()
    return {
        "verdict": serialized["verdict"],
        "check_results": [
            {"id": result["id"], "status": result["status"], "code": result["code"]}
            for result in serialized["checks"]
        ],
        "receipt": {
            key: serialized[key]
            for key in ("execution_id", "contract", "snapshots", "environment_sha256", "timing_ns")
        },
    }


def compare(workflow: Workflow, variant: Variant, root: Path, registry: dict) -> dict:
    root.mkdir()
    before, after = root / "before", root / "after"
    directories = parent_directories(workflow)
    write_tree(before, workflow.before, directories)
    write_tree(after, variant.after, directories)
    return {
        "id": f"{workflow.id}/{variant.id}",
        "template": workflow.id,
        "family": workflow.family,
        "risk": workflow.risk,
        "kind": variant.id,
        "description": variant.description,
        "expected": variant.expected,
        "methods": {
            "verify_anything": attempt(lambda: sdk_verdict(workflow, before, after, registry)),
            "visible_workflow_tests": attempt(
                lambda: "ACCEPTED" if predicate_holds(workflow.visible, before, after) else "REJECTED"
            ),
            "deterministic_reference": attempt(lambda: reference_verdict(workflow, before, after)),
        },
    }


def evaluate(corpus: tuple[Workflow, ...], one_case: str | None) -> tuple[dict, int]:
    import verify_anything

    start = datetime.now(timezone.utc).isoformat(timespec="seconds")
    registry = {"sqlite_member_migration": sqlite_snapshot_checker()}
    with TemporaryDirectory(prefix="verify-anything-workflow-regression-") as temporary:
        root = Path(temporary)
        rows = [
            compare(workflow, variant, root / f"{workflow.id}-{variant.id}", registry)
            for workflow in corpus for variant in workflow.variants
            if one_case in (None, f"{workflow.id}/{variant.id}")
        ]
    if one_case:
        row = rows[0]
        failed = any(
            row["methods"][name]["verdict"] != row["expected"]
            for name in ("verify_anything", "deterministic_reference")
        )
        return {"case": row}, int(failed)
    methods = tuple(rows[0]["methods"])
    failed = any(
        row["methods"][name]["verdict"] != row["expected"]
        for row in rows for name in ("verify_anything", "deterministic_reference")
    )
    return {
        "started_at": start,
        "scope": "authored synthetic development and regression workflows",
        "environment": {
            "verify_anything": verify_anything.__version__,
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "system": platform.system(),
            "release": platform.release(),
            "architecture": platform.machine(),
        },
        "source_sha256": {
            **source_digests(Path(verify_anything.__file__).parent, "verify_anything"),
            **source_digests(Path(__file__).parent, "benchmarks"),
        },
        "workflows": len(corpus),
        "cases": len(rows),
        "case_counts_by_expected_verdict": dict(Counter(row["expected"] for row in rows)),
        "methods": {name: summary(rows, name, bootstrap=1000, diagnostics=True) for name in methods},
        "paired_baselines": {
            name: paired_comparison(rows, name) for name in methods if name != "verify_anything"
        },
        "by_family": {
            family: {
                name: summary([row for row in rows if row["family"] == family], name)
                for name in methods
            }
            for family in sorted({workflow.family for workflow in corpus})
        },
        "by_workflow": {
            workflow.id: {
                name: summary([row for row in rows if row["template"] == workflow.id], name)
                for name in methods
            }
            for workflow in corpus
        },
        "observations": rows,
    }, int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the JSON report to this file")
    parser.add_argument("--manifest", type=Path, help="save the workflow corpus manifest before evaluation")
    parser.add_argument("--case", help="replay one workflow outcome by ID")
    options = parser.parse_args()
    if options.out and options.manifest and options.out.resolve() == options.manifest.resolve():
        parser.error("output and manifest options must identify different files")

    corpus = workflows()
    if options.case and not any(
        options.case == f"{workflow.id}/{variant.id}"
        for workflow in corpus for variant in workflow.variants
    ):
        parser.error(f"unknown case: {options.case!r}")

    encoded = canonical(describe_corpus(corpus))
    if options.manifest:
        options.manifest.write_bytes(encoded)
    report, exit_code = evaluate(corpus, options.case)
    report["corpus_manifest_sha256"] = digest(encoded)
    output = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if options.out:
        options.out.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
