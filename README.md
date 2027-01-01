# RDQ Lab repository

This repository separates a standalone course submission from the reference paper:

- **`project/` — Project 15: Reliable Data Transfer over an Unreliable Channel (Python ns-3).** This is the course submission. All source, tests, saved results, and documentation needed to run and evaluate it are inside `project/`. Start with [`project/README.md`](project/README.md).
- **`paper/` — reference material and independent [Section 6 experiments](paper/bonus/README.md).** The RDQ paper PDF and its notes are background literature. They are not part of the submission, are not required to run the project, and the course project does not claim to replicate Section 6 of the paper. See [`paper/README.md`](paper/README.md).

## Layout

```text
.
├── project/                 # standalone Project 15 submission
├── paper/                   # reference and separate research experiments
└── src -> project/src       # legacy compatibility symlink (not part of submission)
```

Run the submission from `project/`. The root `src` symlink exists only for older paths and must not be included in the submission.

## Reference

Abdulazaz Albalawi, *An Efficient Receiver-Driven Automatic Repeat Request (RDQ) for Transport Protocols on the Internet*, Electronics 15(4), 802 (2026). DOI: https://doi.org/10.3390/electronics15040802

## Quick links

- [Simulation settings](project/src/config.json) · [Validation and run instructions](project/README.md)
- [Section 6 charts and numerical comparisons](paper/bonus/README.md)
- [Persian summary](docs/RDQ-paper-summary-fa.pdf)
