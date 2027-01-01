"""Fault scenario definitions for the RDQ ns-3 simulation."""

from rdq import DATA, SNACK

CASES = (
    "no-loss",
    "data-loss",
    "retransmission-loss",
    "request-loss",
    "tail-loss",
    "duplicate-data",
    "corrupt-data",
    "corrupt-request",
)


def scenarios(chunks):
    if chunks:
        last = len(chunks) - 1
        return {
            "no-loss": (set(), set()),
            "data-loss": ({(DATA, 0, 1)}, set()),
            "retransmission-loss": ({(DATA, 0, 1), (DATA, 0, 2)}, set()),
            "request-loss": ({(SNACK, 0, 1)}, set()),
            "tail-loss": ({(DATA, last, 1)}, set()),
            "duplicate-data": (set(), set()),
            "corrupt-data": (set(), {(DATA, 0, 1)}),
            "corrupt-request": (set(), {(SNACK, 0, 1)}),
        }
    return {case: (set(), set()) for case in CASES}


def duplicate_sequence(case, chunks):
    return min(1, len(chunks) - 1) if case == "duplicate-data" else -1
