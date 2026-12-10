"""Conservative, locale-neutral interpretation of source values."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re
import unicodedata

from pandas import isna

EMAIL = re.compile(r"(?=.{1,254}$)[A-Z0-9!#$%&'*+\-/=?^_\x60{|}~]+(?:\.[A-Z0-9!#$%&'*+\-/=?^_\x60{|}~]+)*@[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?(?:\.[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?)+", re.I | re.ASCII)
PHONE = re.compile(r"\+?[\d ()\-.]+")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
SEPARATED = re.compile(r"[+-]?\d+(?:[., '\u00a0\u202f]\d+){1,6}")
DATE_PARTS = re.compile(r"(\d{1,4})([-/.])(\d{1,2})\2(\d{1,4})")
DATETIME_SHAPE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}.*")
CURRENCY = re.compile(r"(?:(?P<prefix>[$€£¥₹]|USD|EUR|GBP|JPY|INR|CAD|AUD)\s*[+-]?\d[\d., ]*|[+-]?\d[\d., ]*\s*(?P<suffix>[$€£¥₹]|USD|EUR|GBP|JPY|INR|CAD|AUD))", re.I)
UNIT = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*([a-zA-Zµμ°]+)")
NUM_ABBREVIATION = re.compile(r"[+-]?\d+(?:[.,]\d+)?\s*[KkMmBb]")
POSTAL = re.compile(r"[A-Z0-9][A-Z0-9 -]{1,10}[A-Z0-9]", re.I)


def missing_kind(value: object) -> str | None:
    if isinstance(value, str):
        if not value:
            return "empty_string"
        if not value.strip():
            return "whitespace_only"
        return None
    return "null_value" if isna(value) else None


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def raw_key(value: object) -> tuple:
    return (type(value).__name__, None if not isinstance(value, str) and isna(value) else value)


def number(value: object) -> Decimal | None:
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        text = str(value)
    elif isinstance(value, str) and NUMBER.fullmatch(value.strip()):
        text = value.strip()
    else:
        return None
    try:
        numeric = Decimal(text)
        return numeric if numeric.is_finite() else None
    except InvalidOperation:
        return None


def identifier_lexeme(text: str) -> bool:
    return len(text) > 1 and text[0] == "0" and text.isascii() and text.isdigit()


def phone_like(text: str) -> bool:
    if not PHONE.fullmatch(text) or not 7 <= sum(char.isdecimal() for char in text) <= 15:
        return False
    if text.count("(") != text.count(")") or text.count("(") > 1:
        return False
    if "(" in text and text.index("(") > text.index(")"):
        return False
    return True


def name_like(text: str) -> bool:
    parts = text.split()
    return 2 <= len(parts) <= 5 and all(
        any(ch.isalpha() for ch in part)
        and all(ch.isalpha() or unicodedata.category(ch).startswith("M") or ch in "’'-" for ch in part)
        for part in parts
    )


@lru_cache(maxsize=8192)
def date_token(text: str) -> tuple[str | None, str | None, date | datetime | None]:
    """Return a format label, a candidate issue, and an unambiguous value."""
    if DATETIME_SHAPE.fullmatch(text):
        try:
            return "iso_datetime", None, datetime.fromisoformat(text)
        except ValueError:
            return "iso_datetime", "invalid_date", None
    match = DATE_PARTS.fullmatch(text)
    if not match:
        return None, None, None
    left, delimiter, middle, right = match.groups()
    if len(left) == 4 and len(right) <= 2:
        try:
            return f"ymd:{delimiter}", None, date(int(left), int(middle), int(right))
        except ValueError:
            return f"ymd:{delimiter}", "invalid_date", None
    if len(right) != 4 or len(left) > 2:
        return None, None, None
    options = []
    for label, month, day in (("mdy", left, middle), ("dmy", middle, left)):
        try:
            options.append((label, date(int(right), int(month), int(day))))
        except ValueError:
            continue
    if not options:
        return f"year_last:{delimiter}", "invalid_date", None
    if len(options) == 2 and options[0][1] != options[1][1]:
        return f"year_last:{delimiter}", "ambiguous_date", None
    label, value = options[0]
    if len(options) == 2:
        return f"year_last:{delimiter}", None, value
    return f"{label}:{delimiter}", None, value


def sequential_index_artifact(header, values) -> bool:
    if not isinstance(header, str) or not re.fullmatch(r"(?:unnamed:\s*[0-9]+|index)", header.strip(), re.I):
        return False
    ordinal = tuple(str(value) for value in values)
    if len(ordinal) < 3 or ordinal[0] not in {"0", "1"}:
        return False
    start = int(ordinal[0])
    return all(value == str(start + index) for index, value in enumerate(ordinal))


def interpreted_type(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, datetime):
        return "datetime"
    if isinstance(value, date):
        return "date"
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.casefold() in {"true", "false"}:
            return "boolean"
        if identifier_lexeme(stripped):
            return "text"
        if "-" in stripped or "/" in stripped or "." in stripped:
            _, issue, parsed = date_token(stripped)
            if issue is None and parsed is not None:
                return "datetime" if isinstance(parsed, datetime) else "date"
    numeric = number(value)
    if numeric is not None:
        if isinstance(value, str) and "." in value or isinstance(value, (float, Decimal)):
            return "decimal"
        return "integer"
    return "text"
