# H100 pipeline ablation

[Build and run](../../../../README.md) · [繁體中文報告](REPORT.zh-TW.md) · [Timing protocol](protocol.json) · [Hardware and software](environment.txt)

On December 15, 2026, the full pipeline achieved **2.684×** the throughput of sequential execution on one H100 and 16 CPU cores. Running eight provers with a barrier between preparation and proving already yielded **2.588×**. The remaining gain from enabling both forms of overlap was **3.70%**.

## Paired measurements

[Job 531054](sacct-531054.txt) ran all 11 configurations on the same GPU on hgpn17. Each of eight randomized blocks included one 48-epoch batch per configuration. Each epoch used one of four synthetic snapshots with 1,024 accounts. All configurations used the same keys. An independent CPU verifier accepted all **4,224** timed proofs. Witnesses matched byte for byte for each input.

| Schedule | Provers × threads | Median epochs/s | Paired speedup vs. (a) | 95% CI |
| --- | ---: | ---: | ---: | ---: |
| (a) Sequential | 1 × 16 | 3.533 | 1.000× | — |
| (b) Overlap | 1 × 16 | 3.562 | 1.013× | 1.004–1.024 |
| (c1) Phased | 1 × 16 | 3.546 | 1.001× | 0.977–1.026 |
| (c2) Phased | 2 × 8 | 5.573 | 1.596× | 1.570–1.627 |
| (c4) Phased | 4 × 4 | 7.879 | 2.236× | 2.173–2.311 |
| (c8) Phased | 8 × 2 | 9.129 | 2.588× | 2.566–2.616 |
| (d) Full pipeline | 8 × 2 | 9.426 | 2.684× | 2.646–2.731 |

The sequential scheduler completes each proof before preparing the next input. Phased runs prepare all witnesses before dispatching proofs. Both use serial Merkle and witness preparation. The overlap and full schedules use separate CUDA streams for Merkle and witness work and allow preparation to overlap proving across epochs.

Four controls complement the table. Fixing each prover at two threads yielded 2.399, 4.132, and 6.585 epochs/s with one, two, and four provers. Keeping the barrier and enabling only the two preparation streams yielded 9.164 epochs/s with eight provers.

Throughput includes file I/O, verification, and pipeline fill and drain. Loading and 24 warmup proofs per pool are excluded. Speedups are geometric means of paired ratios. Percentile intervals use 50,000 bootstrap resamples of whole blocks. See the [batch records](blocks.json), [stage times](batches.csv), [epoch data and proof hashes](epochs.csv.gz), and [statistics](statistics.json).

![Throughput for each of the eight blocks](ablation.png)

## CPU solving and request latency

With one prover in the phased schedule, median solver time fell from **303.118 ms** with two threads to **171.689 ms** with sixteen threads. This measures the gnark solver call directly. Each value is the median of the eight batch medians.

| Active provers | Threads each | Mean service time per request (ms) | Proving span per epoch (ms) |
| ---: | ---: | ---: | ---: |
| 1 | 16 | 277.750 | 277.788 |
| 2 | 8 | 351.172 | 175.674 |
| 4 | 4 | 477.055 | 123.202 |
| 8 | 2 | 820.077 | 105.847 |

Each row reports medians across eight phased batches. Service time runs from dispatch through verified proof output. Proving span per epoch divides the time from first dispatch to last completion by 48. With eight provers, requests take longer individually, but an average of 7.75 requests are in flight during the proving phase.

![Host scheduling in the first 48-epoch full-pipeline batch](full-pipeline.png)

## GPU scheduling

[Job 531085](sacct-531085.txt) recorded three separate 16-epoch batches on hgpn01. With eight provers, GPU kernel start-to-end intervals overlapped across processes for 935.989 ms. The 750 recorded GPU context slices had **zero cross-process overlap**. This supports time-slicing. Single-prover kernel intervals covered 21.78% of the batch, compared with 61.86% for eight provers. These fractions measure elapsed time coverage and cannot establish SM occupancy.

The blank intervals at the start of the plot include CPU work. In the eight-prover run, the first request started at 5.2 ms, loaded its witness in 14.2 ms and spent 311.2 ms solving. The first prover kernel appeared at 340.7 ms. See [host timings](profile-epochs.csv), [kernel intervals](kernels.csv.gz), [context slices](context-slices.csv), and [trace statistics](kernel-statistics.json).

![Prover kernel lifetimes and GPU context scheduling](timeline.png)

The first trace in job 531054 captured preparation kernels only. [Job 531082](sacct-531082.txt) confirmed that exiting through libc after the last request flushed the Go workers' trace buffers. Job 531085 also enabled GPU context switches. Nsight Systems 2024.5.1 reported using its CUDA 12.6 tracing libraries with a driver supporting CUDA 13.0. The build used CUDA Toolkit 12.4. All profiling runs are excluded from the paired measurements.

## Reproduce the analysis

Run from the repository root after completing both [Slurm jobs](../../../../README.md#run). Set `TIMING_ID` and `TRACE_ID` to your job IDs. The raw proof files, keys and Nsight binaries stay in the local output directories. The repository contains the exported measurements.

```bash
python -m pip install -r pipeline/requirements-analysis.txt
R="out/ablation-$TIMING_ID"
T="out/trace-$TRACE_ID"
D="$R/analysis"
python pipeline/scripts/analyze_ablation.py "$R" --verifier out/ablation_cpu --out "$D"
python pipeline/scripts/trace_ablation.py "$T" --timing "$R/timing" --out "$D"
python pipeline/scripts/plot_ablation.py "$D"
```

To regenerate the throughput and GPU scheduling figures from the archived data alone, run `python pipeline/scripts/plot_ablation.py pipeline/results/ablation-20261215/nano5`. The [original submission](submitted-531054.sbatch) matches the digest in the timing protocol. The current launch scripts separate timing from profiling and take the Slurm account from the command line.
