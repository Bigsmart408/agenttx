LATEXMK ?= latexmk
TECTONIC ?= tectonic

.PHONY: all clean

PDFS := main.pdf submission.pdf supplementary.pdf
SOURCES := $(wildcard *.tex) references.bib usenix-2020-09.sty $(wildcard sections/*.tex) $(wildcard appendices/*.tex) $(wildcard tables/*.tex) $(wildcard img/*.pdf) $(wildcard img/*.png) $(wildcard figures/design-workflow/*.pdf)

all: $(PDFS)

$(PDFS): %.pdf: %.tex $(SOURCES)
	@if command -v "$(LATEXMK)" >/dev/null 2>&1; then \
		"$(LATEXMK)" -pdf -interaction=nonstopmode -halt-on-error "$<"; \
	elif command -v "$(TECTONIC)" >/dev/null 2>&1; then \
		"$(TECTONIC)" "$<"; \
	else \
		echo "error: install latexmk/pdflatex or tectonic before building" >&2; \
		exit 127; \
	fi

clean:
	@if command -v "$(LATEXMK)" >/dev/null 2>&1; then \
		"$(LATEXMK)" -C main.tex submission.tex supplementary.tex; \
	else \
		for name in main submission supplementary; do \
			rm -f "$$name.pdf" "$$name.aux" "$$name.bbl" "$$name.blg" "$$name.fdb_latexmk" "$$name.fls" "$$name.log" "$$name.out" "$$name.toc"; \
		done; \
	fi
