"""Finite numeric summaries and potential outlier positions."""
import math

import numpy as np

from .values import number


def numeric_profile(values, iqr_multiplier: float, z_threshold: float):
    points = {}
    for row, value in values.items():
        numeric = number(value)
        if numeric is not None and abs(numeric) <= 1e140:
            points[row] = float(numeric)
    if not points:
        return {}, [], [], points
    sample = np.array(list(points.values()), dtype=float)
    q05, q25, median, q75, q95 = np.percentile(sample, [5, 25, 50, 75, 95])
    mean = sample.mean()
    std = sample.std()
    summary = {
        "min": float(sample.min()), "max": float(sample.max()), "mean": float(mean),
        "median": float(median), "standard_deviation": float(std), "variance": float(std ** 2),
        "p05": float(q05), "q1": float(q25), "q3": float(q75), "p95": float(q95),
        "numeric_count": float(len(sample)),
    }
    spread = q75 - q25
    iqr = []
    if len(sample) >= 4 and spread > 0:
        iqr = [row for row, val in points.items()
               if val < q25 - iqr_multiplier * spread or val > q75 + iqr_multiplier * spread]
    z = []
    if len(sample) >= 3 and std > 0 and math.isfinite(std):
        standardized = (sample - mean) / std
        summary["skewness"] = float(np.mean(standardized ** 3))
        z = [row for row, value in zip(points, standardized) if abs(value) > z_threshold]
    return summary, iqr, z, points
