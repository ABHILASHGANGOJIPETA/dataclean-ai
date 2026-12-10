"""Exact, normalized and bounded fuzzy comparisons."""
from collections import defaultdict
from itertools import combinations

from rapidfuzz import fuzz


def groups(keys):
    buckets = defaultdict(list)
    for row, key in enumerate(keys):
        buckets[key].append(row)
    return buckets.values()


def fuzzy_pairs(values, *, threshold, budget, bucket_size, max_matches):
    """Compare unique strings in stable prefix/suffix buckets with hard limits."""
    blocks = defaultdict(list)
    for value in sorted(set(values)):
        if len(value) < 4:
            continue
        for block in (("prefix", value[:3]), ("suffix", value[-3:])):
            blocks[block].append(value)
    compared = set()
    matches = []
    limited = False
    for bucket in sorted(blocks.values(), key=len):
        if len(bucket) > bucket_size:
            limited = True
        for left, right in combinations(bucket[:bucket_size], 2):
            pair = left, right
            if pair in compared:
                continue
            if len(compared) >= budget or len(matches) >= max_matches:
                return matches, len(compared), True
            compared.add(pair)
            score = fuzz.ratio(left, right, score_cutoff=threshold)
            if score:
                matches.append((left, right, round(score, 2)))
    return matches, len(compared), limited
