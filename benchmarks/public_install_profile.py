"""Reproduce and chart the install phases in a pinned public release matrix."""

import argparse
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import re

from .onboarding import GitHubWheel, canonical, timing
from .public_install_latency import PHASES, _phases
from .public_install_summary import PYTHONS, RUNNERS, summarize


LABELS = ("Linux x86-64", "Linux ARM64", "macOS ARM64", "macOS Intel")
PHASE_LABELS = ("Create environment", "Download and install", "Demo and accepted replay", "Other measured time")


def build(attempts, evidence):
    evidence_bytes = evidence.read_bytes()
    release = json.loads(evidence_bytes)
    match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/releases/tag/(v[0-9]+\.[0-9]+\.[0-9]+a[0-9]+)",
                         release["release"])
    if match is None or match[2] != release["tag"]:
        raise ValueError("invalid public release identity")
    repository, tag = match.groups()
    version = tag[1:]
    identities = release["assets"]
    wheel = GitHubWheel(repository, version, identities[f"verify_anything-{version}-py3-none-any.whl"]["sha256"])
    source_sha = identities[f"verify_anything-{version}.tar.gz"]["sha256"]
    hosted = release["hosted_public_consumer"]
    summary = summarize(attempts, wheel, source_sha)
    digest = sha256(canonical(summary) + b"\n").hexdigest()
    if digest != hosted["summary_sha256"]:
        raise ValueError("public install summary SHA-256 differs from the release evidence")
    if (summary["first_attempt_passed"] != len(RUNNERS) * len(PYTHONS)
            or hosted["first_attempt_passed"] != summary["first_attempt_passed"]):
        raise ValueError("the profile requires a complete passing first-attempt matrix")

    samples = []
    for row in summary["configurations"]:
        runner, python = row["runner"], row["python_minor"]
        saved = row["attempt_history"][0]
        path = attempts / f"published-smoke-{runner}-{python}-attempt-1" / "install-replay.json"
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != saved["report_sha256"]:
            raise ValueError(f"raw report changed during analysis: {runner}, Python {python}")
        phases = _phases(json.loads(raw)["attempts"][0])
        total = phases["total"]
        phases["other"] = total - sum(phases[key] for key in PHASES)
        samples.append({"runner": runner, "python": row["python"], "python_minor": python,
                        "report_sha256": saved["report_sha256"], "time_ns": phases})

    return {
        "schema_version": 1, "tag": tag, "release": release["release"], "run": hosted["run"],
        "scope": "One automated direct-download attempt per runner and Python configuration through first accepted replay.",
        "wheel_sha256": wheel.digest, "source_sha256": source_sha,
        "release_evidence_sha256": sha256(evidence_bytes).hexdigest(), "summary_sha256": digest,
        "configurations": samples, "total_summary": timing([sample["time_ns"]["total"] for sample in samples]),
        "independent_onboarding_measured": False,
    }


def plot(profile, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    background, ink, muted = "#f5f8f9", "#152e3b", "#405967"
    palette = ("#2c5871", "#087b71", "#aa5427", "#b9c8cf")
    phases = (*PHASES, "other")
    max_time = max(sample["time_ns"]["total"] for sample in profile["configurations"]) / 1e9
    extent = ceil(max_time / 2) * 2
    figure, axes = plt.subplots(2, 2, sharex=True, figsize=(11.4, 6.6), dpi=160)
    figure.patch.set_facecolor(background)
    figure.subplots_adjust(left=0.09, right=0.95, top=0.74, bottom=0.17, hspace=0.56, wspace=0.23)
    for axis, runner, label in zip(axes.flat, RUNNERS, LABELS, strict=True):
        axis.set_facecolor(background)
        axis.set_title(label, loc="left", color=ink, fontsize=13, fontweight="bold", pad=8)
        data = [sample for sample in profile["configurations"] if sample["runner"] == runner]
        for row, sample in enumerate(data):
            left = 0
            for phase, color in zip(phases, palette, strict=True):
                value = sample["time_ns"][phase] / 1e9
                axis.barh(row, value, left=left, height=0.58, color=color, zorder=3)
                left += value
            axis.text(left + 0.16, row, f"{left:.2f} s", va="center", color=ink, fontsize=9)
        axis.set_yticks(range(len(data)), [sample["python_minor"] for sample in data])
        axis.invert_yaxis()
        axis.set_xlim(0, extent + 1)
        axis.set_xticks(range(0, extent + 1, 2))
        axis.tick_params(length=0, colors=muted)
        axis.grid(axis="x", color="#d9e2e7", zorder=0)
        for spine in axis.spines.values():
            spine.set_visible(False)

    alpha = profile["tag"].rsplit("a", 1)[1]
    count = len(profile["configurations"])
    run = profile["run"].rsplit("/", 1)[1]
    figure.text(0.055, 0.938, f"Alpha {alpha}  |  From public download to first replay", color=ink, size=23, weight="bold")
    figure.text(0.055, 0.883, f"{count} of {count} first attempts passed  ·  Python 3.11–3.14",
                color=muted, size=12)
    handles = [Patch(color=color, label=label) for color, label in zip(palette, PHASE_LABELS, strict=True)]
    figure.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.048, 0.856), ncol=4, frameon=False, labelcolor=ink)
    figure.text(0.5, 0.102, "Seconds from fresh setup to accepted replay", ha="center", color=muted, size=10)
    figure.text(0.055, 0.045, f"One automated sample per configuration  ·  GitHub Actions run {run}",
                color=muted, size=9)
    figure.savefig(output, facecolor=background, metadata={"Title": f"Alpha {alpha} public install to first replay"})
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("attempts-root", "evidence", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--chart", type=Path, help="render a PNG with matplotlib")
    args = parser.parse_args()
    try:
        if args.chart and args.chart.exists():
            raise ValueError("chart must use a new path")
        profile = build(args.attempts_root, args.evidence)
        with args.out.open("xb") as destination:
            destination.write((json.dumps(profile, sort_keys=True, indent=2) + "\n").encode())
        if args.chart:
            plot(profile, args.chart)
    except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
