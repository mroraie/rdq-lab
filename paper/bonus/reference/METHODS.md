# Extraction methods, uncertainty, ambiguities, and unknowns

Source document: `../../Albalawi_2026_RDQ_receiver_driven_ARQ.pdf` (25 pages).
Page numbers below are the printed paper page numbers, not zero-based PDF indices.

## 1. CSV schema and controlled values

Columns, in order:

| column | meaning |
|---|---|
| `section` | Paper section: `6.2`, `6.3`, `6.4`, `6.5`. |
| `protocol` | `RDQ`, `SACK`, or `TCP`. Table 6 contains RDQ only. |
| `scenario` | `no-loss`, `data-loss`, `retransmission-loss`, `stream`, `file`, `none`, `mild`, `severe`. |
| `ber` | Bit error rate as a scientific-notation string (`1e-8` … `1e-3`); blank when not applicable. |
| `threshold` | Fast Retransmit threshold / `SNACK.OOO` level (`1`, `3`, `4`) for Section 6.5; blank otherwise. |
| `metric` | See metric list below. |
| `value` | Numeric point value. Blank never appears; unavailable points are omitted. |
| `sd` | Standard deviation as reported (Tables 3–4), or approximate SD from a drawn error bar (figures). Blank if not reported or not resolvable. |
| `source` | Exact table/figure and printed page, e.g. `Table 3 p.17`. |
| `quality` | `reported`, `reported_mean_sd`, `digitized_from_vector`, or `digitized_errorbar_as_sd`. |

Scenarios mean:

- Section 6.2: `no-loss` = baseline; `data-loss` = loss of the first segment in the
  first 4-segment window (Fast Retransmit scenario); `retransmission-loss` = loss
  of the retransmitted segment (RTO after lost RTX).
- Section 6.3: `stream` = continuous data transfer for 60 s over a 10 Mb/s,
  48 ms RTT path, window equal to BDP (~41 × 1500 B segments).
- Section 6.4: `file` = fixed 4000-segment × 1500 B (6,000,000 B) file on the same
  BDP path, with a 60 s simulation cap.
- Section 6.5: `none`, `mild`, `severe` reordering levels for the RDQ sensitivity
  analysis (no reorder, every 30 buffered segments, every 10 buffered segments).
  Thresholds: aggressive = 1, default = 3, conservative = 4.

Metrics:

- `recovery_ms` — recovery delay in ms (Table 2).
- `duplicate_bytes` — spurious retransmitted bytes (Tables 2, Figure 6 equivalent)
  or duplicate bytes received (Figure 11). Units are bytes.
- `efficiency_pct` — efficiency in percent (Tables 2, 4).
- `elapsed_s` — completion time / total download (simulation end) time in seconds
  (Table 2, Figure 10).
- `goodput_mbps` — application goodput in Mb/s, excluding protocol headers
  (Table 3, Figure 10).
- `rto_count` — number of RTO events (Figure 8, Figure 11).
- `throughput_mbps` — throughput in Mb/s (Table 6). Table 6 labels it
  "Throughput"; it is kept distinct from paper "goodput".
- `delivered_bytes` — unique/original in-order bytes received at the application
  (Table 6 "Bytes Received"; Figure 11 "Original" component of total bytes received).
- `spurious_segments` — spurious retransmissions in segments (Table 6, Figure 8
  right panel).
- `received_bytes_share_pct` — documented extra. Figure 9 only: percentage share
  of the aggregate bytes received across the three protocols at a given BER.
  It is *not* a per-protocol delivery percentage. See Section 3.2.

## 2. Exact printed tables

Tables 2, 3, 4, and 6 were transcribed directly from the PDF text layer and
cross-checked against the page layout (column x-positions and page text). Trailing
zeros were normalized by the CSV numeric serializer; values are numerically exact.

- Table 2 (p. 15): no-loss rows have a blank `Recovery Delay` cell, so no
  `recovery_ms` row is emitted for `no-loss`; no-loss spurious-retx is explicitly
  `0`, efficiency `100.00`, completion `1.011 s`.
- Table 2 has no SD, so `sd` is blank for all Table 2 rows.
- Table 3 (p. 17) and Table 4 (p. 18): mean and `± SD` are both reported for every
  BER/protocol cell, including zeros. All values are retained as printed; `sd`
  therefore gives the reported SD.
- Table 6 (p. 21): values are reported point estimates with no SD. Byte values
  are integers; throughput values retain six decimals. All nine
  (scenario × threshold) combinations are included.
- Table 2's four metrics for the three Section 6.2 scenarios duplicate Figure 6's
  values exactly, so Figure 6 was not re-extracted as separate rows.

## 3. Vector-figure digitization

No OCR or raster pixel measurement was used. PyMuPDF was used to read the PDF
vector drawing paths; axis tick/gridline coordinates were mapped linearly by least
squares to their printed values. The source figures are vector graphics, so the
limiting error is the PDF coordinate precision and line width, not image
resolution.

Rounding used in `paper.csv`:

- RTO counts: 1 decimal in Figure 8; 1 decimal in Figure 11.
- Spurious segments: 1 decimal in Figure 8; integer segments in Table 6.
- Goodput: 3 decimals (Mb/s) in Figure 10.
- Elapsed/download time: 2 decimals (s) in Figure 10.
- Received-byte shares: 1 decimal percentage point in Figure 9.
- Bytes: nearest 10,000 B in Figure 11 (consistent with plot resolution), rounded
  half up; exact Table 6 bytes are untouched.
- Axis calibration residual and line-width uncertainty are roughly ≤0.5% of each
  axis full scale, or one least-reported decimal/last rounded unit above.
  Reported figure values should not be treated as more accurate than this.

Error bars: where a visible error bar is drawn and spans at least about 1 PDF point
on the relevant axis (0.8 point for Figure 10), the `sd` column contains half of
the cap-to-cap value range. This is an approximation of the plotted error bar
(which the figure does not label as SD versus CI); it is *not* a separately
reported standard deviation. Smaller/no bars are left blank rather than turning
line-width noise into a numeric SD.

### 3.1 Figure 8 (p. 18) — Section 6.3, stream scenario

Left panel: grouped bars for RTO count (0–60 axis, 20-unit ticks), three protocols
× six BER categories. Right panel: grouped bars for spurious retransmissions in
segments (0–8000 axis, ticks 0, 500, 2000, 4000, 6000, 8000), same categories.
Bar tops were read from filled rectangle geometry; error-bar caps were read from
stroked cap segments. The figure also prints some right-panel numeric labels
(0, 10.6, 284, 412.2, 0, 0 for SACK; etc.); the digitized heights reproduce those
labels within rounding.

Known discrepancy: the body text says RDQ did not trigger any RTO events, but the
left panel draws a small RDQ bar of about 5 RTOs at BER 1e-3 for all three
protocols. The CSV records the plotted value (~5.0) and flags it only through
`quality=digitized_from_vector`; it does not silently change it to zero. This is
a figure/text inconsistency in the source, not a transcription error. Treat the
BER 1e-3 RTO counts and the textual "zero RDQ RTO" claim as unresolved.

A few very small bar values (e.g. SACK RTO 0.2 at 1e-7, TCP spurious 0.2 at 1e-7)
are near the vector line-width limit; they are not distinguishable from zero at
book precision. Where an error bar is smaller than about 1 PDF point, `sd` is
blank.

### 3.2 Figure 9 (p. 19) — Section 6.3, stream scenario

This is a 100%-stacked bar composition at each BER: green = RDQ, blue = SACK,
red = TCP, summing to 100% of "Total bytes received (%)". The axis caption and
figure caption ("Stacked composition by protocol across BER values for total bytes
received in order") make clear these are relative protocol shares of aggregate
in-order bytes received, not each protocol's own delivery ratio. Values at each
BER sum to ~100% after rounding.

`received_bytes_share_pct` is therefore a derived relative-share metric, not
`delivered_bytes` and not `efficiency_pct`. There is no 1e-3 stack (plot is empty),
so 1e-3 rows are omitted rather than assigning a meaningless 0% share. For 1e-4,
RDQ ≈98.7%, SACK ≈1.0%, TCP ≈0.4%. This figure has no error bars.

### 3.3 Figure 10 (p. 20) — Section 6.4, file scenario

Two line panels with markers and error bars:

- Left: `Goodput (Mbps)`, 0–10 axis; values are average goodput for the fixed-file
  scenario.
- Right: `Simulation end time (s)`, 0–60 axis; values are total download time,
  with the 60 s simulation cap. A value of 60.0 means the run reached the cap /
  did not complete earlier (the paper explicitly says SACK and TCP fail to
  retrieve the complete file at some error rates, and RDQ sometimes fails at
  1e-4). `elapsed_s` is used for this panel.

Data points were read from the endpoint vertices of the connecting path, not from
marker bounding boxes (which are biased for triangle markers). Error bars were
read from stroked caps. Approximate uncertainty is ±0.01 Mb/s and ±0.1 s, plus
the plotted error bar where present.

Interpretation limits: this figure is figure-only (no table of its exact values),
and it is a different scenario from Table 3 (fixed 6 MB file vs continuous
stream), so small differences from Table 3 are expected and are not conflicts.
Values are rounded to 3 decimals (Mb/s) / 2 decimals (s) and are approximate.

### 3.4 Figure 11 (p. 20) — Section 6.4, file scenario

Four panels:

- Top-left: grouped bars, RTO count by BER and protocol (0–60 axis).
- Top-right: RDQ bytes received, stacked Original (dark green) / Duplicate
  (light green), 0–6×10^6 axis.
- Bottom-left: SACK bytes received, Original (dark blue) / Duplicate (light blue).
- Bottom-right: TCP bytes received, Original (dark red) / Duplicate (pink),
  0–10^7 axis.

`delivered_bytes` is the Original stack height; `duplicate_bytes` is the Duplicate
stack height. The 6×10^6 B baseline is the full 4000 × 1500 B file. Bars absent
at BER 1e-3 are recorded as zero (no received bytes / duplicate bytes drawn).
RDQ has no visible Duplicate component at any BER; the caption explicitly says
this is because RDQ produced no duplicate bytes, so its `duplicate_bytes` are
recorded as zero.

Approximate uncertainty is dominated by plotting resolution: about ±10,000 B for
bytes (hence byte values are rounded to the nearest 10,000 B) and about ±0.1
RTO counts. Small SACK duplicate bars at low BER (roughly 10^4–10^5 B) sit close
to the line-width/resolution limit; treat them as approximate and not as
high-precision measurements. RTO error bars are digitized as half span where the
cap-to-cap extent exceeds about 1 PDF point; otherwise `sd` is blank.

Figure 11 uses the fixed-file scenario from Section 6.4, not the unlimited-stream
scenario of Figure 8/Table 3. Do not merge its RTO counts or byte counts with
Section 6.3 data.

## 4. Unknowns / do-not-overclaim list

1. Tables 2 and 6 report no SD; no uncertainty should be inferred for their point
   estimates from this extraction.
2. Figure-only values have no exact published tables. They are deliberately
   rounded and labeled `digitized_*`; do not cite them as exact paper numbers.
3. Figure 9 shares are composition shares, not per-protocol delivery success.
   Its 1e-3 condition is undefined (no bar) and is omitted.
4. Figure 8's RDQ RTO bar at 1e-3 (~5) conflicts with the prose claim of zero RDQ
   RTO events; both cannot be true as plotted. Flag as an unresolved source
   inconsistency.
5. Figure 10 error bars are half-spans used as approximate SDs; the paper does not
   state in the figure whether they are SD, standard error, or confidence
   intervals. Same caveat applies to Figure 8/11 digitized `sd` values.
6. Figure 10 and Figure 11 have a 60 s simulation cap; 60.0 s does not necessarily
   mean a completed transfer, only that the simulation ended at the cap.
7. Figure 11's SACK duplicate bytes are near plotting resolution; do not treat
   tiny values below ~10^5 B as precise.
8. Recovery delay for Table 2 no-loss is blank in the paper and omitted here;
   it is not known to be zero.
