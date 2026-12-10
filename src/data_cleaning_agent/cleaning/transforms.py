"""Deterministic cell transformations and context-dependent imputation."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_EVEN
import re
from statistics import median
import unicodedata
from typing import Literal

from pydantic import Field, model_validator

from ..profiling.values import identifier_lexeme, missing_kind, number, raw_key
from .models import Model, Scalar
from .state import CleaningError, Patch


class Text(Model):
    trim: bool = True
    collapse_spaces: bool = False
    normalize_nbsp: bool = False
    unicode_form: Literal["NFC", "NFD"] | None = None
    case: Literal["upper", "lower", "title", "casefold"] | None = None
    remove_characters: tuple[str, ...] = ()
    replacements: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def safe_selectors(self):
        if any(len(char) != 1 for char in self.remove_characters) or "" in self.replacements:
            raise ValueError("Use explicit characters and nonempty replacement keys.")
        return self


def text(state, rows, columns, p):
    patch = Patch()
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if not isinstance(value, str):
                continue
            result = unicodedata.normalize(p.unicode_form, value) if p.unicode_form else value
            if p.normalize_nbsp:
                result = result.replace("\u00a0", " ").replace("\u202f", " ")
            if p.remove_characters:
                result = result.translate(dict.fromkeys(map(ord, p.remove_characters)))
            if p.collapse_spaces:
                result = re.sub(r"[ \t]{2,}", " ", result)
            if p.trim:
                result = result.strip()
            if p.case:
                result = {"upper": str.upper, "lower": str.lower, "title": str.title, "casefold": str.casefold}[p.case](result)
            # Explicit replacements are applied to the same input without cascading.
            if p.replacements:
                keys = sorted(p.replacements, key=lambda key: (-len(key), key))
                result = re.sub("|".join(map(re.escape, keys)), lambda match: p.replacements[match[0]], result)
            patch.set_cell(state, row, col, result)
    return patch


class Marker(Model):
    markers: tuple[str, ...] = Field(min_length=1, max_length=100)


def markers(state, rows, columns, p):
    patch = Patch()
    selected = {marker.strip().casefold() for marker in p.markers}
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if isinstance(value, str) and value.strip().casefold() in selected:
                patch.set_cell(state, row, col, None)
    return patch


class Match(Model):
    column: str
    equals: Scalar


class Imputation(Model):
    method: Literal["mean", "median", "mode", "constant", "forward", "backward"]
    value: Scalar = None
    groups: tuple[str, ...] = ()
    order_by: str | None = None
    order_type: Literal["numeric", "iso_date", "text"] = "numeric"
    when: Match | None = None
    context: str = Field(min_length=1, max_length=512, repr=False)

    @model_validator(mode="after")
    def require_context(self):
        if self.method in {"forward", "backward"} and not self.order_by:
            raise ValueError("Directional fill requires an ordering column.")
        if self.method == "constant" and missing_kind(self.value) is not None:
            raise ValueError("Constant imputation requires a nonmissing value.")
        return self


def _order(value, kind):
    if kind == "numeric":
        result = number(value)
        if result is None:
            raise CleaningError("missing_or_invalid_fill_order")
        return result
    if kind == "iso_date":
        try:
            parsed = value if isinstance(value, (date, datetime)) else datetime.fromisoformat(value)
            return parsed.isoformat()
        except (TypeError, ValueError):
            raise CleaningError("missing_or_invalid_fill_order") from None
    if not isinstance(value, str) or not value.strip():
        raise CleaningError("missing_or_invalid_fill_order")
    return value


def impute(state, rows, columns, p):
    patch = Patch()
    read = (*p.groups, *((p.order_by,) if p.order_by else ()), *((p.when.column,) if p.when else ()))
    if not set(read).issubset(state.frame.columns):
        raise CleaningError("unknown_context_column")
    if set(columns).intersection((*p.groups, p.order_by)):
        raise CleaningError("target_is_group_or_order_column")
    if p.when:
        rows = tuple(row for row in rows if raw_key(state.frame.at[row, p.when.column]) == raw_key(p.when.equals))
    selected = set(rows)
    groups = defaultdict(list)
    for row, values in zip(state.frame.index, state.frame.loc[:, list(p.groups)].itertuples(index=False, name=None)) if p.groups else (
        (row, ()) for row in state.frame.index
    ):
        if all(missing_kind(value) is None for value in values):
            groups[tuple(map(raw_key, values))].append(row)
    for members in groups.values():
        targets = selected.intersection(members)
        if not targets:
            continue
        if p.method in {"forward", "backward"}:
            ordered = [(_order(state.frame.at[row, p.order_by], p.order_type), row) for row in members]
            if len({key for key, _ in ordered}) != len(ordered):
                raise CleaningError("ambiguous_fill_order")
            members = [row for _, row in sorted(ordered, reverse=p.method == "backward")]
        for col in columns:
            if p.method in {"forward", "backward"}:
                donor = None
                for row in members:
                    val = state.frame.at[row, col]
                    if missing_kind(val) is None:
                        donor = val
                    elif row in targets and donor is not None:
                        patch.set_cell(state, row, col, donor)
                continue
            observed = [state.frame.at[row, col] for row in members]
            observed = [val for val in observed if missing_kind(val) is None]
            replacement = p.value
            if p.method == "mode":
                counts = Counter(map(raw_key, observed)).most_common(2)
                if counts and len(counts) == 2 and counts[0][1] == counts[1][1]:
                    raise CleaningError("ambiguous_mode")
                replacement = next((v for v in observed if raw_key(v) == counts[0][0]), None) if counts else None
            elif p.method in {"mean", "median"}:
                numeric = [number(val) for val in observed]
                if any(val is None for val in numeric):
                    raise CleaningError("invalid_numeric_donor")
                replacement = (sum(numeric) / len(numeric) if p.method == "mean" else median(numeric)) if numeric else None
            for row in members:
                if row in targets and missing_kind(state.frame.at[row, col]) is not None:
                    if replacement is None:
                        patch.flags.append(row)
                    else:
                        patch.set_cell(state, row, col, replacement)
    return patch


class Numeric(Model):
    decimal_separator: Literal[".", ","] = "."
    thousands_separator: Literal[",", ".", " ", "'", "\u00a0", "\u202f"] | None = None
    output: Literal["decimal", "integer"] = "decimal"
    places: int | None = Field(default=None, ge=0, le=12)
    abbreviations: bool = False
    percentage: Literal["reject", "fraction", "points"] = "reject"
    currency_symbols: tuple[str, ...] = ()
    currency_column: str | None = None
    invalid: Literal["flag", "fail"] = "flag"
    flags_only: bool = False

    @model_validator(mode="after")
    def separators(self):
        if self.thousands_separator == self.decimal_separator or any(not x.strip() for x in self.currency_symbols):
            raise ValueError("Separators must be distinct and currency markers must be explicit.")
        if self.output == "integer" and self.places not in (None, 0):
            raise ValueError("Integer conversion accepts zero decimal places only.")
        return self


def _numeric_value(raw, p):
    if not isinstance(raw, str):
        return number(raw), None
    value = raw.strip()
    currency = None
    for marker in sorted(p.currency_symbols, key=lambda text: (-len(text), text)):
        if value.startswith(marker) or value.endswith(marker):
            currency = marker
            value = (value[len(marker):] if value.startswith(marker) else value[:-len(marker)]).strip()
            break
    factor = Decimal(1)
    if value.endswith("%") and p.percentage != "reject":
        value = value[:-1].strip()
        factor = Decimal(".01") if p.percentage == "fraction" else factor
    if p.abbreviations and value[-1:].upper() in {"K", "M", "B"}:
        factor *= {"K": 1000, "M": 1000000, "B": 1000000000}[value[-1].upper()]
        value = value[:-1].strip()
    sep = re.escape(p.decimal_separator)
    grouping = re.escape(p.thousands_separator) if p.thousands_separator else None
    integer = rf"(?:[0-9]+|[0-9]{{1,3}}(?:{grouping}[0-9]{{3}})+)" if grouping else r"[0-9]+"
    if len(value) > 100 or not re.fullmatch(rf"[+-]?(?:{integer}(?:{sep}[0-9]+)?|{sep}[0-9]+)", value):
        return None, currency
    if identifier_lexeme(value):
        return None, currency
    if p.thousands_separator:
        value = value.replace(p.thousands_separator, "")
    return Decimal(value.replace(p.decimal_separator, ".")) * factor, currency


def numeric(state, rows, columns, p):
    if p.currency_column and (p.currency_column not in state.frame.columns or p.currency_column in columns or len(columns) != 1):
        raise CleaningError("invalid_currency_destination")
    patch = Patch()
    for col in columns:
        for row in rows:
            raw = state.frame.at[row, col]
            if missing_kind(raw):
                continue
            value, currency = _numeric_value(raw, p)
            if value is not None and p.places is not None:
                value = value.quantize(Decimal(1).scaleb(-p.places), rounding=ROUND_HALF_EVEN)
            if value is None or p.output == "integer" and value != value.to_integral_value():
                if p.invalid == "fail":
                    raise CleaningError("invalid_numeric_value")
                patch.flags.append(row)
                continue
            if p.flags_only:
                continue
            if currency and p.currency_column:
                existing = state.frame.at[row, p.currency_column]
                if not missing_kind(existing) and existing != currency:
                    raise CleaningError("currency_destination_conflict")
                patch.set_cell(state, row, p.currency_column, currency)
            patch.set_cell(state, row, col, int(value) if p.output == "integer" else value)
    return patch


class DateFormat(Model):
    formats: tuple[str, ...] = Field(min_length=1, max_length=8)
    output: Literal["date", "datetime", "utc"] = "date"
    invalid: Literal["flag", "fail"] = "flag"
    flags_only: bool = False
    date_midnight: bool = False

    @model_validator(mode="after")
    def require_calendar_components(self):
        for fmt in self.formats:
            directives = set(re.findall(r"%([A-Za-z])", fmt.replace("%%", "")))
            if "Y" not in directives or not ("j" in directives or (
                "d" in directives and directives.intersection({"m", "b", "B"})
            )):
                raise ValueError("Date formats must specify a four-digit year and a complete calendar day.")
            if self.output != "date" and not self.date_midnight and (
                "M" not in directives or not directives.intersection({"H", "I"})
            ):
                raise ValueError("Datetime output requires an explicit time or a confirmed midnight policy.")
        return self


def dates(state, rows, columns, p):
    patch = Patch()
    for col in columns:
        for row in rows:
            value = state.frame.at[row, col]
            if missing_kind(value):
                continue
            candidates = {}
            if isinstance(value, date) and (
                isinstance(value, datetime) or p.output == "date" or p.date_midnight
            ):
                parsed = value if isinstance(value, datetime) else datetime.combine(value, datetime.min.time())
                candidates[parsed.isoformat()] = parsed
            elif isinstance(value, str):
                for fmt in p.formats:
                    try:
                        parsed = datetime.strptime(value, fmt)
                        candidates[parsed.isoformat()] = parsed
                    except ValueError:
                        continue
            if len(candidates) != 1 or p.output == "utc" and next(iter(candidates.values())).tzinfo is None:
                if p.invalid == "fail":
                    raise CleaningError("invalid_or_ambiguous_date")
                patch.flags.append(row)
                continue
            parsed = next(iter(candidates.values()))
            if p.output == "utc":
                parsed = parsed.astimezone(timezone.utc)
            if not p.flags_only:
                patch.set_cell(state, row, col, parsed.date().isoformat() if p.output == "date" else parsed.isoformat())
    return patch


class Boolean(Model):
    true_values: tuple[str, ...] = ("true", "yes")
    false_values: tuple[str, ...] = ("false", "no")

    @model_validator(mode="after")
    def disjoint(self):
        if {v.strip().casefold() for v in self.true_values} & {v.strip().casefold() for v in self.false_values}:
            raise ValueError("Boolean mappings must be disjoint.")
        return self


def boolean(state, rows, columns, p):
    patch = Patch()
    lookup = {value.strip().casefold(): label for label, options in ((True, p.true_values), (False, p.false_values))
              for value in options}
    for col in columns:
        for row in rows:
            before = state.frame.at[row, col]
            if missing_kind(before) or isinstance(before, bool):
                continue
            key = str(before).strip().casefold()
            if key in lookup:
                patch.set_cell(state, row, col, lookup[key])
            else:
                patch.flags.append(row)
    return patch
