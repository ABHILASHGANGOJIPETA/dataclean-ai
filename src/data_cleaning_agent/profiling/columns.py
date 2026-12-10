"""Column-level semantic, formatting, text and categorical checks."""
from collections import Counter, defaultdict
from datetime import date, datetime
import re
import unicodedata

from ..reporting.profile_report import ColumnProfile
from ..validation.rules import compile_pattern, matches
from .duplicates import fuzzy_pairs
from .statistics import numeric_profile
from .values import (
    CURRENCY, EMAIL, NUM_ABBREVIATION, POSTAL, SEPARATED, UNIT, date_token,
    identifier_lexeme, interpreted_type, name_like, normalized, phone_like, raw_key,
)


def header_hint(header):
    if not isinstance(header, str):
        return ""
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", header).casefold().replace("_", " ").replace("-", " ")


def _semantic(header, texts, inferred, distinct, override):
    hint = header_hint(header)
    hints = (
        ("email", r"\be\s?mail\b"), ("phone", r"\b(phone|mobile|telephone)\b"),
        ("postal_code", r"\b(postal|postcode|zip)\b"), ("name", r"\bname\b"),
        ("identifier", r"\b(id|identifier|sku|uuid)\b"), ("currency", r"\bcurrency\b"),
        ("date", r"\b(date|datetime|timestamp)\b"),
    )
    if override:
        return override, 1.0
    if not texts:
        for semantic, pattern in hints:
            if re.search(pattern, hint):
                return semantic, 0.55
        return None, None
    for semantic, pattern in hints:
        if re.search(pattern, hint):
            return semantic, 0.75
    if inferred in {"date", "datetime"}:
        return "date", 0.75
    sample = texts[:500]
    detectors = (
        ("email", lambda value: EMAIL.fullmatch(value.strip()) is not None),
        ("phone", lambda value: any(char in value for char in "+ ()-") and phone_like(value.strip())),
        ("currency", lambda value: CURRENCY.fullmatch(value.strip()) is not None),
        ("name", name_like),
    )
    for semantic, detector in detectors:
        ratio = sum(map(detector, sample)) / len(sample)
        if ratio >= (0.9 if semantic == "name" else 0.7):
            return semantic, round(ratio * (0.8 if semantic == "name" else 1), 3)
    leading = sum(identifier_lexeme(text.strip()) for text in sample) / len(sample)
    if leading >= 0.75 and distinct >= len(texts) * 0.8:
        return "identifier", round(leading * 0.85, 3)
    if inferred in {"date", "datetime"}:
        return "date", 0.85
    return None, None


def _text_issues(text_by_row, emit, special_pattern):
    found = defaultdict(list)
    for row, text in text_by_row.items():
        if text != text.strip():
            found["outer_whitespace"].append(row)
        if re.search(r"\s{2,}", text.strip()):
            found["internal_whitespace"].append(row)
        if "\u00a0" in text or "\u202f" in text:
            found["nbsp"].append(row)
        if any(char in text for char in "\u200b\u200c\u200d\u2060\ufeff"):
            found["zero_width"].append(row)
        if any(unicodedata.category(char) == "Cf" or
               (unicodedata.category(char) == "Cc" and char not in "\t\r\n") for char in text):
            found["invisible_unicode"].append(row)
        if not unicodedata.is_normalized("NFC", text):
            found["unicode_normalization"].append(row)
        if "\ufffd" in text or (special_pattern is not None and matches(special_pattern, text)):
            found["unexpected_character"].append(row)
    for category, rows in found.items():
        emit(category, rows, confidence=0.9 if category not in {"zero_width", "invisible_unicode"} else 0.75)


def _formats(values, text_by_row, semantic, numeric_column, emit):
    styles = defaultdict(lambda: defaultdict(list))
    findings = defaultdict(list)
    for row, text in text_by_row.items():
        value = text.strip()
        if semantic == "date":
            style, issue, _ = date_token(value)
            if style:
                styles["date_formats"][style].append(row)
            if issue:
                findings[issue].append(row)
            elif not style:
                findings["unrecognized_date_format"].append(row)
        if semantic == "email" and not EMAIL.fullmatch(value):
            findings["invalid_email"].append(row)
        if semantic == "phone" and not phone_like(value):
            findings["potential_invalid_phone"].append(row)
        if semantic == "postal_code" and not POSTAL.fullmatch(value):
            findings["potential_invalid_postal_code"].append(row)
        currency = CURRENCY.fullmatch(value)
        percent = value.endswith("%") and SEPARATED.fullmatch(value[:-1].strip()) or (
            value.endswith("%") and re.fullmatch(r"[+-]?\d+", value[:-1].strip()))
        if currency:
            marker = (currency["prefix"] or currency["suffix"]).upper()
            styles["currency_formats"][(marker, bool(currency["prefix"]))].append(row)
        elif semantic == "currency":
            styles["currency_formats"]["without_marker"].append(row)
        if percent:
            styles["percentage_formats"]["spaced" if value[-2:-1].isspace() else "compact"].append(row)
        elif numeric_column and interpreted_type(value) in {"integer", "decimal"}:
            styles["percentage_formats"]["plain"].append(row)
        if numeric_column or currency or percent or semantic == "currency":
            token = value
            if currency:
                marker = currency["prefix"] or currency["suffix"]
                token = (token[len(marker):] if currency["prefix"] else token[:-len(marker)]).strip()
            if percent:
                token = token[:-1].strip()
            if SEPARATED.fullmatch(token):
                separators = tuple(re.findall(r"[., '\u00a0\u202f]", token))
                styles["separator_formats"][separators].append(row)
                if separators in {(",",), (".",)} and len(re.split(r"[.,]", token)[-1]) == 3:
                    findings["ambiguous_numeric_separator"].append(row)
            if NUM_ABBREVIATION.fullmatch(value):
                findings["numeric_abbreviation"].append(row)
            elif numeric_column and interpreted_type(value) == "text" and not (
                SEPARATED.fullmatch(value) or currency or percent or UNIT.fullmatch(value)
            ):
                findings["invalid_numeric_representation"].append(row)
        unit = UNIT.fullmatch(value)
        if unit and not (currency or NUM_ABBREVIATION.fullmatch(value)):
            styles["measurement_units"][unit[2]].append(row)
    if semantic == "date":
        for row, value in values.items():
            if isinstance(value, date):
                styles["date_formats"]["typed_datetime" if isinstance(value, datetime) else "typed_date"].append(row)
    # Compare percentages with plain numeric values only when a percentage appears.
    for category, buckets in styles.items():
        if category == "percentage_formats" and not buckets.keys() - {"plain"}:
            continue
        if len(buckets) > 1:
            emit(category, (row for rows in buckets.values() for row in rows),
                 evidence={"format_counts": sorted(map(len, buckets.values()), reverse=True)},
                 confidence=0.7)
    for category, rows in findings.items():
        emit(category, rows, confidence=0.75 if category.startswith(("potential", "ambiguous", "unrecognized")) else 0.9)


def _category_checks(values, config, allowed, emit):
    variants = defaultdict(list)
    exact = defaultdict(list)
    for row, value in values.items():
        if isinstance(value, str):
            variants[normalized(value)].append(row)
            exact[value].append(row)
    if allowed is not None:
        approved = set(allowed)
        emit("category_unexpected", (i for i, value in values.items() if value not in approved), severity="high")
    if len(exact) < 2 or len(exact) > config.max_category_values:
        return
    tags = {value: f"v{i}" for i, value in enumerate(exact, 1)}
    for value, rows in variants.items():
        spellings = sorted({values[row] for row in rows})
        if len(spellings) > 1:
            emit("category_representation", rows,
                 evidence={"variants": [tags[variant] for variant in spellings],
                           "suggested_target": tags[max(spellings, key=lambda variant: len(exact[variant]))]},
                 confidence=0.9)
            stripped = {variant.strip() for variant in spellings}
            if len({variant.casefold() for variant in stripped}) < len(stripped):
                emit("capitalization_variants", rows, confidence=0.9)
    rarity = [row for rows in exact.values() if len(rows) / len(values) <= config.rare_threshold for row in rows]
    emit("rare_category", rarity, confidence=0.65, severity="info")
    pairs, _, limited = fuzzy_pairs(
        variants, threshold=config.category_similarity_threshold,
        budget=2000, bucket_size=config.max_category_values, max_matches=30,
    )
    for left, right, score in pairs:
        target = max((left, right), key=lambda key: len(variants[key]))
        emit("category_spelling_candidate", variants[left] + variants[right],
             evidence={"similarity": score, "variants": [tags[values[variants[key][0]]] for key in (left, right)],
                       "suggested_target": tags[values[variants[target][0]]]},
             confidence=score / 100)
    for token, rows in exact.items():
        if not (2 <= len(token) <= 5 and token.isalpha() and token.isupper()):
            continue
        for expanded, expanded_rows in exact.items():
            words = expanded.split()
            if len(words) > 1 and "".join(word[0] for word in words).casefold() == token.casefold():
                emit("abbreviation_variants", rows + expanded_rows,
                     evidence={"variants": [tags[token], tags[expanded]], "suggested_target": tags[expanded]},
                     confidence=0.75)
    return limited


def profile_column(index, dataset, values, missing_count, candidate_count, config, override, allowed,
                   special, sensitive_patterns, emit):
    count = len(values)
    distinct = Counter(raw_key(value) for value in values.values())
    types = Counter(interpreted_type(value) for value in values.values())
    inferred = types.most_common(1)[0][0] if types else "empty"
    numeric_count = types["integer"] + types["decimal"]
    confidence = types[inferred] / count if count else 0
    if count and numeric_count == count and types["decimal"]:
        inferred, confidence = "decimal", 1.0
    texts = {row: value for row, value in values.items() if isinstance(value, str)}
    lexical = list(texts.values())
    semantic, semantic_confidence = _semantic(dataset.headers[index], lexical, inferred, len(distinct), override)
    if semantic == "identifier":
        inferred = "identifier"
    elif inferred == "text" and (len(distinct) <= config.max_category_values and
            len(distinct) <= max(2, count * 0.25) or semantic == "category" or allowed is not None):
        inferred = "categorical"
    elif inferred == "text":
        inferred = "free_text"
    if count and len(types) > 1 and numeric_count != count:
        emit("mixed_data_types", values, evidence={"type_counts": dict(types)}, confidence=0.9)
    if semantic != "identifier":
        emit("numeric_stored_as_text", (row for row, value in texts.items()
              if interpreted_type(value) in {"integer", "decimal"}), severity="info")
    _text_issues(texts, emit, special)
    numeric_column = semantic == "numeric" or bool(count and numeric_count / count >= 0.65 and semantic not in {
        "identifier", "phone", "postal_code", "email"})
    _formats(values, texts, semantic, numeric_column, emit)
    distribution = sorted(distinct.values(), reverse=True)
    if count and len(distinct) == 1 and count >= 2:
        emit("constant_column", values, severity="info")
    elif count >= 10 and distribution[0] / count >= config.near_constant_threshold:
        emit("near_constant_column", values, evidence={"dominant_fraction": distribution[0] / count}, severity="info")
    if count >= 50 and len(distinct) / count >= 0.9:
        emit("high_cardinality", values, evidence={"distinct": len(distinct)}, severity="info")
    if count == dataset.metadata.rows and len(distinct) == count and (
        semantic == "identifier" or count >= 5 and inferred == "integer"
    ):
        emit("primary_key_candidate", (), evidence={"distinct": count}, severity="info", confidence=0.75)
    limited = False
    if inferred == "categorical" or allowed is not None:
        limited = _category_checks(values, config, allowed, emit)
    detected = {semantic} if semantic in {"name", "email", "phone"} else set()
    # Values are never displayed, even when heuristic classification misses a sensitive column.
    if any(EMAIL.fullmatch(value.strip()) for value in lexical):
        detected.add("email")
    if any(value.strip().startswith("+") and phone_like(value.strip()) for value in lexical):
        detected.add("phone")
    for kind, pattern in sensitive_patterns.items():
        if any(matches(pattern, str(value)) for value in values.values()):
            detected.add(kind)
    if detected:
        emit("sensitive_column", (), evidence={"candidate_types": sorted(detected)}, confidence=0.75, severity="info")
    summary, iqr, z, points = ({}, [], [], {})
    if numeric_column or numeric_count >= 4 and semantic not in {"identifier", "phone", "postal_code"}:
        summary, iqr, z, points = numeric_profile(values, config.iqr_multiplier, config.z_threshold)
    if abs(summary.get("skewness", 0)) >= 1 and len(points) >= 8:
        emit("skewed_distribution", (), confidence=0.7, severity="info")
    emit("iqr_outlier", iqr, confidence=0.7)
    emit("z_score_outlier", z, confidence=0.7)
    profile = ColumnProfile(
        column_id=dataset.column_ids[index], header_preview="[masked]" if dataset.headers[index] is not None else "[empty]",
        inferred_type=inferred, type_confidence=round(confidence, 3), semantic_type=semantic,
        semantic_confidence=semantic_confidence, sensitive=bool(detected), missing_count=missing_count,
        missing_percent=round(100 * missing_count / dataset.metadata.rows, 4), candidate_missing_count=candidate_count,
        distinct_count=len(distinct), type_counts=dict(types), top_frequencies=distribution[:10],
        statistics={} if detected else summary,
    )
    return profile, {} if detected else points, bool(limited)
