# Section 5.5 figure versions

- `fs-only/`: original filesystem-only figures and measurements, with DeltaBox immediately before LANCET.
- `full-runtime/`: comparison preview containing **both Lancet (FS-only) and Lancet (full)** in each cluster, immediately after DeltaBox. Existing filesystem-only measurements are unchanged.

Each directory contains the two figure PDFs/PNGs, `fig12-13.json`, and an editable `figures.ipynb`. Open the notebook from its directory and run its two code cells to render the plots. The current manuscript still references the original FS-only PDFs in `img/`.

## Full-runtime measurement scope

LANCET includes filesystem operations, command tracing, dependency graph updates, agent context recording, and journal persistence. No LLM calls or rollback are run. Workflow time includes initialization, command execution, checkpoint pauses, commit and cleanup.

Figure 13(a) uses **command + following checkpoint write I/O**, 1362.96 KiB/edit on Ext4 and 75.26 KiB/edit on XFS. Figure 13(b) uses **synced complete-command latency**, 37.932 / 40.721 ms; following checkpoint time is not part of that latency metric.

Figure 14 LANCET storage and memory values are **absolute retained-session totals**. Memory uses cgroup `memory.current`; storage counts physical allocation including workspace, file versions, traces, journal and index. The other systems retain filesystem-only checkpoint-induced resource increments. These bars have different measurement scopes and must not support direct claims about overall comparative overhead.

The full-runtime benchmark also uses the production `AgentTX` / `LayerStore` checkpoint path, whereas the FS-only benchmark called `SnapshotSession` directly. Differences are not a graph/journal-only ablation.

Source: `review/rq5-total-runtime-20261205/summary.json`, optimized commit `4932f106113c59126227cc7d8ad8c3cc7ccf2d32` in the code repository. Timing uses 20 repetitions; resource totals use 10 checkpoint-enabled sessions.
