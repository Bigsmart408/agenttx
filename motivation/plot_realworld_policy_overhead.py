#!/usr/bin/env python3
"""Plot recorded recovery costs relative to an assumed ideal."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from experiments.scripts.analyze_selected_effects_paper import BASELINE, COHORT, swe_contract
from motivation.paper_labels import WORK_LABELS
from motivation.plot_motivation_four import CM, COLUMN_WIDTH_CM, STYLES, configure_style
from scripts.maintenance.watch_rq2_comparisons import history_summary, project

TURN = ROOT / "review/rq2-turn-checkpoint-final-20261114/attempt-accounting.json"
CONTROLS = ("turn_checkpoint", "temporal_checkpoint", "whole_branch_abort", "root_only")
POLICIES = ("ideal_oracle", "causal", *CONTROLS)
ASSUMED_IDEAL_FACTOR = 0.90
PLOT_POLICIES = ("assumed_ideal", *CONTROLS)
STEM = "FIG-Motivation-Realworld-Overhead"


def read(path, expected_hash=None):
    contents = Path(path).read_bytes()
    if expected_hash is not None and hashlib.sha256(contents).hexdigest() != expected_hash:
        raise ValueError(f"Source hash mismatch for {path}")
    return json.loads(contents)


def recorded_costs():
    baseline = read(BASELINE, read(BASELINE.with_name("baseline-manifest.json"))["sha256"])
    methods = {policy: {} for policy in POLICIES}
    for row in baseline["cells"].values():
        if (row["benchmark"], row["harness"]) != ("swe", "sweagent"):
            continue
        if row["policy"] in methods and row["state"] == "completed" and row["success"] and row["complete_history"]:
            methods[row["policy"]][row["task"]] = row

    turns = defaultdict(list)
    for row in read(TURN):
        if (row["benchmark"], row["harness"]) == ("swe", "sweagent"):
            turns[row["task"]].append(row)
    for task, attempts in turns.items():
        row = history_summary(sorted(attempts, key=lambda attempt: attempt["attempt_number"]))
        if row["state"] == "completed" and row["success"] and row["complete_history"]:
            methods["turn_checkpoint"][task] = row

    for cell in read(COHORT / "cells.json"):
        if (cell["benchmark"], cell["harness"], cell["state"]) != ("swe", "sweagent", "completed"):
            continue
        attempts = []
        for attempt in cell["attempts"]:
            raw = read(attempt["result_path"], attempt["result_sha256"])
            state = "infrastructure_error" if attempt.get("infrastructure_issue") else "completed"
            attempts.append(project(raw, Path(attempt["result_path"]), "swe", "sweagent",
                                    state, attempt["result_sha256"]))
        row = history_summary(attempts)
        if raw.get("tests_ok") is True and row["complete_history"]:
            methods["root_only"][cell["task"]] = row

    common = sorted(set.intersection(*(set(rows) for rows in methods.values())))
    matched = []
    for task in common:
        rows = [methods[policy][task] for policy in POLICIES]
        reference = rows[0]
        if (all(not row["mixed_configuration"] for row in rows)
                and len({row["trial_seed"] for row in rows}) == 1
                and all(swe_contract(row["result_path"], task, read) ==
                        swe_contract(reference["result_path"], task, read) for row in rows[1:])):
            matched.append(task)
    if not matched:
        raise ValueError("No shared SWE-agent tasks under matched settings")

    costs = {
        policy: {
            "tokens_per_task": mean(rows[task]["cumulative_tokens"] for task in matched),
            "wall_seconds_per_task": mean(rows[task]["cumulative_duration_s"] for task in matched),
        }
        for policy, rows in methods.items()
    }
    return {
        "benchmark": "SWE-Bench Lite",
        "agent": "SWE-agent",
        "tasks": matched,
        "sources": [str(BASELINE), str(TURN.relative_to(ROOT)), str(COHORT / "cells.json")],
        "policies": costs,
        "assumed_ideal": {
            "lancet_cost_fraction": ASSUMED_IDEAL_FACTOR,
            **{metric: ASSUMED_IDEAL_FACTOR * cost for metric, cost in costs["causal"].items()},
        },
    }


def plot(data):
    configure_style()
    panels = (
        ("tokens_per_task", "(a) Token use"),
        ("wall_seconds_per_task", "(b) Total time"),
    )
    ideal = data["assumed_ideal"]
    costs = dict(data["policies"], assumed_ideal=ideal)
    ratios = {
        metric: [costs[policy][metric] / ideal[metric] for policy in PLOT_POLICIES]
        for metric, _ in panels
    }
    colors = [STYLES["ideal_oracle"]["color"]]
    colors.extend(STYLES[policy]["color"] for policy in
                  ("turn_checkpoint_proxy", "temporal_step", "whole_branch", "root_only"))
    positions = list(range(len(PLOT_POLICIES)))
    fig, axes = plt.subplots(1, 2, figsize=(COLUMN_WIDTH_CM * CM, 3.6 * CM),
                             dpi=300, sharex=True, sharey=True)
    for ax, (metric, title) in zip(axes, panels):
        values = ratios[metric]
        bars = ax.barh(positions, values, height=0.30, color=colors, linewidth=0)
        labels = ["", *(f"{value:.2f}x" for value in values[1:])]
        ax.bar_label(bars, labels, padding=2, fontsize=7)
        ax.set_title(title, fontsize=8, pad=4)
        ax.axvline(1, color="#555555", linestyle=":", linewidth=0.65)
        ax.tick_params(axis="x", direction="out", length=2, labelsize=8, pad=2)
        ax.tick_params(axis="y", length=0, labelsize=8, pad=2)
    axes[0].set_yticks(positions, ["Ideal", *[WORK_LABELS[policy] for policy in CONTROLS]])
    axes[0].invert_yaxis()
    axes[0].set_xlim(0, 1.48 * max(max(values) for values in ratios.values()))
    axes[0].xaxis.set_major_locator(MaxNLocator(nbins=3, min_n_ticks=3))
    fig.supxlabel("Relative to Ideal", fontsize=8, y=0.06)
    fig.subplots_adjust(left=0.28, right=0.98, bottom=0.26, top=0.87, wspace=0.23)
    fig.savefig(ROOT / "paper/img" / f"{STEM}.pdf", bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


if __name__ == "__main__":
    result = recorded_costs()
    (ROOT / "paper/figures/motivation-overhead/figure-data.json").write_text(json.dumps(result, indent=2) + "\n")
    plot(result)
    print(f"Generated {STEM} for {len(result['tasks'])} shared tasks")
