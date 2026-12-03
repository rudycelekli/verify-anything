"""Plot offline install and demo replay timings from retained evidence."""

import argparse
import json
from pathlib import Path
from statistics import median


def plot(evidence, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator

    ink, secondary, teal, amber = "#142b38", "#405967", "#087e78", "#a56316"
    background, grid = "#f5f8f9", "#d7e1e5"
    figure, axis = plt.subplots(figsize=(9.5, 4.5), dpi=160)
    figure.patch.set_facecolor(background)
    figure.subplots_adjust(left=0.23, right=0.94, top=0.73, bottom=0.19)
    axis.set_facecolor(background)
    axis.set_axisbelow(True)
    axis.grid(axis="x", color=grid)
    axis.xaxis.set_major_locator(MaxNLocator(6))
    automatic = evidence.get("automatic_demo", False)
    metric = "elapsed_ms" if automatic else "first_replay_ms"
    axis.set_xlabel("Seconds through all three replays" if automatic else "Seconds to accepted replay",
                    color=secondary, labelpad=8)
    axis.tick_params(length=0, colors=secondary)
    for spine in axis.spines.values():
        spine.set_visible(False)

    labels = []
    longest = 0
    reports = evidence["runner_results"]
    for runner, host in (("ubuntu-24.04", "Linux x86-64"), ("macos-15", "macOS ARM64")):
        trials = reports[runner]["report"]["trials"]
        for installer, color in (("pip", amber), ("uv", teal)):
            times = [row["results"][installer][metric] / 1000 for row in trials]
            y = len(labels)
            labels.append(f"{host}  ·  {installer}")
            jitter = [y + (index - (len(times) - 1) / 2) * 0.048 for index in range(len(times))]
            axis.scatter(times, jitter, color=color, alpha=0.45, s=31, linewidths=0)
            middle = median(times)
            axis.vlines(middle, y - 0.30, y + 0.30, color=color, linewidth=2.4)
            axis.annotate(f"{middle:.2f} s", (middle, y - 0.32), color=color, fontweight="bold",
                          fontsize=9, ha="center", va="bottom")
            longest = max(longest, max(times))

    axis.set_yticks(range(len(labels)), labels)
    axis.set(xlim=(0, longest * 1.13), ylim=(len(labels) - 0.52, -0.66))
    title = "Offline setup to verified demo replay"
    figure.text(0.04, 0.90, title, color=ink, size=20, weight="bold")
    alpha = evidence.get("version", "0.1.0a8").rsplit("a", 1)[1]
    figure.text(0.04, 0.82, f"Same staged alpha {alpha} wheel on both GitHub runners",
                color=secondary, size=11)
    figure.text(0.04, 0.05, "Dots show individual runs. Lines mark the median.",
                color=secondary, size=9)
    figure.savefig(output, facecolor=background, metadata={"Title": title})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    plot(json.loads(args.evidence.read_bytes()), args.out)


if __name__ == "__main__":
    main()
