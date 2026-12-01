"""Preview a proposed CSV contract on three saved outcomes."""

import json
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_anything import Contract, EvidenceStore, verify


def main():
    fixture = Path(__file__).resolve().parent / "data"
    original = Contract.load(fixture / "contract.json")
    proposal = original.to_dict()
    proposal["version"] = "2.0.0"
    proposal["checks"][0]["params"]["expected"][1]["amount"] = "25.00"

    with TemporaryDirectory(prefix="verify-anything-comparison-") as work:
        root = Path(work)
        store = EvidenceStore(root / "evidence")
        contract_file = root / "proposal.json"
        contract_file.write_text(json.dumps(proposal), encoding="utf-8")

        with TemporaryDirectory(dir=root) as inputs:
            source = Path(inputs)
            before = copytree(fixture / "before", source / "before")
            after = copytree(fixture / "after", source / "after")
            output = after / "export.csv"
            template = output.read_text(encoding="utf-8")
            run_ids = []
            for amount in ("20.00", "25.00", "30.00"):
                output.write_text(template.replace("20.00", amount), encoding="utf-8")
                run_ids.append(store.write(verify(original, before=before, after=after)))

        process = subprocess.run([sys.executable, "-I", "-m", "verify_anything", "compare-contract", *run_ids,
                                  "--contract", contract_file, "--evidence-dir", store.path],
                                 capture_output=True, check=False, timeout=20)
        report = json.loads(process.stdout)
        transitions = report["transitions"]
        if (process.returncode != 1 or report["runs_compared"] != 3 or report["runs_unavailable"] != 0
                or transitions["ACCEPTED"]["REJECTED"] != 1
                or transitions["REJECTED"]["ACCEPTED"] != 1 or transitions["REJECTED"]["REJECTED"] != 1):
            raise SystemExit("The saved outcomes did not produce the expected contract transitions.")
        sys.stdout.buffer.write(process.stdout)


if __name__ == "__main__":
    main()
