#!/usr/bin/env python3
"""Restyle the published component-ablation values using the paper chart style."""
from __future__ import annotations

import json
import re
from pathlib import Path
import shutil
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from motivation.plot_motivation_four import CM, configure_style, compact_top_legend
from motivation.plot_rq5_storage import RQ5_PALETTE

OUTPUT = ROOT / "paper/figures/recovery-ablation"
# Use the same grayscale controls and red highlight as Figure 12.
BAR_STYLES = {
    "context_only": dict(facecolor=RQ5_PALETTE["gray"], edgecolor="#151515", hatch=""),
    "filesystem_only": dict(facecolor=RQ5_PALETTE["black"], edgecolor="#f0f0f0", hatch="//"),
    "synchronized": dict(facecolor=RQ5_PALETTE["lancet"], edgecolor="#151515", hatch=""),
}
CONTROLS = ("context_only", "filesystem_only")
LABELS = ("SWE /\nSWE-agent", "SWE /\nCodex", "TB /\nSWE-agent", "TB /\nCodex")
CENTERS = (2.7, 1.9, 1.0, .2)


def plot(data):
    configure_style()
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Nimbus Roman", "Times New Roman", "Times"],
        "axes.grid": False,
        "axes.linewidth": 0.9,
        "legend.frameon": False,
        "legend.edgecolor": ".55",
        "legend.framealpha": 1.,
        "legend.fancybox": False,
        "hatch.linewidth": 0.75,
    })
    fig, axes = plt.subplots(1, 3, figsize=(8.5*CM, 4.6*CM), dpi=300,
                             gridspec_kw={"width_ratios": [1.05, 1.2, 1.2]})
    for ax in axes:
        ax.set_ylim(-.2, 3.1)
        ax.set_axisbelow(True)
        ax.axhline(1.45, color=".62", linestyle=(0, (2, 2)), linewidth=0.6)
        ax.tick_params(direction="in", top=True, right=True,
                       labelsize=5.8, length=2, pad=2)
        ax.tick_params(axis="y", length=0)
        ax.set_yticks(CENTERS)
    axes[0].set_yticklabels(LABELS, fontsize=6)
    for ax in axes[1:]:
        ax.set_yticklabels([])
    ax = axes[0]
    for group, center in zip(data["cohorts"], CENTERS):
        for variant, offset in (("context_only", .22), ("filesystem_only", 0),
                                ("synchronized", -.22)):
            y = center + offset
            value = group["success_pct"][variant]
            ax.barh(y, value, height=.21, linewidth=0.825,
                    **BAR_STYLES[variant], zorder=3)
            ax.text(value+3, y, f"{value:.1f}", ha="left", va="center", fontsize=5.7)
    ax.set_xlim(0, 127)
    ax.set_xticks([0, 50, 100])
    ax.set_xlabel("Success (%)\n(a) Success rate", fontsize=6.5, labelpad=5)

    for ax, field, axis_label in zip(axes[1:], ("latency_pct", "tokens_pct"),
                                    ("Time saved (%)\n(b) Latency",
                                     "Tokens saved (%)\n(c) Token use")):
        ax.axvline(0, color=".31", linewidth=0.825, zorder=1)
        for group, center in zip(data["cohorts"], CENTERS):
            for variant, offset in zip(CONTROLS, (.18, -.18)):
                y = center + offset
                value = group["comparisons"][variant][field]
                control = "vs. Ctx" if variant == "context_only" else "vs. FS"
                ax.text(-67, y, control, ha="left", va="center", fontsize=5.5)
                if value is None:
                    ax.text(4, y, "N/A", ha="left", va="center", fontsize=5.7, color=".4")
                    continue
                saved = 100 - value
                ax.barh(y, saved, height=.30, linewidth=0.825,
                        **BAR_STYLES[variant], zorder=3)
                ax.text(max(saved, 0)+4, y, f"{saved:.1f}",
                        ha="left", va="center", fontsize=5.7)
        ax.set_xlim(-70, 110)
        ax.set_xticks([0, 50, 100])
        ax.set_xlabel(axis_label, fontsize=6.5, labelpad=5)
    handles = [Patch(**BAR_STYLES["context_only"], linewidth=0.825,
                     label="Context only (Ctx)"),
               Patch(**BAR_STYLES["filesystem_only"], linewidth=0.825,
                     label="FS only"),
               Patch(**BAR_STYLES["synchronized"], linewidth=0.825,
                     label="Synchronized")]
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(.51, .97),
               ncol=3, fontsize=6, handlelength=1.05, handletextpad=.35,
               columnspacing=.65, borderpad=.3)
    fig.subplots_adjust(left=.175, right=.995, top=.86, bottom=.20, wspace=.18)
    compact_top_legend(fig)
    return fig


def load_data():
    data = json.loads((OUTPUT / "figure-data.json").read_text())
    # Keep synchronized success counts aligned with the main evaluation.
    # Cost comparisons retain matched runs from their component experiments.
    sources = data["success_sources"]
    outcomes = json.loads((ROOT / sources["synchronized"]).read_text())
    table = (ROOT / sources["synchronized_table"]).read_text()
    table_row = next(line for line in table.splitlines() if line.startswith(r"\system &"))
    table_counts = [int(value) for value in re.findall(r"\d+", table_row)]
    for group, table_count in zip(data["cohorts"], table_counts, strict=True):
        result = outcomes["cohorts"][group["cohort"]]["causal"]
        assert result["official_success"] == result["full_contract_success"] == table_count
        group["success_counts"]["synchronized"] = table_count
        group["total_tasks"] = result["planned"]
        group["success_pct"] = {
            variant: 100 * count / group["total_tasks"]
            for variant, count in group["success_counts"].items()
        }
        for control, comparison in group["comparisons"].items():
            if not comparison["pairs"]:
                continue
            totals = comparison["totals"]
            comparison["tokens_pct"] = 100 * totals["agenttx"]["tokens"] / totals[control]["tokens"]
            comparison["latency_pct"] = 100 * totals["agenttx"]["duration_s"] / totals[control]["duration_s"]
    return data


def main():
    data = load_data()
    (OUTPUT / "figure-data.json").write_text(json.dumps(data, indent=2)+"\n")
    fig = plot(data)
    for suffix in ("pdf", "png"):
        path = OUTPUT / f"recovery-ablation.{suffix}"
        fig.savefig(path, dpi=300, bbox_inches="tight", pad_inches=.025)
        shutil.copyfile(path, ROOT / "paper/img" / f"FIG-Recovery-Ablation.{suffix}")
    plt.close(fig)
    print("Generated Figure 11 with the shared paper font and palette.")


if __name__ == "__main__":
    main()
