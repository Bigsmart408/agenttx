# Recovery granularity

One six-call sequence across three turns, matching Figure 1. Purple dotted,
orange dashed, blue dash-dot, and slate long-dashed outlines show selected
effects, suffix checkpoints, turn checkpoint, and whole-branch withdrawal,
respectively. Checkpoint 1 precedes Call 3 at the start of Turn 2.
Checkpoint 2 precedes Call 4. The leaf branch starts before Call 1.

Regenerate the editable PowerPoint and PDF/SVG/PNG with:

```bash
/tmp/agenttx-paper-check-20261027/bin/python paper/figures/recovery-granularity/draw.py
```

The source reuses the Figure 1 drawing primitives, Times New Roman font,
red/green call boxes, and dependency arrow. PDF and PNG copies are under
`paper/img/`. `figure.tex` contains an optional single-column inclusion.
The previous four-panel version is backed up under
`review/recovery-granularity-simple-20261111/before/`.
