"""Render the public benchmark figure from pinned evidence with Matplotlib."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-evidence", type=Path, required=True)
    parser.add_argument("--release-evidence", type=Path, required=True)
    parser.add_argument("--gate-evidence", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    candidate = json.loads(args.batch_evidence.read_bytes())
    release = json.loads(args.release_evidence.read_bytes())
    batch = candidate["synthetic_batch_comparison"]
    comparable = batch["runs_compared"]
    transitions = batch["transitions"]
    trace = release["pip_response_trace"]
    panel = [transitions["ACCEPTED"]["REJECTED"], transitions["REJECTED"]["ACCEPTED"],
             transitions["REJECTED"]["REJECTED"], batch["runs_unavailable"]]
    if sum(panel) != batch["runs_requested"] or sum(panel[:3]) != comparable:
        parser.error("the chart expects the recorded three-transition CSV benchmark")

    ink, secondary, teal, coral, slate = "#142b38", "#405967", "#087e78", "#b44b3b", "#6e8390"
    background, grid = "#f5f8f9", "#d7e1e5"
    gate = json.loads(args.gate_evidence.read_bytes()) if args.gate_evidence else None
    figure = plt.figure(figsize=(11.3, 7.0 if gate else 4.4), dpi=165)
    figure.patch.set_facecolor(background)
    grid_spec = figure.add_gridspec(2 if gate else 1, 2, width_ratios=[1.3, 1], left=0.25, right=0.96,
                                  top=0.74 if gate else 0.68, bottom=0.17 if gate else 0.25,
                                  wspace=0.78, hspace=1.05)
    left, right = figure.add_subplot(grid_spec[0, 0]), figure.add_subplot(grid_spec[0, 1])
    figure.text(0.047, 0.94, "Verify Anything", fontsize=23, color=ink, weight="bold", va="top")
    figure.text(0.048, 0.85 if gate else 0.84, "Preview rule changes on saved outcomes. Install a verified release.",
                fontsize=11, color=secondary)

    def bars(axis, labels, values, colors, maximum, title, unit, display, *, ticks=None):
        axis.set_facecolor(background)
        axis.set_title(title, loc="left", fontsize=12, weight="bold", color=ink, pad=16)
        axis.barh(labels, values, color=colors, height=0.48, zorder=3)
        axis.invert_yaxis()
        axis.set_xlim(0, maximum)
        if ticks is not None:
            axis.set_xticks(ticks)
        axis.set_xlabel(unit, color=secondary, labelpad=8, fontsize=9)
        axis.tick_params(axis="x", length=0, colors=secondary, labelsize=9)
        axis.tick_params(axis="y", length=0, colors=ink, labelsize=10)
        axis.grid(axis="x", color=grid, zorder=0)
        for spine in axis.spines.values():
            spine.set_visible(False)
        for index, (value, label) in enumerate(zip(values, display)):
            axis.text(value + maximum * 0.025, index, label, va="center", color=ink, fontsize=10, weight="bold")

    bars(left, ["Accepted → Rejected", "Rejected → Accepted", "Stayed rejected", "Unavailable"], panel,
         [coral, teal, slate, slate], 13, "Contract comparison", "Synthetic CSV outcomes", [str(value) for value in panel])
    passed = [trace["first_attempt_passed"], trace["latest_attempt_passed"]]
    total = len(release["direct_public_install"]["configurations"])
    bars(right, ["First attempt", "After retry"], passed, [slate, teal], total * 1.24, "Public alpha 8 install",
         "Configurations passed", [f"{value} / {total}" for value in passed], ticks=range(0, total + 1, 4))
    gate_caption = ""
    if gate:
        axis = figure.add_subplot(grid_spec[1, :])
        axis.set_facecolor(background)
        axis.set_title("CI gate decisions", loc="left", fontsize=12, weight="bold", color=ink, pad=13)
        scenarios = gate["scenarios"]
        ordered = [scenarios[key] for key in ("unchanged", "missing_or_revoked", "changed_and_unavailable")]
        gate_caption = f"  ·  {sum(row['repeats'] for row in ordered)} gate runs across {len(ordered)} scenarios."
        labels = [f"{row['status'].title()} · exit {row['exit']}" for row in ordered]
        starts = [0] * len(ordered)
        columns = [
            ("Unchanged", [row["compared"] - row["changed"] for row in ordered], teal),
            ("Changed", [row["changed"] for row in ordered], coral),
            ("Unavailable", [row["unavailable"] for row in ordered], slate),
        ]
        for label, values, color in columns:
            axis.barh(labels, values, left=starts, height=0.56, color=color, label=label)
            for index, (start, value) in enumerate(zip(starts, values)):
                if value:
                    axis.text(start + value / 2, index, str(value), color="white", weight="bold",
                              ha="center", va="center", fontsize=9)
            starts = [start + value for start, value in zip(starts, values)]
        axis.invert_yaxis()
        axis.set_xlim(0, max(starts))
        axis.set_xticks([])
        axis.tick_params(axis="y", length=0, colors=ink, labelsize=10)
        for spine in axis.spines.values():
            spine.set_visible(False)
        axis.legend(ncol=3, loc="upper left", bbox_to_anchor=(0, -0.06), frameon=False,
                    borderaxespad=0, fontsize=9, labelcolor=secondary)
    figure.text(0.048, 0.075, f"Batch CLI median {batch['median_cli_ms']:.0f} ms over {batch['trials']} local runs."
                + gate_caption + "  ·  Automated results.", fontsize=9, color=secondary)
    figure.savefig(args.out, facecolor=background, metadata={"Title": "Verify Anything benchmark results"})


if __name__ == "__main__":
    main()
