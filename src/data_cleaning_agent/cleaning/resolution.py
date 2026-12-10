"""Row lineage, schema changes and reviewed category mappings."""
from collections import defaultdict
import re
from typing import Literal

from pydantic import Field
from rapidfuzz import fuzz, process

from ..profiling.values import missing_kind, normalized, raw_key, sequential_index_artifact
from .models import Model
from .state import CleaningError, Patch
from .transforms import _order


class Empty(Model):
    pass


def empty_rows(state, rows, columns, p):
    patch = Patch()
    for row in rows:
        if all(missing_kind(value) for value in state.frame.loc[row]):
            patch.remove_rows[row] = None
        else:
            patch.flags.append(row)
    return patch


class Duplicate(Model):
    comparison: Literal["exact", "case", "whitespace", "normalized", "identifier"] = "exact"
    keep: Literal["first", "last", "min", "max"] = "first"
    order_by: str | None = None
    order_type: Literal["numeric", "iso_date", "text"] = "numeric"
    investigate: bool = False


def duplicates(state, rows, columns, p):
    if p.comparison == "identifier" and not columns:
        raise CleaningError("identifier_columns_required")
    if p.keep in {"min", "max"} and p.order_by not in state.frame.columns:
        raise CleaningError("retention_order_column_required")
    keys = columns or tuple(state.frame.columns)
    groups = defaultdict(list)
    patch = Patch()
    for row in rows:
        values = [state.frame.at[row, col] for col in keys]
        if p.comparison == "identifier" and any(missing_kind(value) for value in values):
            continue
        if p.comparison == "case":
            values = [value.casefold() if isinstance(value, str) else value for value in values]
        elif p.comparison == "whitespace":
            values = [" ".join(value.split()) if isinstance(value, str) else value for value in values]
        elif p.comparison == "normalized":
            values = [normalized(value) if isinstance(value, str) else value for value in values]
        groups[tuple(map(raw_key, values))].append(row)
    for members in groups.values():
        if len(members) < 2:
            continue
        if p.investigate or p.comparison == "identifier":
            patch.flags.extend(members)
            if len({tuple(map(raw_key, state.frame.loc[row])) for row in members}) > 1:
                patch.conflicts += 1
            continue
        if set(keys) != set(state.frame.columns):
            raise CleaningError("deletion_requires_full_row_match")
        if p.keep in {"min", "max"}:
            order = min if p.keep == "min" else max
            keep = order(members, key=lambda row: _order(state.frame.at[row, p.order_by], p.order_type))
        else:
            keep = members[0 if p.keep == "first" else -1]
        patch.remove_rows.update({row: keep for row in members if row != keep})
    return patch


class Merge(Model):
    retain: str
    incoming: str
    decisions: dict[str, Literal["retain", "incoming"]] = Field(default_factory=dict)
    identity_basis: str = Field(min_length=1, max_length=512, repr=False)
    copy_missing: bool = True


def merge(state, rows, columns, p):
    if p.retain == p.incoming or set(rows) != {p.retain, p.incoming} or columns:
        raise CleaningError("merge_requires_two_explicit_rows")
    if not p.decisions.keys() <= set(state.frame.columns):
        raise CleaningError("unknown_merge_column")
    patch = Patch()
    for col in state.frame.columns:
        left, right = state.frame.at[p.retain, col], state.frame.at[p.incoming, col]
        if raw_key(left) == raw_key(right):
            continue
        decision = p.decisions.get(col)
        if not missing_kind(left) and not missing_kind(right) and decision is None:
            patch.conflicts += 1
        elif decision == "incoming" or (decision is None and p.copy_missing and missing_kind(left) and not missing_kind(right)):
            patch.set_cell(state, p.retain, col, right)
    patch.remove_rows[p.incoming] = p.retain
    return patch


class Category(Model):
    mappings: dict[str, str] = Field(default_factory=dict)
    reference: tuple[str, ...] = Field(default=(), max_length=1000)
    case: Literal["upper", "lower", "casefold"] | None = None
    suggest: bool = False
    similarity: float = Field(default=90, ge=0, le=100)


def category(state, rows, columns, p):
    if p.suggest and not p.reference:
        raise CleaningError("reference_categories_required")
    if not p.suggest and not (p.mappings or p.case):
        raise CleaningError("explicit_category_mapping_required")
    allowed = set(p.reference)
    patch = Patch()
    checked = {}
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if not isinstance(value, str) or missing_kind(value):
                continue
            if p.suggest:
                if value in allowed:
                    continue
                if value not in checked:
                    if len(checked) >= 1000:
                        patch.flags.append(row)
                        continue
                    checked[value] = process.extractOne(value, p.reference, scorer=fuzz.ratio, processor=normalized,
                                                        score_cutoff=p.similarity)
                if checked[value]:
                    _, score, index = checked[value]
                    patch.flags.append(row)
                    if len(patch.evidence) < 10:
                        patch.evidence.append({"row_id": row, "column_id": col, "reference_index": str(index),
                                               "similarity": str(round(score, 2))})
                continue
            new = p.mappings.get(value, value)
            if p.case:
                new = {"upper": str.upper, "lower": str.lower, "casefold": str.casefold}[p.case](new)
            if allowed and value != new and new not in allowed:
                raise CleaningError("category_target_not_in_reference")
            patch.set_cell(state, row, col, new)
    return patch


class Schema(Model):
    rename: dict[str, str] = Field(default_factory=dict)
    normalize_headers: bool = False
    drop: tuple[str, ...] = ()
    redundant_with: dict[str, str] = Field(default_factory=dict)
    index_columns: tuple[str, ...] = ()
    order: tuple[str, ...] | None = None
    expected_headers: tuple[str, ...] | None = None


def schema(state, rows, columns, p):
    existing = set(state.frame.columns)
    if not (set(p.rename) | set(p.drop) | set(p.redundant_with) | set(p.redundant_with.values())) <= existing:
        raise CleaningError("unknown_schema_column")
    if set(p.rename).intersection(p.drop):
        raise CleaningError("cannot_rename_deleted_column")
    if not set(p.index_columns) <= set(p.drop) or set(p.index_columns) & set(p.redundant_with):
        raise CleaningError("invalid_index_removal")
    if any(target == source or source in p.drop for target, source in p.redundant_with.items()):
        raise CleaningError("redundant_column_requires_retained_reference")
    patch = Patch(order=p.order)
    for col in p.drop:
        if col in p.redundant_with:
            reference = p.redundant_with[col]
            valid = all(raw_key(val) == raw_key(other) for val, other in zip(state.frame[col], state.frame[reference]))
        elif col in p.index_columns:
            valid = sequential_index_artifact(state.headers[col], state.frame[col])
        else:
            valid = all(missing_kind(val) for val in state.frame[col])
        if not valid:
            raise CleaningError("column_is_not_empty_or_redundant")
        patch.remove_columns.add(col)
    retained = [col for col in state.frame.columns if col not in patch.remove_columns]
    if p.order is not None and (set(p.order) != set(retained) or len(p.order) != len(retained)):
        raise CleaningError("invalid_column_order")
    seen = set()
    for col in p.order or retained:
        before = state.headers[col]
        value = p.rename.get(col, before)
        if p.normalize_headers:
            value = re.sub(r"[\W_]+", "_", normalized(str(value or ""))).strip("_") or col
            root = value
            index = 2
            while value in seen:
                value = f"{root}_{index}"
                index += 1
        if (p.rename or p.normalize_headers) and (not isinstance(value, str) or not value.strip() or value in seen):
            raise CleaningError("empty_or_duplicate_destination_header")
        if value != before:
            patch.headers[col] = value
        seen.add(value)
    if p.expected_headers is not None and tuple(patch.headers.get(col, state.headers[col]) for col in (
        p.order or retained
    )) != p.expected_headers:
        raise CleaningError("schema_alignment_failed")
    return patch
