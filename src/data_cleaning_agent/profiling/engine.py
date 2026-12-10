"""Run Stage 3 profiling locally without changing the source or its frame."""
from collections import Counter, defaultdict
from functools import partial
from time import perf_counter
import re

import numpy as np
import pandas as pd

from ..ingestion.loader import Dataset
from ..reporting.profile_report import Issue, ProfileReport, QualityDimension
from ..validation.rules import compile_pattern, evaluate, resolve
from .columns import profile_column
from .configuration import DIMENSIONS, ProfilingConfig
from .duplicates import fuzzy_pairs, groups
from .recommendations import recommend
from .values import missing_kind, normalized, raw_key, sequential_index_artifact

QUALITY_BASES = {
    "completeness": "All source cells; null, empty and whitespace-only values fail.",
    "uniqueness": "Source rows; exact duplicates and configured uniqueness violations fail.",
    "validity": "Distinct cells assessed by explicit allowed-value, range, type and regex rules.",
    "consistency": "Distinct target cells assessed by explicit cross-column or product rules.",
    "integrity": "Distinct target cells checked against a supplied reference key set.",
    "accuracy": "Distinct target cells compared to a unique reference key with a known value.",
}


def _quality(dataset, weights, missing, exact_duplicates, rule_results):
    assessed = defaultdict(set)
    failed = defaultdict(set)
    failed["uniqueness"].update(exact_duplicates)
    width = dataset.metadata.columns
    for result in rule_results:
        dimension = result.dimension
        if dimension == "completeness":
            continue  # Required-field failures are already included in the cell mask.
        if dimension == "uniqueness":
            failed[dimension].update(result.failures)
            continue
        assessed[dimension].update(row * width + result.column for row in result.assessed)
        failed[dimension].update(row * width + result.column for row in result.failures)
    quality = {}
    for dimension in DIMENSIONS:
        if dimension == "completeness":
            total, failures = missing.size, int(missing.sum())
        elif dimension == "uniqueness":
            total, failures = dataset.metadata.rows, len(failed[dimension])
        else:
            total, failures = len(assessed[dimension]), len(failed[dimension])
        quality[dimension] = QualityDimension(
            assessed=total, violations=failures, score=round(100 * (total - failures) / total, 4) if total else None,
            weight=weights.get(dimension, 0.0), basis=QUALITY_BASES[dimension],
        )
    applicable = [item for item in quality.values() if item.score is not None and item.weight > 0]
    if applicable:
        largest_weight = max(item.weight for item in applicable)
        weighted = sum(item.weight / largest_weight * item.score for item in applicable)
        overall = round(weighted / sum(item.weight / largest_weight for item in applicable), 4)
    else:
        overall = None
    return quality, overall


def _structure(dataset, config, source, emit):
    headers = [value.strip() if isinstance(value, str) else value for value in dataset.headers]
    counts = Counter(raw_key(header) for header in headers if missing_kind(header) is None)
    conventions = defaultdict(list)
    seen_columns = {}
    for col, header in enumerate(headers):
        if missing_kind(header) is not None:
            emit("empty_header", (), column=col, severity="high")
        elif counts[raw_key(header)] > 1:
            emit("duplicate_header", (), column=col, severity="high")
        if isinstance(header, str) and header:
            if "_" in header:
                convention = "snake"
            elif " " in header:
                convention = "spaces"
            elif "-" in header:
                convention = "hyphen"
            elif re.search(r"[a-z][A-Z]", header):
                convention = "camel"
            else:
                convention = "simple"
            if convention != "simple":
                conventions[convention].append(col)
        if config.expected_columns is not None and header not in config.expected_columns:
            emit("unexpected_column", (), column=col, severity="medium")
        if sequential_index_artifact(header, source[col]):
            emit("sequential_index_candidate", (), column=col, severity="info",
                 evidence={"affected_cells": len(source[col])})
        signature = tuple(map(raw_key, source[col]))
        if signature in seen_columns and any(missing_kind(value) is None for value in source[col]):
            emit("redundant_column", (), column=col,
                 evidence={"same_as": dataset.column_ids[seen_columns[signature]]}, confidence=0.95)
        else:
            seen_columns[signature] = col
    if len(conventions) > 1:
        emit("header_convention", (), evidence={"conventions": sorted(conventions)}, severity="info")
    for position, required in enumerate(config.expected_columns or (), 1):
        if required not in headers:
            emit("missing_expected_column", (), evidence={"expected_schema_position": position}, severity="high")


def _duplicates(source, rows, identifiers, emit):
    raw = list(zip(*(map(raw_key, values) for values in source)))
    duplicates = [row for batch in groups(raw) if len(batch) > 1 for row in batch]
    emit("exact_duplicate", duplicates, severity="high")
    variants = (
        ("case_insensitive_duplicate", str.casefold),
        ("whitespace_normalized_duplicate", lambda value: " ".join(value.split())),
        ("normalized_duplicate", normalized),
    )
    for category, transform in variants:
        keys = [tuple(raw_key(transform(value) if isinstance(value, str) else value) for value in row)
                for row in rows]
        affected = []
        for group in groups(keys):
            if len(group) > 1 and any(raw[i] != raw[group[0]] for i in group[1:]):
                affected.extend(group)
        emit(category, affected, confidence=0.85)
    for col in sorted(identifiers):
        index = defaultdict(list)
        for row, value in enumerate(source[col]):
            if missing_kind(value) is None:
                index[raw_key(value)].append(row)
        duplicates_by_key, conflicts = [], []
        for members in index.values():
            if len(members) > 1:
                duplicates_by_key.extend(members)
                if any(raw[row] != raw[members[0]] for row in members[1:]):
                    conflicts.extend(members)
        emit("duplicate_identifier", duplicates_by_key, column=col, severity="high")
        emit("conflicting_identifier", conflicts, column=col, confidence=0.9, severity="high")
    return duplicates


def _entities(rows, columns, config, emit):
    if not columns or not config.fuzzy_budget:
        return 0, False
    entities = defaultdict(list)
    for index, row in enumerate(rows):
        values = [row[col] for col in columns]
        if all(isinstance(value, str) and value.strip() for value in values):
            signature = " | ".join(normalized(value) for value in values)
            if 4 <= len(signature) <= 512:
                entities[signature].append(index)
    candidates, comparisons, limited = fuzzy_pairs(
        entities, threshold=config.similarity_threshold, budget=config.fuzzy_budget,
        bucket_size=config.fuzzy_bucket_size, max_matches=config.max_fuzzy_matches,
    )
    for left, right, score in candidates:
        emit("fuzzy_entity_match", entities[left] + entities[right], column=columns[0] if len(columns) == 1 else None,
             evidence={"similarity": score, "left_count": len(entities[left]), "right_count": len(entities[right]),
                       "blocking": "shared three-character prefix or suffix"},
             confidence=score / 100)
    return comparisons, limited


def _composite_duplicates(dataset, rows, keys, emit):
    for key in keys:
        columns = tuple(resolve(dataset, name) for name in key)
        if len(set(columns)) != len(columns):
            raise ValueError("Composite key aliases must refer to distinct columns.")
        buckets = defaultdict(list)
        for index, row in enumerate(rows):
            values = tuple(row[col] for col in columns)
            if not any(missing_kind(value) for value in values):
                buckets[tuple(map(raw_key, values))].append(index)
        groups_of_duplicates = [members for members in buckets.values() if len(members) > 1]
        evidence = {"key_columns": [dataset.column_ids[col] for col in columns], "key_type": "composite"}
        emit("duplicate_identifier", (row for members in groups_of_duplicates for row in members),
             severity="high", evidence=evidence)
        emit("conflicting_identifier", (index for members in groups_of_duplicates
             if len({tuple(map(raw_key, rows[row])) for row in members}) > 1 for index in members),
             severity="high", evidence=evidence)


def _cohort_anomalies(dataset, rows, config, emit, warnings):
    from .statistics import numeric_profile

    for column, names in config.outlier_groups.items():
        target = resolve(dataset, column)
        grouping = tuple(resolve(dataset, name) for name in names)
        if target in grouping or len(set(grouping)) != len(grouping):
            raise ValueError("Anomaly groups must be distinct from the numeric target.")
        buckets = defaultdict(dict)
        for index, row in enumerate(rows):
            values = tuple(row[col] for col in grouping)
            if not any(missing_kind(value) for value in values):
                buckets[tuple(map(raw_key, values))][index] = row[target]
                if len(buckets) > 512:
                    warnings.append(f"Grouped anomalies skipped for {dataset.column_ids[target]} due to group cardinality.")
                    break
        else:
            iqr, z = [], []
            for values in buckets.values():
                if len(values) >= 4:
                    _, iqr_rows, z_rows, _ = numeric_profile(values, config.iqr_multiplier, config.z_threshold)
                    iqr.extend(iqr_rows)
                    if len(values) >= 4:
                        z.extend(z_rows)
            evidence = {"group_columns": [dataset.column_ids[col] for col in grouping]}
            if iqr:
                emit("group_iqr_outlier", iqr, column=target, severity="info", evidence=evidence)
            if z:
                emit("group_z_score_outlier", z, column=target, severity="info", evidence=evidence)


def profile_dataset(
    dataset: Dataset, config: ProfilingConfig | None = None, *, references: dict[str, Dataset] | None = None,
) -> ProfileReport:
    config = config or ProfilingConfig()
    started = perf_counter()
    total, width = dataset.metadata.rows, dataset.metadata.columns
    source = [dataset.frame[name].tolist() for name in dataset.column_ids]
    rows = list(zip(*source))
    issues = []
    missing = np.zeros((total, width), dtype=bool)

    def emit(category, positions, *, column=None, severity="medium", confidence=1.0, evidence=None):
        positions = sorted(set(positions))
        if not positions and category in {
            "null_value", "empty_string", "whitespace_only", "hidden_missing_candidate", "empty_row",
            "exact_duplicate", "case_insensitive_duplicate", "whitespace_normalized_duplicate",
            "normalized_duplicate", "duplicate_identifier", "conflicting_identifier", "numeric_stored_as_text",
            "category_unexpected", "rare_category", "iqr_outlier", "z_score_outlier",
        }:
            return
        masked = {"preview": "[masked]", **(evidence or {})}
        identifier = dataset.column_ids[column] if column is not None else None
        issues.append(Issue(
            issue_id=f"issue-{len(issues) + 1:04}", category=category, column_id=identifier,
            affected_row_ids=[dataset.row_ids[row] for row in positions], affected_records=len(positions),
            severity=severity, confidence=round(confidence, 4), evidence=masked,
        ))

    warnings = [
        "Findings are review candidates. The profile does not apply any transformations.",
        "Evidence omits raw cell values and headers. Heuristic sensitivity detection is incomplete.",
    ]
    _structure(dataset, config, source, emit)
    markers = {marker.strip().casefold() for marker in config.missing_markers}
    overrides = {resolve(dataset, name): value for name, value in config.semantic_overrides.items()}
    allowed = {resolve(dataset, name): value for name, value in config.allowed_categories.items()}
    special = {resolve(dataset, name): compile_pattern(pattern) for name, pattern in config.special_characters.items()}
    sensitive = {kind: compile_pattern(pattern) for kind, pattern in config.sensitive_patterns.items()}
    profiles, numeric_columns = [], {}
    identifiers = {resolve(dataset, name) for name in config.identifiers}
    for col, column in enumerate(source):
        emit_column = partial(emit, column=col)
        positions = defaultdict(list)
        observed = {}
        for row, value in enumerate(column):
            kind = missing_kind(value)
            if kind:
                missing[row, col] = True
                positions[kind].append(row)
            elif isinstance(value, str) and value.strip().casefold() in markers:
                positions["hidden_missing_candidate"].append(row)
            else:
                observed[row] = value
        for category, affected in positions.items():
            emit_column(category, affected, confidence=0.65 if category == "hidden_missing_candidate" else 1)
        absent = int(missing[:, col].sum())
        if absent == total:
            emit_column("empty_column", range(total), severity="high")
        profile, points, limited = profile_column(
            col, dataset, observed, absent, len(positions.get("hidden_missing_candidate", ())), config,
            "identifier" if col in identifiers else overrides.get(col), allowed.get(col),
            special.get(col), sensitive, emit_column,
        )
        profiles.append(profile)
        if points:
            numeric_columns[profile.column_id] = points
        if limited:
            warnings.append(f"Categorical matching was capped for {profile.column_id}.")
    for profile in profiles:
        if profile.semantic_type == "identifier":
            identifiers.add(dataset.column_ids.index(profile.column_id))
    row_absent = missing.sum(axis=1)
    emit("empty_row", np.flatnonzero(row_absent == width), severity="high")
    patterns = Counter(tuple(dataset.column_ids[col] for col in np.flatnonzero(mask)) for mask in missing if mask.any())
    missing_patterns = [{"columns": list(cols), "rows": count} for cols, count in patterns.most_common(10)]
    if len(patterns) > 10:
        warnings.append("Only the ten most frequent observed missingness patterns are shown.")
    formulas_by_column = defaultdict(list)
    for row, col in dataset.formulas:
        formulas_by_column[col].append(row)
    for col, positions in formulas_by_column.items():
        emit("formula_cell", positions, column=col, severity="info")
    duplicates = _duplicates(source, rows, identifiers, emit)
    _composite_duplicates(dataset, rows, config.duplicate_keys, emit)
    _cohort_anomalies(dataset, rows, config, emit, warnings)
    entity_columns = [resolve(dataset, name) for name in config.entity_columns]
    if not entity_columns:
        entity_columns = [i for i, profile in enumerate(profiles) if profile.semantic_type == "name"][:2]
    comparisons, limited = _entities(rows, entity_columns, config, emit)
    if limited:
        warnings.append("Entity matching hit a bucket, comparison, or match cap. Some pairs were not evaluated.")
    rule_results = evaluate(dataset, config.rules, references or {})
    for result in rule_results:
        if result.unassessed:
            warnings.append(f"Rule {result.rule_index}: {result.unassessed} rows were outside the assessed population.")
        if result.failures:
            emit(result.category, result.failures, column=result.column, severity="high",
                 evidence={"rule_index": result.rule_index, "assessed": len(result.assessed)})
    quality, overall = _quality(dataset, config.weights, missing, duplicates, rule_results)
    correlation = {}
    if config.correlation and len(numeric_columns) >= 2:
        frame = pd.DataFrame({column: pd.Series(points, dtype=float) for column, points in numeric_columns.items()})
        for column, values in frame.corr(min_periods=3).items():
            correlation[column] = {target: round(float(value), 5) for target, value in values.items()
                                   if np.isfinite(value)}
    return ProfileReport(
        metadata=dataset.metadata, columns=profiles, row_missing_percent={
            identifier: round(100 * int(count) / width, 4)
            for identifier, count in zip(dataset.row_ids, row_absent)
        }, missing_patterns=missing_patterns, issues=issues,
        recommendations=[recommend(issue) for issue in issues],
        severity_distribution=dict(Counter(issue.severity for issue in issues)),
        quality=quality, overall_score=overall, correlation=correlation, fuzzy_comparisons=comparisons,
        profiling_seconds=round(perf_counter() - started, 6), warnings=warnings,
    )
