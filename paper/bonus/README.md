# Section 6 • RDQ, TCP NewReno and TCP with SACK

[Printable comparison (PDF)](report.pdf) · [Offline HTML](report.html) · [Point-by-point CSV](comparison.csv) · [All charts](charts/) · [Albalawi (2026)](https://doi.org/10.3390/electronics15040802)

This is an independent reproduction, **not the original simulation**. The project is runnable without this folder. These experiments reuse the project's RDQ implementation. “SACK” means TCP with selective acknowledgments enabled, not a separate STCP protocol.

## Findings

- **§6.1–6.2 · Controlled loss.** A four-segment window, 122,880-byte file, 2,048-byte payload, 10 Mb/s link and 60 ms RTT. With a lost retransmission the loss-to-next-send delay was 63.41 ms for RDQ versus 64 ms published, and about 933 ms for TCP and SACK versus 934 ms. A separate [ns-3 RDQ cross-check](ns3_check/results.csv) reproduced the Python model's three baseline timings to the reported precision. Absolute completion times differ. SACK did not reproduce the paper's 6,144 duplicate bytes in the double-loss case: ours had zero. The TCP run produced 90,112 vs 88,064 bytes. The loss-to-retry clock is not the time to deliver the file.
- **§6.3 · Continuous traffic.** Two streams share a 10 Mb/s link for 60 s. At BER 10⁻⁵ the same ranking holds, but the gap is different: RDQ 8.506 vs 8.138 Mb/s, SACK 1.662 vs 3.591, TCP 1.239 vs 0.806 (ours vs paper). At 10⁻⁴ TCP slightly exceeds SACK in our runs, unlike the paper. All three deliver zero at 10⁻³. A 60,000-byte BDP gives 40 × 1,500 bytes; the paper says approximately 41. The independent random number generators do not reproduce the authors' error streams.
- **§6.4 · Limited feedback.** One 6,000,000-byte file, capped at 60 s. At BER 10⁻⁴ RDQ finished in about 23.75 s on average vs roughly 48 s read from Figure 10. Our TCP and SACK runs did not finish at this rate. Always read end time alongside completion count; 60 s is a cutoff, not a success. No inferred success is assigned to an incomplete file.
- **§6.5 · Reordering.** With mild reordering and threshold 1 we saw 73 spurious retransmissions vs 72 published. With severe reordering our queue produced 161 at each threshold vs 160, 158 and 155. The reconstructed queue reproduces the broad effect but not the paper's small threshold dependence. All nine throughput differences were below 0.3% relative.

## Reading the comparison

The 198 primary rows are 63 RDQ, 126 TCP/SACK and nine reordering trials. Three extra ns-3 cross-checks are separate and do not inflate sample sizes. `reference/paper.csv` contains 105 printed points from Tables 2–4 and 6, plus 141 approximate chart readings from Figures 8–11. Figure 5 describes the scenarios, Figure 6 uses Table 2, and Table 5 defines the nine configurations. `comparison.csv` also includes measurements without a published counterpart. Filter on `status=compared` for all 246 pairs. Signed difference = observed − reference. An error relative to zero is undefined. [Extraction and uncertainty](reference/METHODS.md).

Figure 8 uses the word “sum” but contains fractional labels. We show totals and means and use the mean for the plotted comparison. Duplicate-byte equivalents are not necessarily counts of whole retransmitted segments. Figure 9 is a *share across protocols*, not delivery reliability. No share is defined when all three receive zero. Statistics inferred from error bars are estimates, not the authors' raw data.

## Reproduction

Start in the **repository root** on Linux with Python 3.12, g++ (C++20), and the ns-3.44 wheel installed in `.venv` as below. The report alone needs only Python's standard library and the included CSVs. The optional [PDF extraction](reference/README.md) requires PyMuPDF. No upload, web server, or credentials are required.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r project/requirements.txt
python3 -B paper/bonus/rdq/simulator.py
python3 -B paper/bonus/tcp/run_grid.py
python3 -B paper/bonus/reorder/run.py
.venv/bin/python -B paper/bonus/ns3_check/run_check.py
python3 -B paper/bonus/rdq/verify.py --csv paper/bonus/rdq/raw.csv
python3 -B paper/bonus/reorder/validate.py
python3 -B paper/bonus/build_report.py
```

Open `paper/bonus/report.html` offline. Print with Chromium, A4 landscape, background graphics on and browser headers off to regenerate the PDF. Save a copy before rerunning: the commands replace the generated data and charts.

[config.json](config.json) sets the shared BER levels and seeds for §§6.3–6.4. Keep the shipped grid and the [course defaults](../../project/src/config.json) for the published comparison. Changing the grid does not change the paper reference, the fixed-grid checks or captions. The paper runners override specific constants in their own processes. The models are not interchangeable: the [TCP/SACK simulator](tcp/README.md) uses ns-3 with custom window handling; the [RDQ grid](rdq/README.md) uses a Python event link; [reordering](reorder/README.md) uses an approximate queue. Handshake accounting, RTO behavior, receiver feedback, queue policy, and loss injection can all contribute to differences. This comparison does not isolate a universal protocol advantage.

## Charts

- [§6.2 · efficiency pct](charts/62_efficiency_pct.svg)
- [§6.2 · elapsed s](charts/62_elapsed_s.svg)
- [§6.2 · recovery ms](charts/62_recovery_ms.svg)
- [§6.2 · spurious bytes](charts/62_spurious_bytes.svg)
- [§6.3 · delivered bytes](charts/63_delivered_bytes.svg)
- [§6.3 · duplicate bytes](charts/63_duplicate_bytes.svg)
- [§6.3 · efficiency pct](charts/63_efficiency_pct.svg)
- [§6.3 · goodput mbps](charts/63_goodput_mbps.svg)
- [§6.3 · received bytes share pct](charts/63_received_bytes_share_pct.svg)
- [§6.3 · rto count](charts/63_rto_count.svg)
- [§6.3 · spurious segments](charts/63_spurious_segments.svg)
- [§6.4 · completion pct](charts/64_completion_pct.svg)
- [§6.4 · delivered bytes](charts/64_delivered_bytes.svg)
- [§6.4 · duplicate bytes](charts/64_duplicate_bytes.svg)
- [§6.4 · elapsed s](charts/64_elapsed_s.svg)
- [§6.4 · goodput mbps](charts/64_goodput_mbps.svg)
- [§6.4 · rto count](charts/64_rto_count.svg)
- [§6.5 · delivered bytes](charts/65_delivered_bytes.svg)
- [§6.5 · rto count](charts/65_rto_count.svg)
- [§6.5 · spurious segments](charts/65_spurious_segments.svg)
- [§6.5 · throughput mbps](charts/65_throughput_mbps.svg)
