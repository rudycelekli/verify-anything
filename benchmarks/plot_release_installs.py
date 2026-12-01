"""Render retained public alpha 8 install and replay matrices."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from .public_install_summary import PYTHONS, RUNNERS


VERSION = "0.1.0a8"
WHEEL = f"verify_anything-{VERSION}-py3-none-any.whl"
RUN = re.compile(r"https://github\.com/rudycelekli/verify-anything/actions/runs/([0-9]+)")


def matrices(directory):
    original = json.loads((directory / f"{VERSION}.json").read_bytes())
    pin = original["published_files_sha256"][WHEEL]
    historical = original["direct_public_install"]
    count = len(historical["configurations"])
    if len({(row["runner"], ".".join(row["python"].split(".")[:2]))
            for row in historical["configurations"]}) != count or count != 16:
        raise ValueError("the original release matrix must cover 16 distinct configurations")
    trace = original["pip_response_trace"]
    rows = [
        (historical["verification_run"], count, count),
        (trace["verification_run"], trace["first_attempt_passed"], trace["latest_attempt_passed"]),
        *((item["run"], item["first_attempt_passed"], item["latest_attempt_passed"])
          for item in original["public_install_retry_history"]["runs"]),
    ]
    for source in sorted(directory.glob(f"{VERSION}-*.json")):
        record = json.loads(source.read_bytes())
        matrix = record.get("public_direct_install_matrix") or record.get("public_install_matrix")
        url = record.get("run") or record.get("hosted", {}).get("run") or record.get("rehearsal", {}).get("url")
        if matrix is None and "direct_public_install" in record:
            matrix = record["direct_public_install"]
            url = record["release_run"]
        if matrix is None:
            continue
        if record["wheel_sha256"] != pin:
            raise ValueError(f"{source.name} uses a different wheel")
        first = matrix.get("first_attempt_passed", matrix.get("first_attempt_passes"))
        final = matrix.get("latest_attempt_passed")
        if final is None and first == count and matrix.get("configurations") == count:
            final = count
        rows.append((url, first, final))

    runs = {}
    for url, first, final in rows:
        match = RUN.fullmatch(url or "")
        if (match is None or type(first) is not int or type(final) is not int
                or not 0 <= first <= final <= count):
            raise ValueError(f"invalid or incomplete public install matrix for {url}")
        run = int(match[1])
        if run in runs:
            raise ValueError(f"duplicate public install matrix for {url}")
        runs[run] = (first, final)
    return count, sorted(runs.items())


def plot(count, runs, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ink, secondary, teal, amber = "#142b38", "#405967", "#087e78", "#bc7623"
    background, grid = "#f5f8f9", "#d7e1e5"
    figure, axis = plt.subplots(figsize=(10.4, 6.3), dpi=160)
    figure.patch.set_facecolor(background)
    figure.subplots_adjust(left=0.19, right=0.91, top=0.76, bottom=0.15)

    labels = [str(run) for run, _ in runs]
    first = [passed for _, (passed, _) in runs]
    final = [passed for _, (_, passed) in runs]
    recovered = [total - initial for initial, total in zip(first, final, strict=True)]
    axis.set_facecolor(background)
    axis.barh(labels, first, color=teal, height=0.56, label="First attempt", zorder=3)
    axis.barh(labels, recovered, left=first, color=amber, height=0.56, label="Recovered after retry", zorder=3)
    axis.invert_yaxis()
    axis.set_xlim(0, count + 1.4)
    axis.set_xticks(range(0, count + 1, 4))
    axis.set_xlabel("Configurations that installed and replayed the demo", color=secondary, labelpad=9)
    axis.tick_params(axis="x", length=0, colors=secondary)
    axis.tick_params(axis="y", length=0, colors=ink)
    axis.grid(axis="x", color=grid, zorder=0)
    for spine in axis.spines.values():
        spine.set_visible(False)
    for i, (initial, total) in enumerate(zip(first, final, strict=True)):
        axis.text(total + 0.25, i, f"{initial}/{count}", va="center", color=ink, fontsize=9, weight="bold")
    axis.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=2, frameon=False, labelcolor=ink)
    figure.text(0.05, 0.93, "Alpha 8 public install reliability", color=ink, size=21, weight="bold")
    figure.text(0.05, 0.88, f"{len(runs)} retained GitHub Actions runs · {count} configurations per run · same pinned wheel",
                color=secondary, size=11)
    figure.text(0.05, 0.055, "Rows show workflow run IDs. Labels show first-attempt passes. Automated measurements.",
                color=secondary, size=9)
    figure.savefig(output, facecolor=background, metadata={"Title": "Alpha 8 public install reliability"})


def configuration_table(directory, runs):
    record = json.loads((directory / f"{VERSION}-install-reliability-summary.json").read_bytes())
    counts = Counter()
    expected = dict(runs)
    for row in record["runs"]:
        match = RUN.fullmatch(row["run"])
        run = int(match[1]) if match is not None else None
        first, final = row["first_attempt_passed"], row["latest_attempt_passed"]
        failures = row["failed_first_attempts"]
        size = len(RUNNERS) * len(PYTHONS)
        if (expected.pop(run, None) != (first, final) or row["configurations"] != size
                or len(failures) != size - first):
            raise ValueError(f"invalid failure counts for {row['run']}")
        configurations = {(entry["runner"], entry["python"]) for entry in failures}
        if len(configurations) != len(failures) or any(
            runner not in RUNNERS or python not in PYTHONS for runner, python in configurations
        ):
            raise ValueError(f"invalid failed configurations for {row['run']}")
        counts.update(configurations)
    if expected:
        raise ValueError("the configuration evidence omits a retained matrix")

    labels = {"ubuntu-24.04": "Linux x86-64", "ubuntu-24.04-arm": "Linux ARM64",
              "macos-15": "macOS ARM64", "macos-15-intel": "macOS Intel"}
    rows = [f"| Runner | {' | '.join(PYTHONS)} | Total |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for runner in RUNNERS:
        failures = [counts[runner, python] for python in PYTHONS]
        cells = " | ".join(map(str, failures))
        rows.append(f"| {labels[runner]} | {cells} | {sum(failures)} |")
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--out", type=Path)
    output.add_argument("--configuration-table", action="store_true", help="print the first-attempt failure counts")
    args = parser.parse_args()
    try:
        count, runs = matrices(args.evidence_dir)
        if args.configuration_table:
            print(configuration_table(args.evidence_dir, runs))
            return
        plot(count, runs, args.out)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(f"{len(runs)} matrices: {sum(first for _, (first, _) in runs)}/{len(runs) * count} first attempts; "
          f"{sum(final for _, (_, final) in runs)}/{len(runs) * count} after retries")


if __name__ == "__main__":
    main()
