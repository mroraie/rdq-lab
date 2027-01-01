"""Shared input grid for the Section 6.3 and 6.4 experiments."""
import json
from pathlib import Path


def load_grid():
    data = json.loads(Path(__file__).with_name('config.json').read_text(encoding='utf-8'))
    if not isinstance(data, dict) or set(data) != {'ber', 'seeds'}:
        raise ValueError('Expected ber and seeds in the paper config')
    rates, seeds = data['ber'], data['seeds']
    if not (isinstance(rates, list) and rates and all(
            type(x) in (float, int) and 0 < x < 1 for x in rates)):
        raise ValueError('BER must be a non-empty list of probabilities in (0, 1)')
    if not (isinstance(seeds, list) and seeds and all(
            type(x) is int and 1 <= x < 2**31 for x in seeds)):
        raise ValueError('Seeds must be positive 31-bit integers')
    if len(set(rates)) != len(rates) or len(set(seeds)) != len(seeds):
        raise ValueError('Duplicate rates or seeds')
    return tuple(rates), tuple(seeds)


def ber_label(rate):
    from decimal import Decimal
    return format(Decimal(str(rate)).normalize(), 'e')
