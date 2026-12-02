#!/usr/bin/env python3
"""Combine unchanged runtime cases with the new 160-call dependency sweep."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from experiments.scripts.bench_external_recovery_artifacts import motivation_400_cases
from motivation import plot_rq1_fixed_trajectories as figure


ROOT = Path(__file__).resolve().parents[1]
COHORT = ROOT.parent / "agenttx-experiment-data/results/dependency160-runtime-20261202-r2"
FILE_COHORT = ROOT.parent / "agenttx-experiment-data/results/current-file-micro-20261118-r1"
AUDIT = ROOT / "review/rq1-dependency160-20261202"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cohort_rows(cohort: Path, families: set[str], expected: int) -> list[dict]:
    cells = [cell for cell in json.loads((cohort / "cells.json").read_text())["main"]
             if cell["family"] in families]
    cases = {c.plan.trace_id: c for c in motivation_400_cases()
             if c.suite_slice in families}
    assert len(cells) == expected
    rows = []
    for cell in cells:
        assert cell["state"] == "passed", cell
        path = Path(cell["result"])
        assert digest(path) == cell["result_sha256"]
        result = json.loads(path.read_text())
        case = cases[cell["trace_id"]]
        plan = case.plan
        assert cell["manifest_hash"] == result["manifest_hash"] == plan.manifest_hash
        assert result["policy_contract_passed"] and result["model_calls"] == 0
        affected = set(plan.oracle_closure)
        removed = set(result["rollback_ids"]) & set(range(len(plan.steps)))
        rows.append(dict(
            key=cell["key"], trace_id=plan.trace_id, family=case.suite_slice,
            repeat=cell["repeat"], policy=cell["policy"],
            operation_count=len(plan.steps), invalid_count=len(affected),
            valid_count=len(plan.steps)-len(affected),
            rollback_calls=len(removed),
            valid_discarded_calls=len(removed-affected),
            invalid_retained_calls=len(affected-removed),
            invalid_removal=len(removed & affected)/len(affected),
            valid_retention=1-len(removed-affected)/(len(plan.steps)-len(affected)),
            recovery_complete=result["recovery_safe"],
            fault_position=plan.requested_fault_position,
            dependency_value=plan.requested_dependency_value,
            actual_dependency_value=plan.actual_dependency_value,
            manifest_hash=plan.manifest_hash,
        ))
    assert len({(r["trace_id"], r["policy"], r["repeat"]) for r in rows}) == expected
    return rows


def main() -> None:
    progress = json.loads((COHORT / "progress.json").read_text())
    assert progress["phase"] == "finished" and progress["completed"] == 3150
    old_rows, _ = figure.load()
    figure.AUDIT = AUDIT
    rows = [r for r in old_rows
            if r["family"] != "mb4_dependency"
            and r["policy"] in figure.FIGURE_POLICIES
            and r["policy"] != "causal"]
    rows += cohort_rows(FILE_COHORT, {"mb2_task_length", "mb3_fault_position"}, 570)
    rows += cohort_rows(COHORT, {"mb4_dependency"}, 3150)
    assert len(rows) == 6000
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["policy"]].append(row)
    summary = dict(
        cohort=str(COHORT), cells_sha256=digest(COHORT / "cells.json"),
        source_datasets=[dict(path=str(figure.DATA / "runs.csv"), sha256=digest(figure.DATA / "runs.csv")),
                         dict(path=str(figure.SUPPLEMENT / "runs.csv"), sha256=digest(figure.SUPPLEMENT / "runs.csv")),
                         dict(path=str(FILE_COHORT / "cells.json"), sha256=digest(FILE_COHORT / "cells.json")),
                         dict(path=str(COHORT / "cells.json"), sha256=digest(COHORT / "cells.json"))],
        supplemental_cohorts=[str(figure.DATA), str(figure.SUPPLEMENT), str(FILE_COHORT)],
        policies={policy: dict(
            runs=len(group), cases=len({r["trace_id"] for r in group}),
            invalid_removal_mean_pct=100*np.mean([r["invalid_removal"] for r in group]),
            valid_retention_mean_pct=100*np.mean([r["valid_retention"] for r in group]),
            mean_valid_discarded_calls=np.mean([r["valid_discarded_calls"] for r in group]),
            mean_rollback_calls=np.mean([r["rollback_calls"] for r in group]),
        ) for policy, group in grouped.items()},
    )
    AUDIT.mkdir(parents=True, exist_ok=True)
    (AUDIT / "trajectory-coordinates.json").write_text(json.dumps({
        r["trace_id"]: dict(family=r["family"], manifest_hash=r["manifest_hash"],
                            operation_count=r["operation_count"],
                            fault_position=r["fault_position"],
                            dependency_value=r["dependency_value"],
                            actual_dependency_value=r["actual_dependency_value"])
        for r in rows
    }, indent=2) + "\n")
    (AUDIT / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n")
    figure.POLICIES = tuple(p for p in figure.FIGURE_POLICIES if p != "root_only")
    figure.plot(rows, summary)
    figure.write_table(summary)


if __name__ == "__main__":
    main()
