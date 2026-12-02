"""Render the paired N=1024 throughput comparisons in the project README."""
import json
from pathlib import Path
from statistics import median

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


RESULTS = Path(__file__).resolve().parents[1] / "results"
CASES = [
    ("1gpu-baseline", "1 GPU baseline", "#737b85"),
    ("1gpu-proposed", "1 GPU proposed", "#16818b"),
    ("2gpu-proposed", "2 GPUs proposed", "#ca7237"),
]


def main():
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.6), sharey=True)
    for ax, (platform, title) in zip(axes, [("y46", "RTX 4090"), ("nano5", "Nano 5 H100")]):
        sessions = [RESULTS / "baseline-20261129" / platform,
                    RESULTS / "paired-20261201" / platform / "n1024"]
        for group, folder in enumerate(sessions):
            blocks = json.loads((folder / "blocks.json").read_text())
            for i, (case, label, color) in enumerate(CASES):
                values = [block["runs"][case]["epochs_per_second"] for block in blocks]
                x = group + (i - 1) * 0.265
                mid = median(values)
                ax.bar(x, mid, width=0.245, color=color, label=label if group == 0 else None)
                offsets = [(j - (len(values) - 1) / 2) * 0.018 for j in range(len(values))]
                ax.scatter([x + dx for dx in offsets], values, s=8, color="#222222", zorder=3)
                ax.text(x, max(values) + 0.45, f"{mid:.2f}", ha="center", fontsize=9)
        ax.set_title(title, fontweight="bold")
        ax.set_xticks([0, 1], ["Nov 29 · tuned\n8 → 24 provers", "Dec 1 · fixed\n4 → 4 provers"])
        ax.grid(axis="y", alpha=0.2)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("Verified epochs per second")
    axes[0].set_ylim(0, 23)
    fig.suptitle("Pipeline throughput at 1,024 accounts per epoch", fontweight="bold")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.92), ncol=3, frameon=False)
    fig.subplots_adjust(left=0.09, right=0.985, bottom=0.16, top=0.76, wspace=0.12)
    fig.savefig(RESULTS / "paired-20261201" / "n1024-throughput.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
