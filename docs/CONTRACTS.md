# Contracts and adapters

## Contract v1

The contract is UTF-8 JSON. [JSON Schema](../src/verify_anything/contract.schema.json) supports editors and tooling. The runtime additionally enforces check-specific parameters, distinct IDs, normalized paths, numeric precision, and custom checker registration. Unknown fields, duplicate JSON object keys and nonfinite numbers are invalid.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1`. |
| `id`, `version` | Reviewer-defined immutable identity and revision. Change the revision when intent changes. |
| `family` | `software`, `data`, or `filesystem`. |
| `risk` | `low`, `medium`, `high`, or `critical`. Risk is recorded in evidence. |
| `allowed_changes` | Exact relative paths allowed to be added, removed or changed. Changes include directory creation/removal and file or directory mode changes. The root entry is implicit. |
| `checks` | One to 1,000 entries. Each takes an `id`, `type`, `mandatory` flag and `params` object. At least one must be mandatory. |
| `evidence.required_paths` | Paths that must exist in the final snapshot. Optional field. A check can separately require that a given path is a regular file or declare a stronger invariant. |
| `limits` | Optional observation and evaluation budgets. Defaults are 1,000 entries, 1 MiB per file, 16 MiB total per snapshot, and 64 MiB of built-in evaluation reads. The respective maxima are 10,000 entries, 16 MiB, 64 MiB, and 256 MiB. |

Paths are exact, case-sensitive, slash-separated NFC Unicode names, without dot segments, control characters or backslashes. The observer measures regular file contents, entries and mode bits. Timestamps influence in-flight consistency checks and do not participate in cross-tree outcome comparison. Tree roots, ownership, ACLs, xattrs, external state and transient effects fall outside the observed outcome.

## Built-in checks

| Type | Parameters | Predicate |
| --- | --- | --- |
| `exists` | `path`, optional `present` (default true) | The final path exists or is absent as requested. |
| `changed` | `path` | Content, existence, kind, or mode differs across the snapshots. |
| `sha256` | `path`, lowercase hexadecimal `digest` | The final regular file has the declared SHA-256. |
| `file_equals` | `path`, `reference` | The final regular file has exactly the bytes of the initial reference file. A missing reference yields an unknown. |
| `text_contains` | `path`, nonempty `text` | A final UTF-8 file contains the substring. Use for literal content requirements. |
| `json_equal` | `path`, `expected`, optional `absolute_tolerance` | Recursive exact structure. Object key order is irrelevant, arrays remain ordered, and numbers compare in decimal arithmetic. A tolerance applies to each numeric leaf. Booleans remain distinct from numbers. |
| `json_pointer_equal` | `path`, `pointer`, `expected`, optional `absolute_tolerance` | Apply the `json_equal` comparison to the value selected by a JSON Pointer. |
| `csv_records` | `path`, `key`, `expected` | UTF-8 CSV with an exact header set and a unique, nonempty key per row. Column and record order are irrelevant. Every expected string cell must match and extra or duplicate records fail. |

Limits hold for the entire observed tree, even when the contract checks a small subset. A symbolic link, hard link, special file, filesystem boundary, unsupported path, or exhausted observation budget yields an inconclusive snapshot.

The `max_evaluation_bytes` budget counts the file bytes each built-in content check would examine. Repeated byte checks count separately. Mandatory checks receive budget before optional checks, within each group's declared order. A check without enough remaining budget reports `evaluation_byte_budget_exhausted` and is inconclusive. Trusted SDK adapters manage their own resources.

The default evaluation byte limit was introduced in 0.1.0a2. An older receipt that exceeded the current limit remains inspectable. Replay reports a disagreement if the new limit changes a recorded check.

### Checking one value in a JSON file

Use `json_pointer_equal` when the contract cares about a specific field in a configuration file or saved response. This check requires the first item in `checks` to report `ready`. [JSON Pointer specification](https://www.rfc-editor.org/rfc/rfc6901.html)

```json
{
  "id": "first-check-ready",
  "type": "json_pointer_equal",
  "mandatory": true,
  "params": {
    "path": "response.json",
    "pointer": "/checks/0/status",
    "expected": "ready"
  }
}
```

Use `""` to select the root value. Encode `/` as `~1` and `~` as `~0` inside a key. An unresolved pointer fails with `json_pointer_unresolved`. An existing JSON `null` can match an expected `null`. The entire file must parse as strict JSON, and its full size counts toward the evaluation budget for each check. The contract's allowed-path policy still applies to the entire snapshot.

JSON checks use a fixed decimal context. A number outside the parser's supported numeric range anywhere in the file produces an inconclusive check with `numeric_work_limit`, including outside the selected pointer. An older receipt created under a customized decimal context can report a replay disagreement if that context affected its recorded result.

JSON integers in contracts, receipts, and observed files may contain up to 4,300 digits, excluding the sign. A larger integer in an observed file fails the check with `invalid_json`. Contracts and receipts containing larger integers are outside the supported encoding. Python's integer conversion setting has no effect on this limit or on canonical receipt bytes.

## Observing an operation

If your integration controls the producer lifecycle, use a one-shot session to capture the same staged directory before and after the operation.

```python
from verify_anything import Contract, VerificationSession

contract = Contract.load("contract.json")
with VerificationSession(contract, directory="reviewer-staged-workspace") as session:
    if session.ready:
        # Run the separately authorized producer operation and wait for it to finish.
        run_producer()
    result = session.finish()
```

The session records the observation timestamps and holds the initial workspace descriptor until it observes the final state or the operator closes the session. Call `finish()` after the producer has stopped writing. The verifier reports its own work time apart from time spent running the producer. Use the integration's execution policy or the explicit [Docker candidate runner](RUNNER.md).

## Checker extensions

Use the SDK to pass a mapping of checker types to `Checker(version, validate, evaluate)` values. Names cannot shadow built-ins. Validate parameters strictly and raise `VerifyAnythingError` for invalid declarations. The evaluator receives an immutable pair of snapshots and a private copy of its parameters, and returns `CheckOutcome(CheckStatus, code)`. Use a short machine-readable code. Exceptions and malformed outcomes produce an inconclusive check. Pin extensions and change their version when checker semantics change.

Use [the external adapter example](../examples/external_checker.py) as a starting point. SDK replay requires the operator to supply the same registry. Replay compares recorded check versions and outcomes with the new run.

### POSIX shell adapters

Register a fixed reviewer-owned script using `verify_anything.shell.docker_shell_checker`. Set the exact local image ID, absolute Docker executable and authorized local Unix socket. The contract supplies an empty parameter object. The adapter supplies only two arguments, `/before` and `/after`. It mounts staged snapshots read-only, runs as UID/GID 65534 without network access or added capabilities, and applies memory, process, CPU and wall-clock limits. The engine ignores script output. Return 0 to pass, 1 for a proven failure and any other code for an unknown.

```python
from pathlib import Path
from verify_anything.shell import docker_shell_checker

adapter = docker_shell_checker(
    b'test -f "$2/result.txt" || exit 2; grep -qx ready "$2/result.txt"',
    docker=Path("/usr/bin/docker"),
    socket=Path("/var/run/docker.sock"),
    image="sha256:" + "<64-character local image ID>",
)
checkers = {"reviewer_shell": adapter}
```

The image and Docker daemon belong to the operator's trust boundary. Use a dedicated verifier-owned runtime for sensitive workloads. The configured timeout covers container start and guest wait. Image inspection, staging, container creation and cleanup have separate overhead. The adapter attempts cleanup even if the runner is interrupted. It offers a read-only content view and standardizes file access permissions. Use built-in snapshot metadata or a trusted Python adapter for mode-bit invariants.
