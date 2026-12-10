"""Reviewed numerical, business-rule and privacy operations."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import hmac
import re
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from ..profiling.values import missing_kind, number, raw_key
from ..validation.rules import resolve
from .models import Model, Scalar
from .state import CleaningError, Patch
from .transforms import Match

UNITS = {
    "g": ("mass", Decimal(".001")), "kg": ("mass", Decimal(1)),
    "cm": ("length", Decimal(".01")), "m": ("length", Decimal(1)),
    "ml": ("volume", Decimal(".001")), "l": ("volume", Decimal(1)),
}


class Unit(Model):
    source: Literal["g", "kg", "cm", "m", "ml", "l"]
    target: Literal["g", "kg", "cm", "m", "ml", "l"]
    bare_values_are_source: bool = False
    append_unit: bool = True


def units(state, rows, columns, p):
    dim, scale = UNITS[p.source]
    target_dim, target_scale = UNITS[p.target]
    if dim != target_dim:
        raise CleaningError("incompatible_units")
    factor = scale / target_scale
    patch = Patch(evidence=[{"factor": str(factor), "source_unit": p.source, "target_unit": p.target}])
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if missing_kind(value):
                continue
            match = re.fullmatch(r"(.+?)\s*([A-Za-z]+)", value.strip()) if isinstance(value, str) else None
            if match and match[2] == p.source:
                numeric = number(match[1].strip())
            else:
                numeric = number(value) if p.bare_values_are_source else None
            if numeric is None:
                patch.flags.append(row)
                continue
            converted = numeric * factor
            patch.set_cell(state, row, col, f"{converted:f} {p.target}" if p.append_unit else converted)
    return patch


class Outliers(Model):
    method: Literal["iqr", "z", "bounds"] = "iqr"
    action: Literal["flag", "clip", "winsorize", "replace"] = "flag"
    threshold: float = Field(default=1.5, gt=0, le=20)
    lower: Decimal | None = None
    upper: Decimal | None = None
    percentile: float = Field(default=5, gt=0, lt=50)
    replacement: Decimal | None = None
    business_basis: str | None = Field(default=None, max_length=512, repr=False)
    groups: tuple[str, ...] = Field(default=(), max_length=4)
    minimum_group_size: int = Field(default=4, ge=4, le=1000)

    @model_validator(mode="after")
    def bounds(self):
        if self.action == "clip" and (self.lower is None or self.upper is None or self.lower > self.upper):
            raise ValueError("Clip requires ordered bounds.")
        if self.action == "replace" and (self.replacement is None or not self.business_basis):
            raise ValueError("Replacement requires a documented rule.")
        if self.method == "bounds" and (self.lower is None or self.upper is None or self.lower > self.upper
                                        or not self.business_basis):
            raise ValueError("Domain thresholds need ordered bounds and a documented rule.")
        return self


def _outlier_limits(p, values):
    if p.method == "bounds":
        return float(p.lower), float(p.upper)
    if p.method == "iqr":
        q1, q3 = np.percentile(values, [25, 75])
        spread = q3 - q1
        return (q1 - p.threshold * spread, q3 + p.threshold * spread) if spread else None
    mean, std = values.mean(), values.std()
    return (mean - p.threshold * std, mean + p.threshold * std) if std else None


def outliers(state, rows, columns, p):
    patch = Patch()
    if not set(p.groups) <= set(state.frame.columns) or set(p.groups) & set(columns):
        raise CleaningError("invalid_outlier_groups")
    cohorts = defaultdict(list)
    if p.groups:
        for row, values in zip(state.frame.index, state.frame[list(p.groups)].itertuples(index=False, name=None)):
            if not any(missing_kind(value) for value in values):
                cohorts[tuple(map(raw_key, values))].append(row)
    else:
        cohorts[()] = state.frame.index
    selected = set(rows)
    for col in columns:
        points = {row: number(val) for row, val in state.frame[col].items()}
        points = {row: val for row, val in points.items() if val is not None and abs(val) < Decimal("1e140")}
        for members in cohorts.values():
            numeric = {row: points[row] for row in members if row in points}
            if len(numeric) < p.minimum_group_size and (p.method != "bounds" or p.action == "winsorize"):
                continue
            values = np.array([float(val) for val in numeric.values()])
            bounds = _outlier_limits(p, values)
            if bounds is None:
                continue
            low, high = bounds
            lower, upper = p.lower, p.upper
            if p.action == "winsorize":
                lower, upper = (Decimal(str(v)) for v in np.percentile(values, [p.percentile, 100 - p.percentile]))
            for row, value in numeric.items():
                if row not in selected or low <= float(value) <= high:
                    continue
                patch.flags.append(row)
                if p.action == "replace":
                    patch.set_cell(state, row, col, p.replacement)
                elif p.action in {"clip", "winsorize"}:
                    patch.set_cell(state, row, col, min(max(value, lower), upper))
    return patch


class Business(Model):
    method: Literal["map", "constant", "clamp", "copy", "add", "subtract", "multiply", "divide", "reference",
                    "reference_review", "join_text", "split_text"]
    basis: str = Field(min_length=1, max_length=512, repr=False)
    mappings: dict[str, Scalar] = Field(default_factory=dict)
    value: Scalar = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    operands: tuple[str, ...] = ()
    when: Match | None = None
    reference: str | None = None
    reference_key: str | None = None
    reference_value: str | None = None
    lookup_column: str | None = None
    separator: str | None = Field(default=None, min_length=1, max_length=32, repr=False)
    part_count: int | None = Field(default=None, ge=2, le=16)
    part_index: int | None = Field(default=None, ge=0, le=15)


def business(state, rows, columns, p):
    required = {"copy": 1, "add": 2, "subtract": 2, "multiply": 2, "divide": 2, "join_text": 2,
                "split_text": 1}.get(p.method, 0)
    related = (*p.operands, *((p.when.column,) if p.when else ()), *((p.lookup_column,) if p.lookup_column else ()))
    if len(p.operands) != required or not set(related) <= set(state.frame.columns):
        raise CleaningError("invalid_authoritative_columns")
    if set(p.operands).intersection(columns):
        raise CleaningError("target_cannot_be_its_own_authority")
    text_method = p.method in {"join_text", "split_text"}
    if text_method and (not p.separator or len(columns) != 1 or
                        p.method == "split_text" and (p.part_count is None or p.part_index is None
                                                      or p.part_index >= p.part_count)):
        raise CleaningError("invalid_text_derivation_configuration")
    if p.method == "clamp" and (p.minimum is None or p.maximum is None or p.minimum > p.maximum):
        raise CleaningError("invalid_business_range")
    lookup = {}
    if p.method in {"reference", "reference_review"}:
        if p.reference not in state.references or not (p.reference_key and p.lookup_column):
            raise CleaningError("reference_configuration_required")
        reference = state.references[p.reference]
        key_col = reference.column_ids[resolve(reference, p.reference_key)]
        value_col = reference.column_ids[resolve(reference, p.reference_value)] if p.reference_value else key_col
        if p.method == "reference" and not p.reference_value:
            raise CleaningError("reference_value_required")
        for key, value in zip(reference.frame[key_col], reference.frame[value_col]):
            if missing_kind(key):
                continue
            key = raw_key(key)
            if key in lookup:
                raise CleaningError("duplicate_reference_key")
            lookup[key] = value
    patch = Patch()
    for row in rows:
        if p.when and raw_key(state.frame.at[row, p.when.column]) != raw_key(p.when.equals):
            continue
        for col in columns:
            before = state.frame.at[row, col]
            if p.method == "constant":
                result = p.value
            elif p.method == "map":
                result = p.mappings.get(before, before) if isinstance(before, str) else before
            elif p.method == "clamp":
                value = number(before)
                if value is None:
                    patch.flags.append(row)
                    continue
                result = min(max(value, p.minimum), p.maximum)
            elif p.method in {"reference", "reference_review"}:
                key = raw_key(state.frame.at[row, p.lookup_column])
                if key not in lookup:
                    patch.flags.append(row)
                    continue
                if p.method == "reference_review":
                    continue
                result = lookup[key]
            elif p.method == "copy":
                result = state.frame.at[row, p.operands[0]]
            elif text_method:
                inputs = [state.frame.at[row, operand] for operand in p.operands]
                if not missing_kind(before):
                    raise CleaningError("derived_text_requires_empty_destination")
                if any((row, operand) in state.formulas for operand in p.operands) or any(
                    not isinstance(value, str) or missing_kind(value) or len(value) > 1024 for value in inputs
                ):
                    raise CleaningError("invalid_authoritative_text")
                if p.method == "join_text":
                    if any(p.separator in value for value in inputs):
                        raise CleaningError("ambiguous_text_separator")
                    result = p.separator.join(inputs)
                else:
                    parts = inputs[0].split(p.separator, p.part_count)
                    if len(parts) != p.part_count or any(not part.strip() for part in parts):
                        raise CleaningError("ambiguous_text_separator")
                    result = parts[p.part_index]
            else:
                left, right = (number(state.frame.at[row, key]) for key in p.operands)
                if left is None or right is None or p.method == "divide" and right == 0:
                    raise CleaningError("invalid_authoritative_values")
                if p.method == "multiply":
                    result = left * right
                elif p.method == "add":
                    result = left + right
                elif p.method == "subtract":
                    result = left - right
                else:
                    result = left / right
            patch.set_cell(state, row, col, result)
    return patch


class Privacy(Model):
    method: Literal["email", "phone", "partial", "redact", "pseudonym"]
    keep_last: int = Field(default=0, ge=0, le=4)


def privacy(state, rows, columns, p):
    if p.method == "pseudonym" and not state.pseudonym_key:
        raise CleaningError("trusted_pseudonym_key_required")
    patch = Patch()
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if missing_kind(value):
                continue
            text = str(value)
            if p.method == "pseudonym":
                digest = hmac.new(state.pseudonym_key, f"{col}\0{text}".encode(), sha256).hexdigest()
                result = "p_" + digest
            elif p.method == "email":
                result = "[masked]@" + text.rsplit("@", 1)[1] if "@" in text else "[redacted]"
            elif p.method in {"phone", "partial"}:
                token = "".join(char for char in text if char.isdecimal()) if p.method == "phone" else text
                result = "***" + (token[-p.keep_last:] if 0 < p.keep_last < len(token) else "")
            else:
                result = "[redacted]"
            patch.set_cell(state, row, col, result)
    return patch
