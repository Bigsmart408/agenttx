#!/usr/bin/env python3
"""Generate the 160-call dependency sweep used by the paper's call-count plots.

This analytical sweep records rollback sets and call counts. It does not
estimate tokens or execute model calls.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from experiments.motivation_strategies import MICROBENCHMARK_POLICIES
from experiments.workloads.intra_turn_recovery_dag import build_multi_turn_plan


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "experiments/results/motivation/microbenchmark_160_20261202"


def targets(plan, policy: str) -> set[int]:
    affected = set(plan.oracle_closure)
    if policy == "no_recovery":
        return set()
    if policy == "root_only":
        return set(plan.fault_roots)
    if policy == "turn_checkpoint_proxy":
        turns = {plan.steps[i].turn_index for i in affected}
        return {s.index for s in plan.steps if s.turn_index in turns}
    if policy == "temporal_step":
        return set(range(min(plan.fault_roots), len(plan.steps)))
    if policy == "whole_branch":
        return set(range(len(plan.steps)))
    if policy == "ideal_oracle":
        return affected
    raise ValueError(policy)


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for index in range(21):
        dependency = index / 20
        for seed in range(10):
            plan = build_multi_turn_plan(
                10, 16, fault_position=0.25, dependency_value=dependency,
                shape="layered", interleaving="alternating", seed=seed,
            )
            affected = set(plan.oracle_closure)
            valid = set(plan.valid_ids)
            for policy in MICROBENCHMARK_POLICIES:
                removed = targets(plan, policy)
                rows.append(dict(
                    phase="m1", trace_id=plan.trace_id,
                    manifest_hash=plan.manifest_hash, policy=policy,
                    turn_count=10, turn_width=16, loop_width=160,
                    requested_dependency_value=dependency,
                    actual_dependency_value=plan.actual_dependency_value,
                    closure_size=len(affected), valid_size=len(valid),
                    rollback_set=json.dumps(sorted(removed)),
                    useful_steps_wasted=len(removed & valid),
                    valid_retention=1 - len(removed & valid) / len(valid),
                    invalid_removal=len(removed & affected) / len(affected),
                ))
    assert len(rows) == 1260
    path = OUTPUT / "motivation_recovery_raw.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (OUTPUT / "config.json").write_text(json.dumps(dict(
        schema="agenttx.motivation.microbenchmark/multiturn-v3",
        measurement="analytical call counts; no token weights",
        phase="m1", turn_counts=[10], turn_widths=[16],
        fault_positions=[0.25], dependency_values=[i / 20 for i in range(21)],
        repeats=10, policies=list(MICROBENCHMARK_POLICIES),
        planned_m1_traces=210,
    ), indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
