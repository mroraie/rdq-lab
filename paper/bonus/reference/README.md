# RDQ paper reference data

`paper.csv` is a long-format extraction of the quantitative results in:

Abdulazaz Albalawi, *An Efficient Receiver-Driven Automatic Repeat Request (RDQ) for
Transport Protocols on the Internet*, Electronics 15(4), 802 (2026),
<https://doi.org/10.3390/electronics15040802>.

Files:

- `paper.csv` — 246 data rows (header excluded), 11 columns.
- `build_paper_csv.py` — reproducible extractor for the printed tables and the PDF
  vector plots. It requires PyMuPDF; see below.
- `METHODS.md` — definitions, joint calibration/digitization method, rounding,
  ambiguities, and limitations.

## Quick facts

- Sections covered: 6.2, 6.3, 6.4, 6.5.
- Printed tables covered: Table 2 (p. 15), Table 3 (p. 17), Table 4 (p. 18),
  Table 6 (p. 21).
- Vector figures covered: Figure 8 (p. 18), Figure 9 (p. 19), Figure 10 (p. 20),
  Figure 11 (p. 20).
- `sd` is populated only for Table 3/Table 4 (`mean ± SD` columns) and for
  digitized points whose figure has a drawn error bar (half the drawn span,
  treated as an approximate SD). Blank means not reported / not resolvable.
- No repository files outside `rdq-lab/paper/bonus/reference/` were changed.

## Regenerating

PyMuPDF is the only non-standard dependency.

```bash
python3 -m pip install --quiet pymupdf
python3 rdq-lab/paper/bonus/reference/build_paper_csv.py
```

The script reads the source PDF at `../../Albalawi_2026_RDQ_receiver_driven_ARQ.pdf`
relative to this directory and rewrites `paper.csv`.
