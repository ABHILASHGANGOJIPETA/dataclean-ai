"""Translate findings into proposed future tool operations."""
from ..reporting.profile_report import Issue, Recommendation


def recommend(issue: Issue) -> Recommendation:
    category = issue.category
    if category in {"null_value", "empty_string", "whitespace_only", "hidden_missing_candidate",
                    "empty_row", "empty_column", "rule_required", "missing_pattern"}:
        operation, alternative, risk = "review_missing_value_policy", "retain_missing", "high"
        rationale = "Confirm whether the value is missing in context before considering imputation."
        validation = "Recheck required fields, missingness patterns, and retained row counts."
    elif "duplicate" in category or category in {"conflicting_identifier", "fuzzy_entity_match", "rule_unique"}:
        operation, alternative, risk = "review_duplicate_candidates", "retain_distinct_records", "high"
        rationale = "Check whether similar rows refer to the same entity and whether their attributes conflict."
        validation = "Recheck stable identifiers, record counts, and conflict resolution."
    elif category.startswith("category_") or category in {"capitalization_variants", "abbreviation_variants"}:
        operation, alternative, risk = "map_reviewed_categories", "retain_original_categories", "high"
        rationale = "Review the proposed variants against an approved vocabulary to avoid combining distinct categories."
        validation = "Recheck allowed categories and the frequency of each mapped value."
    elif category in {"outer_whitespace", "internal_whitespace", "nbsp", "unicode_normalization",
                      "invisible_unicode", "zero_width"}:
        operation, alternative, risk = "normalize_reviewed_text", "retain_original_text", "medium"
        rationale = "Confirm that the formatting differences are incidental. Some Unicode characters carry meaning."
        validation = "Recheck formatting, multilingual meaning, and uniqueness."
    elif "outlier" in category or category in {"skewed_distribution", "rare_category"}:
        operation, alternative, risk = "review_statistical_candidate", "retain_observed_value", "high"
        rationale = "A value can be statistically unusual and still be accurate."
        validation = "Compare source observations and rerun distribution checks."
    elif category == "sensitive_column":
        operation, alternative, risk = "review_sensitive_data_handling", "restrict_access", "high"
        rationale = "Review the inferred sensitivity before sharing or retaining derived data."
        validation = "Verify masking and access controls on derived reports."
    elif category in {"duplicate_header", "empty_header", "header_convention", "redundant_column", "sequential_index_candidate",
                      "missing_expected_column", "unexpected_column", "high_cardinality",
                      "constant_column", "near_constant_column", "formula_cell", "primary_key_candidate"}:
        operation, alternative, risk = "review_schema_structure", "retain_original_structure", "high"
        rationale = "Check the source schema and downstream consumers before changing the dataset structure."
        validation = "Recheck column IDs, schema, and downstream mappings."
    elif category.startswith("rule_"):
        operation, alternative, risk = "review_rule_violation", "review_rule_configuration", "high"
        rationale = "Confirm that the configured rule applies to this record before proposing a change."
        validation = "Run the configured rule again and verify dependent fields."
    else:
        operation, alternative, risk = "standardize_reviewed_format", "retain_original_format", "high"
        rationale = "Resolve type, locale, or format ambiguity before attempting to standardize values."
        validation = "Recheck type and format under an explicitly approved interpretation."
    return Recommendation(
        issue_id=issue.issue_id, category=category, column_id=issue.column_id,
        affected_row_ids=issue.affected_row_ids, affected_records=issue.affected_records, evidence=issue.evidence,
        severity=issue.severity, suggested_operation=operation, alternatives=(alternative, "request_context"),
        rationale=rationale,
        confidence=issue.confidence, risk=risk, required_validation=validation,
    )
