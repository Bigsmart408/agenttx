# Manuscript figure sources

The editable slides in [pptx/](pptx/) are named by figure number. The sections in
[paper-figures.ipynb](paper-figures.ipynb) use the plotting routines from the code
repository and the measurements in [data/](data/).

| Figure | Subject | Source |
| --- | --- | --- |
| 1 | Rollback granularity | PowerPoint |
| 2 | File dependencies and interleaving | Notebook |
| 3 | Independent work discarded and rollback set size | Notebook |
| 4 | Dependency closure | PowerPoint |
| 5 | State selector | PowerPoint |
| 6 | Rollback workflow | PowerPoint |
| 7 | Lancet overview | PowerPoint |
| 8 | Rollback on fixed trajectories | Notebook |
| 9 | Token consumption and workflow time | Notebook |
| 10 | Workflow time by stage | Notebook |
| 12 | State tracer memory | Notebook |
| 13 | Partial file updates | Notebook |
| 14 | Checkpoint and storage costs | Notebook |

Open the notebook in a Python 3 Jupyter kernel with Matplotlib, NumPy and
fontTools installed. Run the setup cell followed by the desired figure section,
or use **Run All**. Figures 13 and 14 share one section. The notebook writes
PDFs under `rendered/` using the manuscript filenames. The manuscript uses
Times New Roman. On systems without that font, the notebook uses DejaVu Serif.
