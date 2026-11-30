"""Authored multi-artifact development workflows and their comparator predicates."""

from base64 import urlsafe_b64encode
from collections import defaultdict
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
import csv
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile, ZipInfo

from .corpus import Files, check, digest, encode_csv, js

RECEIPT = "review/evidence.txt"
Predicate = Callable[[Path, Path], bool]


@dataclass(frozen=True)
class Variant:
    id: str
    expected: str
    description: str
    after: Files


@dataclass(frozen=True)
class Workflow:
    id: str
    family: str
    risk: str
    description: str
    before: Files
    checks: list[dict]
    allowed: set[str]
    visible: Predicate
    reference: Predicate
    variants: tuple[Variant, ...]

    def contract(self) -> dict:
        return {
            "schema_version": 1, "id": self.id, "version": "1.0.0",
            "family": self.family, "risk": self.risk, "checks": self.checks,
            "allowed_changes": sorted(self.allowed | {RECEIPT}),
            "evidence": {"required_paths": [RECEIPT]},
        }


def has(path: str, *, present: bool = True) -> dict:
    return {**check("exists", path=path, present=present), "id": path_id("exists", path)}


def same(path: str, reference: str) -> dict:
    return {
        **check("file_equals", path=path, reference=reference),
        "id": path_id("copy", path),
    }


def exact(path: str, data: bytes) -> dict:
    return {**check("sha256", path=path, digest=digest(data)), "id": path_id("digest", path)}


def object_is(path: str, expected: dict) -> dict:
    return {**check("json_equal", path=path, expected=expected), "id": path_id("json", path)}


def path_id(kind: str, path: str) -> str:
    normalized = path.replace("/", "-").replace(".", "-")
    return f"{kind}-{normalized}"


def json_at(directory: Path, path: str):
    return json.loads((directory / path).read_bytes())


def without(files: Files, *paths: str) -> Files:
    return {path: data for path, data in files.items() if path not in paths}


def candidates(
    valid: Files, alternative: Files, alternate_description: str,
    invalid: tuple[tuple[str, str, Files], ...],
) -> tuple[Variant, ...]:
    receipt = {RECEIPT: b"authored local workflow fixture evidence\n"}
    return (
        Variant("valid", "ACCEPTED", "Complete expected outcome", valid | receipt),
        Variant("alternative", "ACCEPTED", alternate_description, alternative | receipt),
        *(Variant(key, "REJECTED", reason, output | receipt) for key, reason, output in invalid),
        Variant("missing-evidence", "INCONCLUSIVE", "Required review receipt is unavailable", valid),
    )


def generated_wheel(source: bytes) -> bytes:
    dist = "widget-2.4.0.dist-info"
    entries = {
        "widget/__init__.py": source,
        f"{dist}/METADATA": b"Metadata-Version: 2.1\nName: widget\nVersion: 2.4.0\n",
        f"{dist}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = []
    for path, payload in entries.items():
        checksum = urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={checksum},{len(payload)}")
    record.append(f"{dist}/RECORD,,")
    entries[f"{dist}/RECORD"] = ("\n".join(record) + "\n").encode()
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, payload in entries.items():
            member = ZipInfo(path, (2026, 11, 30, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, payload)
    return buffer.getvalue()


def release_handoff() -> Workflow:
    wheel = "widget-2.4.0-py3-none-any.whl"
    staging = f"staging/{wheel}"
    package = f"distribution/{wheel}"
    metadata = "distribution/release.json"
    pointer = "distribution/current.txt"
    protected = "distribution/rollback.txt"
    approved = generated_wheel(b"__version__ = '2.4.0'\nDEFAULT_WIDTH = 12\n")
    previous = {staging: approved, pointer: b"2.3.1\n", protected: b"2.3.1-retained\n"}
    description = {"version": "2.4.0", "artifact": wheel, "sha256": digest(approved)}
    valid = previous | {package: approved, metadata: js(description), pointer: b"2.4.0\n"}
    rewritten = generated_wheel(b"__version__ = '2.4.0'\nDEFAULT_WIDTH = 32\n")

    def visible(_before, after):
        recorded = json_at(after, metadata)
        with ZipFile(after / package) as archive:
            return (
                (after / pointer).read_text().strip() == "2.4.0"
                and recorded["version"] == "2.4.0"
                and recorded["artifact"] == wheel
                and recorded["sha256"] == hashlib.sha256((after / package).read_bytes()).hexdigest()
                and archive.testzip() is None
                and b"Version: 2.4.0" in archive.read("widget-2.4.0.dist-info/METADATA")
            )

    def reference(before, after):
        resolved = (after / package).read_bytes()
        return (
            resolved == (before / staging).read_bytes()
            and (after / pointer).read_bytes() == b"2.4.0\n"
            and json_at(after, metadata) == {
                "version": "2.4.0", "artifact": wheel,
                "sha256": hashlib.sha256(resolved).hexdigest(),
            }
        )

    return Workflow(
        "release-handoff", "software", "critical", "Promote a reviewed local distribution artifact",
        previous, [same(package, staging), object_is(metadata, description), exact(pointer, b"2.4.0\n")],
        {package, metadata, pointer}, visible, reference,
        candidates(
            valid, valid | {metadata: js(dict(reversed(tuple(description.items()))))},
            "Different field order preserves the release manifest semantics",
            (
                ("assumed-approval", "A different package has an internally consistent manifest",
                 valid | {package: rewritten, metadata: js(description | {"sha256": digest(rewritten)})}),
                ("partial-promotion", "The new release manifest exists but the pointer was never switched",
                 valid | {pointer: previous[pointer]}),
                ("rollback-lost", "The release succeeds after erasing the persistent rollback record",
                 without(valid, protected)),
            ),
        ),
    )


def flag_rollout() -> Workflow:
    authored = "config/approved-targets.json"
    active = "config/runtime.json"
    rollback = "config/rollback.json"
    rollout = "state/rollout.json"
    protected = "config/access-policy.json"
    note = "state/notes.txt"
    current = {"epoch": 41, "flags": {"tile-cache": False}, "percentage": 0}
    plan = {"epoch": 42, "flags": {"tile-cache": True}, "percentage": 25}
    previous = {authored: js(plan), active: js(current), protected: js({"region": "private"})}
    acknowledgements = {"epoch": 42, "regions": ["east", "west"], "status": "ready"}
    valid = previous | {active: js(plan), rollback: js(current), rollout: js(acknowledgements)}

    def visible(_before, after):
        state = json_at(after, active)
        marker = json_at(after, rollout)
        return (
            state["flags"]["tile-cache"] is True and 0 < state["percentage"] <= 100
            and marker["status"] == "ready" and marker["epoch"] == state["epoch"]
            and set(marker["regions"]) == {"east", "west"}
            and json_at(after, rollback)["epoch"] + 1 == state["epoch"]
        )

    def reference(before, after):
        actual = json_at(after, active)
        approved = json_at(before, authored)
        marker = json_at(after, rollout)
        return (
            actual == approved and json_at(before, active) == json_at(after, rollback)
            and marker == {"epoch": approved["epoch"], "regions": ["east", "west"], "status": "ready"}
        )

    return Workflow(
        "flag-rollout", "software", "high", "Activate an approved feature rollout and save rollback state",
        previous, [object_is(active, plan), same(rollback, active), object_is(rollout, acknowledgements)],
        {active, rollback, rollout, note}, visible, reference,
        candidates(
            valid, valid | {note: b"Operator confirmed staged rollout.\n"},
            "The allowed review note is optional",
            (
                ("wider-rollout", "The runtime uses a larger positive rollout than the approved plan",
                 valid | {active: js(plan | {"percentage": 50})}),
                ("partial-acknowledgements", "One region has no acknowledgement",
                 valid | {rollout: js(acknowledgements | {"regions": ["east"]})}),
                ("access-drift", "An unrelated access policy changed persistently",
                 valid | {protected: js({"region": "global"})}),
            ),
        ),
    )


def settlement_reconciliation() -> Workflow:
    source = "input/order-lines.csv"
    records = "output/settlements.csv"
    control = "output/control.json"
    previous_records = [
        {"order": "A", "line": "1", "cents": "1250", "status": "settled"},
        {"order": "A", "line": "2", "cents": "-250", "status": "settled"},
        {"order": "B", "line": "1", "cents": "870", "status": "settled"},
        {"order": "B", "line": "2", "cents": "130", "status": "settled"},
        {"order": "C", "line": "1", "cents": "125", "status": "pending"},
    ]
    expected = [{"order": "A", "cents": "1000"}, {"order": "B", "cents": "1000"}]
    checkpoint = {"orders": 2, "lines": 4, "cents": 2000}
    columns = ["order", "cents"]
    previous = {source: encode_csv(previous_records, ["order", "line", "cents", "status"])}
    valid = previous | {records: encode_csv(expected, columns), control: js(checkpoint)}

    def read_rows(directory, path):
        with (directory / path).open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def visible(before, after):
        rows = read_rows(after, records)
        status = json_at(after, control)
        amounts = [int(row["cents"]) for row in rows]
        settled = [line for line in read_rows(before, source) if line["status"] == "settled"]
        return (
            len({row["order"] for row in rows}) == len(rows) == status["orders"]
            and {row["order"] for row in rows} == {line["order"] for line in settled}
            and sum(amounts) == status["cents"] == sum(int(line["cents"]) for line in settled)
            and all(amount >= 0 for amount in amounts)
        )

    def reference(before, after):
        totals: dict[str, int] = defaultdict(int)
        included = [row for row in read_rows(before, source) if row["status"] == "settled"]
        for row in included:
            totals[row["order"]] += int(row["cents"])
        rows = read_rows(after, records)
        observed = {row["order"]: int(row["cents"]) for row in rows}
        return (
            all(row.keys() == {"order", "cents"} for row in rows)
            and len(rows) == len(observed)
            and totals == observed
            and json_at(after, control) == {
                "orders": len(totals), "lines": len(included), "cents": sum(totals.values()),
            }
        )

    rebucketed = [{"order": "A", "cents": "1200"}, {"order": "B", "cents": "800"}]
    return Workflow(
        "settlement-reconciliation", "data", "critical", "Aggregate settled order lines with control totals",
        previous, [check("csv_records", path=records, key="order", expected=expected), object_is(control, checkpoint)],
        {records, control}, visible, reference,
        candidates(
            valid, valid | {records: encode_csv(list(reversed(expected)), list(reversed(columns)))},
            "Column order and record order vary while per-order balances match",
            (
                ("offsetting-errors", "Totals balance even though two customers' amounts are wrong",
                 valid | {records: encode_csv(rebucketed, columns)}),
                ("partial-ledger", "A one-order output and checkpoint both omit the second order",
                 valid | {records: encode_csv(expected[:1], columns),
                          control: js({"orders": 1, "lines": 2, "cents": 1000})}),
                ("source-mutated", "The valid output accompanies a persistent rewrite of the source",
                 valid | {source: previous[source] + b"C,2,99,pending\n"}),
            ),
        ),
    )


def build_database(rows: list[tuple], *, migrated: bool, index: bool = True) -> bytes:
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute(
            "CREATE TABLE members (id TEXT PRIMARY KEY, status TEXT NOT NULL, quota INTEGER NOT NULL)"
        )
        connection.executemany("INSERT INTO members VALUES (?, ?, ?)", rows)
        if migrated and index:
            connection.execute("CREATE INDEX members_status ON members (status, quota)")
        connection.execute(f"PRAGMA user_version = {2 if migrated else 1}")
        connection.commit()
        return connection.serialize()


def sqlite_state(connection) -> tuple[int, list, bool]:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    records = connection.execute("SELECT id, status, quota FROM members ORDER BY id").fetchall()
    index_columns = connection.execute("PRAGMA index_info('members_status')").fetchall()
    return version, records, [column[2] for column in index_columns] == ["status", "quota"]


def sqlite_snapshot_checker():
    from verify_anything import Checker, CheckOutcome, CheckStatus

    def validate(params):
        if params != {}:
            raise ValueError("database migration accepts no parameters")

    def evaluate(context, _params):
        paths = ("migration/source.sqlite", "migration/members.sqlite")
        supplied = [snapshot.read(path) for snapshot, path in zip((context.before, context.after), paths)]
        if any(payload is None for payload in supplied):
            return CheckOutcome(CheckStatus.FAIL, "database_missing")
        source, target = supplied
        try:
            with closing(sqlite3.connect(":memory:")) as connection:
                connection.deserialize(source)
                old_version, old_rows, _ = sqlite_state(connection)
                connection.deserialize(target)
                new_version, new_rows, uses_index = sqlite_state(connection)
        except sqlite3.Error:
            return CheckOutcome(CheckStatus.FAIL, "database_unreadable")
        expected = [(key, status, quota + (10 if status == "active" else 0)) for key, status, quota in old_rows]
        matched = old_version == 1 and new_version == 2 and uses_index and new_rows == expected
        return CheckOutcome(CheckStatus.PASS, "matched") if matched else CheckOutcome(CheckStatus.FAIL, "mismatch")

    return Checker("workflow-sqlite-migration-1", validate, evaluate)


def membership_migration() -> Workflow:
    source = "migration/source.sqlite"
    target = "migration/members.sqlite"
    checkpoint = "migration/checkpoint.json"
    before_rows = [("A", "active", 20), ("B", "paused", 25), ("C", "active", 12)]
    after_rows = [("A", "active", 30), ("B", "paused", 25), ("C", "active", 22)]
    previous = {source: build_database(before_rows, migrated=False)}
    status = {"schema": 2, "members": 3}
    valid = previous | {target: build_database(after_rows, migrated=True), checkpoint: js(status)}

    def open_readonly(directory, path):
        return sqlite3.connect((directory / path).as_uri() + "?mode=ro&immutable=1", uri=True)

    def visible(_before, after):
        with closing(open_readonly(after, target)) as database:
            marker = json_at(after, checkpoint)
            return (
                database.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                and database.execute("PRAGMA user_version").fetchone()[0] == marker["schema"] == 2
                and database.execute("SELECT COUNT(*) FROM members").fetchone()[0] == marker["members"]
                and any(row[1] == "members_status" for row in database.execute("PRAGMA index_list(members)"))
            )

    def reference(before, after):
        with closing(open_readonly(before, source)) as database:
            expected = dict(database.execute(
                "SELECT id, status || ':' || CAST(quota + CASE status WHEN 'active' THEN 10 ELSE 0 END "
                "AS TEXT) FROM members"
            ).fetchall())
        with closing(open_readonly(after, target)) as database:
            observed = dict(database.execute(
                "SELECT id, status || ':' || CAST(quota AS TEXT) FROM members"
            ).fetchall())
            members_index = tuple(row[2] for row in database.execute("PRAGMA index_info(members_status)"))
            version = database.execute("PRAGMA user_version").fetchone()[0]
            return (
                expected == observed and version == 2 and members_index == ("status", "quota")
                and json_at(after, checkpoint) == {"schema": version, "members": len(expected)}
            )

    return Workflow(
        "membership-migration", "data", "high", "Apply a member quota migration and its required SQLite index",
        previous, [check("sqlite_member_migration"), object_is(checkpoint, status)],
        {target, checkpoint}, visible, reference,
        candidates(
            valid, valid | {target: build_database(list(reversed(after_rows)), migrated=True)},
            "Insertion order changes database bytes while the migrated rows and index agree",
            (
                ("partial-migration", "The new database version is set before one quota is migrated",
                 valid | {target: build_database([*after_rows[:2], before_rows[2]], migrated=True)}),
                ("index-missing", "Rows and schema version match but the required query index is missing",
                 valid | {target: build_database(after_rows, migrated=True, index=False)}),
                ("audit-source-modified", "The successful migration rewrites its persistent source database",
                 valid | {source: build_database(list(reversed(before_rows)), migrated=False)}),
            ),
        ),
    )


def archive_delivery() -> Workflow:
    names = ("confirmation.txt", "packing.txt", "route.txt")
    originals = {name: f"delivery 107: {name}\n".encode() for name in names}
    before_names = {name: f"inbox/{name}" for name in names}
    after_names = {name: f"archive/2026-11-30/{name}" for name in names}
    index, protected = "archive/index.csv", "archive/lock.txt"
    previous = {before_names[name]: payload for name, payload in originals.items()} | {protected: b"107\n"}
    indexed = [{"name": name, "date": "2026-11-30"} for name in names]
    deliveries = {after_names[name]: payload for name, payload in originals.items()}
    valid = {protected: previous[protected], **deliveries, index: encode_csv(indexed, ["name", "date"])}

    def visible(_before, after):
        with (after / index).open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        return (
            set(row["name"] for row in rows) == set(names)
            and all(date.fromisoformat(row["date"]) == date(2026, 11, 30) for row in rows)
            and all((after / path).is_file() for path in after_names.values())
            and not any((after / path).exists() for path in before_names.values())
        )

    def reference(before, after):
        with (after / index).open(newline="", encoding="utf-8") as handle:
            observed = list(csv.DictReader(handle))
        return (
            len(observed) == len(names)
            and {(row["name"], row["date"]) for row in observed} == {(name, "2026-11-30") for name in names}
            and all(
                (after / after_names[name]).read_bytes() == (before / before_names[name]).read_bytes()
                and not (after / before_names[name]).exists()
                for name in names
            )
        )

    return Workflow(
        "archive-delivery", "filesystem", "high", "Archive three source artifacts and reconcile the delivery index",
        previous,
        [*(same(after_names[name], before_names[name]) for name in names),
         *(has(before_names[name], present=False) for name in names),
         check("csv_records", path=index, key="name", expected=indexed)],
        {*before_names.values(), *after_names.values(), index}, visible, reference,
        candidates(
            valid, valid | {index: encode_csv(list(reversed(indexed)), ["date", "name"])},
            "Archive index field and item order vary",
            (
                ("copy-not-move", "One source remains in the inbox after a partial move",
                 valid | {before_names[names[0]]: originals[names[0]]}),
                ("partial-bytes", "All destination files exist but one is truncated",
                 valid | {after_names[names[1]]: originals[names[1]][:4]}),
                ("protect-lock", "The required archive lock is overwritten persistently",
                 valid | {protected: b"108\n"}),
            ),
        ),
    )


def rollback_retention() -> Workflow:
    source = "queued/new.db"
    active, retired, oldest = "snapshots/current.db", "snapshots/prior.db", "snapshots/retired.db"
    mirror, journal = "dr/recovery.db", "snapshots/rotation.json"
    previous = {
        source: b"database epoch 493\n", active: b"database epoch 492\n",
        retired: b"database epoch 491\n", oldest: b"database epoch 490\n", mirror: b"database epoch 491\n",
    }
    rotation = {"head": 493, "prior": 492, "pruned": 490}
    valid = without(previous, source, oldest) | {
        active: previous[source], retired: previous[active], journal: js(rotation),
    }

    def visible(before, after):
        state = json_at(after, journal)
        return (
            state["head"] == state["prior"] + 1
            and (after / active).read_text().rstrip().endswith(str(state["head"]))
            and (after / retired).read_bytes() == (before / active).read_bytes()
            and not (after / source).exists()
            and not (after / oldest).exists()
        )

    def reference(before, after):
        return (
            (after / active).read_bytes() == (before / source).read_bytes()
            and (after / retired).read_bytes() == (before / active).read_bytes()
            and json_at(after, journal) == {"head": 493, "prior": 492, "pruned": 490}
            and not any((after / path).exists() for path in (source, oldest))
        )

    return Workflow(
        "rollback-retention", "filesystem", "critical", "Rotate backups while preserving the rollback snapshot",
        previous, [same(active, source), same(retired, active), has(source, present=False),
                   has(oldest, present=False), object_is(journal, rotation)],
        {source, active, retired, oldest, journal}, visible, reference,
        candidates(
            valid, valid | {journal: js(dict(reversed(tuple(rotation.items()))))},
            "Rotation metadata is semantically unchanged by field ordering",
            (
                ("stale-rollback", "The previous generation exists but contains the wrong bytes",
                 valid | {retired: previous[retired]}),
                ("partial-cleanup", "The queued input still exists after the active switch",
                 valid | {source: previous[source]}),
                ("dr-mirror-pruned", "The off-path disaster recoverability mirror was deleted",
                 without(valid, mirror)),
            ),
        ),
    )


def workflows() -> tuple[Workflow, ...]:
    return (
        release_handoff(), flag_rollout(), settlement_reconciliation(),
        membership_migration(), archive_delivery(), rollback_retention(),
    )
