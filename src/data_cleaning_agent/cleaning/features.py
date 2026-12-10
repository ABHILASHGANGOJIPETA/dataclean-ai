"""Explicit, locally configured derivations using a fixed set of expressions."""
from datetime import date, datetime
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field, model_validator

from ..profiling.values import missing_kind, number, raw_key
from ..validation.rules import compile_pattern, matches
from .models import Model, Scalar
from .state import CleaningError, Patch


FEATURE_REQUEST = "operator-feature"


class Feature(Model):
    output: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9 _-]*$")
    method: Literal["missing_indicator", "equals", "join", "extract", "date_part", "add", "subtract", "multiply", "divide"]
    sources: tuple[str, ...] = Field(min_length=1, max_length=2)
    separator: str = Field(default="|", min_length=1, max_length=16, repr=False)
    part: int = Field(default=0, ge=0, le=15)
    parts: int = Field(default=2, ge=2, le=16)
    pattern: str | None = Field(default=None, max_length=128, repr=False)
    component: Literal["year", "month", "day"] = "year"
    equals: Scalar = Field(default=None, repr=False)
    if_true: Scalar = Field(default=True, repr=False)
    if_false: Scalar = Field(default=False, repr=False)

    @model_validator(mode="after")
    def method_parameters(self):
        required = 2 if self.method in {"join", "add", "subtract", "multiply", "divide"} else 1
        if len(set(self.sources)) != required or len(self.sources) != required:
            raise ValueError("Use the required number of distinct sources.")
        if self.method == "extract":
            if self.part >= self.parts or not self.pattern:
                raise ValueError("Extraction needs a valid part index and pattern.")
            compile_pattern(self.pattern)
        if self.method == "equals" and "equals" not in self.model_fields_set:
            raise ValueError("Conditional derivation requires an explicit comparison value.")
        return self


def derive(state, rows, columns, p):
    if columns != p.sources or not set(p.sources) <= set(state.frame.columns):
        raise CleaningError("invalid_feature_sources")
    if any(isinstance(value, str) and value.strip().casefold() == p.output.casefold() for value in state.headers.values()):
        raise CleaningError("feature_output_already_exists")
    digest = sha256(p.output.casefold().encode()).hexdigest()
    identifier = f"c{100000 + int(digest[:12], 16) % 900000}"
    if identifier in state.headers:
        raise CleaningError("feature_output_already_exists")
    validator = compile_pattern(p.pattern) if p.method == "extract" else None
    values = {}
    for row in rows:
        cells = [state.frame.at[row, key] for key in p.sources]
        value = cells[0]
        if any((row, key) in state.formulas for key in p.sources):
            raise CleaningError("formula_feature_source")
        if p.method == "missing_indicator":
            result = missing_kind(value) is not None
        elif any(missing_kind(cell) for cell in cells):
            continue
        elif p.method == "equals":
            result = p.if_true if raw_key(value) == raw_key(p.equals) else p.if_false
        elif p.method == "date_part":
            if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                try:
                    value = date.fromisoformat(value)
                except ValueError:
                    raise CleaningError("invalid_feature_date") from None
            if not isinstance(value, (date, datetime)):
                raise CleaningError("invalid_feature_date")
            result = getattr(value, p.component)
        elif p.method in {"join", "extract"}:
            if any(not isinstance(cell, str) or len(cell) > 512 for cell in cells):
                raise CleaningError("invalid_feature_text")
            if p.method == "join":
                if any(p.separator in cell for cell in cells):
                    raise CleaningError("ambiguous_feature_separator")
                result = p.separator.join(cells)
            else:
                parts = value.split(p.separator, p.parts)
                if len(parts) != p.parts or not matches(validator, parts[p.part]):
                    raise CleaningError("invalid_feature_pattern")
                result = parts[p.part]
        else:
            left, right = map(number, cells)
            if left is None or right is None or p.method == "divide" and right == 0:
                raise CleaningError("invalid_feature_arithmetic")
            if p.method == "add":
                result = left + right
            elif p.method == "subtract":
                result = left - right
            elif p.method == "multiply":
                result = left * right
            else:
                result = left / right
        values[row] = result
    if not values:
        raise CleaningError("no_feature_values")
    return Patch(add_columns={identifier: (p.output, values)})
