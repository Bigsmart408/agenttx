# Lancet paper

The manuscript is synchronized with the standalone OSDI-2027 paper repository:
https://github.com/Bigsmart408/OSDI-2027

Build from the project root:

```bash
make -C paper
```

The Makefile uses `latexmk`/`pdflatex` or `tectonic` and builds three PDFs:

- `main.pdf`: complete reading copy, including references and the appendix.
- `submission.pdf`: submission manuscript with references, without the appendix.
- `supplementary.pdf`: correctness proof and filesystem operation cases.

After every manuscript edit, run the default `make` target to update all three
PDFs and synchronize them with the paper repository. Keep the submission body
within 12 pages and check that all three files have resolved references.
The submission and supplementary entry points reuse `main.tex` and the same
section files, so edits do not require maintaining duplicate manuscript text.
`main.tex` contains the shared formatting, title, and chapter inputs.
Edit the abstract and chapters in `sections/`: `abstract.tex`, `introduction.tex`,
`background.tex`, `motivation.tex`, `design.tex`, `evaluation.tex`,
`discussion.tex`, `related-work.tex`, and `conclusion.tex`.

The bibliography is `references.bib`. Local table and figure inputs are in
`tables/`, `img/`, and `figures/design-workflow/`. Editable design diagrams and
their generators are in `figures/design-workflow/`.

Figure PDFs embed their fonts. Regenerating statistical and design figures
requires Times New Roman fonts under `~/.local/share/fonts/TimesNewRoman/`.
