"""Declarative validation. Configurations contain data and never execute code."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, DecimalException
import operator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from pydantic_core import SchemaError, SchemaValidator, ValidationError as CoreValidationError

from ..ingestion.loader import Dataset
from ..profiling.values import date_token, interpreted_type, missing_kind, number, raw_key

Kind = Literal["required", "allowed", "range", "unique", "type", "regex",
               "compare", "product", "reference", "accuracy"]
OPERATORS = {"le": operator.le, "lt": operator.lt, "eq": operator.eq,
             "ne": operator.ne, "gt": operator.gt, "ge": operator.ge}


def compile_pattern(pattern: str) -> SchemaValidator:
    """Use Pydantic's Rust regex engine, which excludes backtracking constructs."""
    try:
        return SchemaValidator({"type": "str", "pattern": rf"\A(?:{pattern})\z", "regex_engine": "rust-regex"})
    except SchemaError:
        raise ValueError("The regular expression is invalid or uses unsupported syntax.") from None


def matches(pattern: SchemaValidator, value: object) -> bool:
    try:
        pattern.validate_python(value, strict=True)
    except CoreValidationError:
        return False
    return True


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    equals: JsonValue


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    column: str
    values: list[JsonValue] = Field(default_factory=list)
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    expected_type: Literal["integer", "decimal", "date", "datetime", "boolean", "text", "numeric"] | None = None
    pattern: str | None = Field(default=None, max_length=512)
    other_column: str | None = None
    factor_column: str | None = None
    operator: Literal["le", "lt", "eq", "ne", "gt", "ge"] = "le"
    comparison: Literal["numeric", "date", "text"] = "numeric"
    tolerance: Decimal = Field(default=Decimal("0"), ge=0)
    reference: str | None = None
    reference_column: str | None = None
    key_column: str | None = None
    reference_key: str | None = None
    when: Condition | None = None

    @model_validator(mode="after")
    def required_parameters(self):
        fields = {
            "type": ("expected_type",), "regex": ("pattern",), "compare": ("other_column",),
            "product": ("other_column", "factor_column"),
            "reference": ("reference", "reference_column"),
            "accuracy": ("reference", "reference_column", "key_column", "reference_key"),
        }
        if any(getattr(self, field) is None for field in fields.get(self.kind, ())):
            raise ValueError("A required rule parameter is missing.")
        if self.kind == "range" and (self.minimum is None and self.maximum is None or
                self.minimum is not None and self.maximum is not None and self.minimum > self.maximum):
            raise ValueError("A range needs ordered bounds.")
        if self.kind == "regex":
            compile_pattern(self.pattern)
        return self


def resolve(dataset: Dataset, reference: str) -> int:
    if reference.startswith("@") and reference[1:] in dataset.column_ids:
        return dataset.column_ids.index(reference[1:])
    matches = [i for i, header in enumerate(dataset.headers) if header == reference]
    if len(matches) != 1:
        raise ValueError("A configured column is missing or ambiguous; use its @cN identifier.")
    return matches[0]


@dataclass
class RuleResult:
    category: str
    dimension: str
    column: int
    assessed: list[int]
    failures: list[int]
    unassessed: int
    rule_index: int


def _comparable(value, kind):
    if kind == "numeric":
        return number(value)
    if kind == "text":
        return value if isinstance(value, str) else None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        parsed = date_token(value.strip())[2]
        return parsed.date() if isinstance(parsed, datetime) else parsed
    return None


def evaluate(dataset: Dataset, rules: tuple[Rule, ...], references: dict[str, Dataset]) -> list[RuleResult]:
    columns = [dataset.frame[name].tolist() for name in dataset.column_ids]
    results = []
    for index, rule in enumerate(rules, 1):
        col = resolve(dataset, rule.column)
        values = columns[col]
        condition = columns[resolve(dataset, rule.when.column)] if rule.when else None
        rows = [i for i in range(len(values)) if condition is None or
                raw_key(condition[i]) == raw_key(rule.when.equals)]
        active = [i for i in rows if rule.kind == "required" or missing_kind(values[i]) is None]
        other = columns[resolve(dataset, rule.other_column)] if rule.other_column is not None else None
        factor = columns[resolve(dataset, rule.factor_column)] if rule.factor_column is not None else None
        counts = Counter(raw_key(values[i]) for i in active) if rule.kind == "unique" else {}
        pattern = compile_pattern(rule.pattern) if rule.kind == "regex" else None
        reference_values, lookup = set(), {}
        keys = None
        if rule.kind in {"reference", "accuracy"}:
            if rule.reference not in references:
                raise ValueError("A configured reference dataset was not supplied.")
            ref = references[rule.reference]
            target = ref.frame.iloc[:, resolve(ref, rule.reference_column)].tolist()
            if rule.kind == "reference":
                reference_values = {raw_key(v) for v in target if missing_kind(v) is None}
            else:
                reference_keys = ref.frame.iloc[:, resolve(ref, rule.reference_key)].tolist()
                keys = columns[resolve(dataset, rule.key_column)]
                key_counts = Counter(raw_key(v) for v in reference_keys if missing_kind(v) is None)
                lookup = {raw_key(k): v for k, v in zip(reference_keys, target)
                          if key_counts[raw_key(k)] == 1 and missing_kind(v) is None}
        assessed, failures = [], []
        for row in active:
            value = values[row]
            kind = rule.kind
            if kind == "required":
                passed = missing_kind(value) is None
            elif kind == "allowed":
                passed = value in rule.values
            elif kind == "unique":
                passed = counts[raw_key(value)] == 1
            elif kind == "type":
                actual = interpreted_type(value)
                passed = actual == rule.expected_type or (
                    rule.expected_type == "numeric" and actual in {"integer", "decimal"})
            elif kind == "range":
                val = number(value)
                passed = val is not None and (rule.minimum is None or val >= rule.minimum) and (
                    rule.maximum is None or val <= rule.maximum)
            elif kind == "regex":
                passed = matches(pattern, value)
            elif kind == "compare":
                if missing_kind(other[row]) is not None:
                    continue
                left, right = _comparable(value, rule.comparison), _comparable(other[row], rule.comparison)
                passed = left is not None and right is not None and OPERATORS[rule.operator](left, right)
            elif kind == "product":
                if missing_kind(other[row]) is not None or missing_kind(factor[row]) is not None:
                    continue
                actual, left, right = number(value), number(other[row]), number(factor[row])
                try:
                    passed = None not in (actual, left, right) and abs(actual - left * right) <= rule.tolerance
                except DecimalException:
                    passed = False
            elif kind == "reference":
                passed = raw_key(value) in reference_values
            else:
                key = raw_key(keys[row])
                if key not in lookup:
                    continue
                passed = raw_key(value) == raw_key(lookup[key])
            assessed.append(row)
            if not passed:
                failures.append(row)
        dimension = {"required": "completeness", "unique": "uniqueness", "compare": "consistency",
                     "product": "consistency", "reference": "integrity", "accuracy": "accuracy"}.get(
                         rule.kind, "validity")
        results.append(RuleResult(f"rule_{rule.kind}", dimension, col, assessed, failures,
                                  len(rows) - len(assessed), index))
    return results
