#!/usr/bin/env python3
"""Run the 160-call dependency sweep with file input for causal recovery."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

from experiments.scripts import run_current_file_microbench as file_worker
from experiments.scripts import run_rq1_strategy_only_20261110 as scheduler
from experiments.scripts.bench_external_recovery_artifacts import motivation_400_cases


ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT.parent / "agenttx-experiment-data/results/dependency160-runtime-20261202-r1"
SCRIPT = "experiments/scripts/run_dependency_160_hybrid.py"
POLICIES = ("causal", "turn_checkpoint", "temporal_checkpoint",
            "whole_branch_abort", "root_only")
scheduler.SCRIPT = SCRIPT


def prepare(args) -> None:
    cohort = args.cohort.resolve()
    source = ROOT.parent / "agenttx-executions" / cohort.name / "project"
    if cohort.exists() or source.exists():
        raise FileExistsError(cohort)
    prior = json.loads((REFERENCE / "registration.json").read_text())
    cohort.mkdir(parents=True, mode=0o700)
    shutil.copytree(prior["frozen_source"], source)
    shutil.copy2(ROOT / SCRIPT, source / SCRIPT)
    files = [dict(path=str(p.relative_to(source)), sha256=scheduler.digest(p))
             for p in sorted(source.rglob("*")) if p.is_file() and not p.is_symlink()]
    scheduler.save(cohort / "source-manifest.json", dict(files=files))
    cases = [c for c in motivation_400_cases() if c.suite_slice == "mb4_dependency"]
    assert len(cases) == 210 and all(len(c.plan.steps) == 160 for c in cases)

    def cell(case, policy: str, repeat: int, phase: str) -> dict:
        plan = case.plan
        return dict(key=f"{plan.trace_id}/{policy}/repeat-{repeat:02d}",
                    trace_id=plan.trace_id, manifest_hash=plan.manifest_hash,
                    family=case.suite_slice, operation_count=len(plan.steps),
                    policy=policy, repeat=repeat, harness="scripted",
                    phase=phase, state="pending")

    gates = [cases[i] for i in (0, 105, 209)]
    stages = dict(
        runtime_gate=[cell(c, p, 0, "runtime_gate") for c in gates for p in POLICIES],
        main=[cell(c, p, repeat, "main") for repeat in range(3)
              for c in cases for p in POLICIES],
    )
    registration = dict(
        protocol="agenttx.dependency160-file-report/v1",
        registered_at=scheduler.now(), cohort=str(cohort), frozen_source=str(source),
        source_sha256=hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        image_id=prior["image_id"], python=prior["python"],
        python_mounts=prior["python_mounts"], uid=os.getuid(), gid=os.getgid(),
        policies=list(POLICIES), repeats=3, manifest_count=210,
        expected_cells=len(stages["main"]), workers=args.workers,
        runtime_gate_cells=len(stages["runtime_gate"]), cell_timeout_s=1800,
        model=None, model_calls=0, api_requests=0, network_mode="none",
        execution_kind="fixed-trajectory-runtime-only",
        causal_input="reported file path", control_input="faulty step",
    )
    scheduler.save(cohort / "registration.json", registration)
    scheduler.save(cohort / "cells.json", stages)
    (cohort / "logs").mkdir()
    (cohort / "events.jsonl").touch()
    print(json.dumps(dict(cohort=str(cohort), main_cells=len(stages["main"]),
                          gates=len(stages["runtime_gate"]), model_calls=0)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "run"):
        p = sub.add_parser(action)
        p.add_argument("--cohort", required=True, type=Path)
        p.add_argument("--workers", type=int, default=8)
    p = sub.add_parser("worker")
    p.add_argument("--trace-id", required=True)
    p.add_argument("--policy", required=True, choices=POLICIES)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--result-uid", required=True, type=int)
    p.add_argument("--result-gid", required=True, type=int)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args)
    elif args.action == "run":
        scheduler.run(args)
    elif args.policy == "causal":
        return file_worker.worker(args)
    else:
        return scheduler.worker(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
