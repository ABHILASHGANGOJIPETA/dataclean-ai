"""Allowlist of callable tools and the Stage 3 recommendation bridge."""
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from ..reporting.profile_report import Recommendation
from . import advanced, features, resolution, transforms
from .models import Model, Risk
from .state import Patch


@dataclass(frozen=True)
class Tool:
    operation_id: str
    description: str
    supported_types: tuple[str, ...]
    parameters: type[Model]
    preconditions: str
    risk: Risk
    expected_output: str
    post_validation: str
    issue_categories: frozenset[str]
    apply: Callable[..., Patch]
    reversibility: str = "Restore the protected local working snapshot."

    @property
    def tool_name(self):
        return self.operation_id.replace("_", " ").title()

    @property
    def requires_approval(self):
        return self.risk != Risk.LOW


MISSING = "null_value empty_string whitespace_only hidden_missing_candidate rule_required"
DUPLICATES = ("exact_duplicate duplicate_identifier conflicting_identifier fuzzy_entity_match "
              "case_insensitive_duplicate whitespace_normalized_duplicate normalized_duplicate rule_unique")
TEXT = "outer_whitespace internal_whitespace nbsp unicode_normalization invisible_unicode zero_width unexpected_character"
CATEGORY = ("category_representation category_spelling_candidate category_unexpected capitalization_variants "
            "abbreviation_variants rare_category")
NUMERIC = ("numeric_stored_as_text invalid_numeric_representation ambiguous_numeric_separator separator_formats "
           "currency_formats percentage_formats numeric_abbreviation mixed_data_types rule_type")
DATES = "date_formats invalid_date ambiguous_date unrecognized_date_format mixed_data_types rule_type"
BUSINESS = "rule_allowed rule_range rule_compare rule_product rule_reference rule_accuracy rule_regex rule_type"
STRUCTURE = ("duplicate_header empty_header header_convention empty_column redundant_column unexpected_column "
             "missing_expected_column sequential_index_candidate")


def _tool(name, description, types, parameters, context, risk, output, validation, issues, apply):
    return Tool(name, description, tuple(types.split()), parameters, context, risk, output, validation,
                frozenset(issues.split()), apply)


_tools = (
    _tool("normalize_text", "Normalize reviewed text and Unicode.", "text", transforms.Text, "Select text columns.",
          Risk.LOW, "Text changes", "Preserve nontext values and protect formula cells.", TEXT, transforms.text),
    _tool("normalize_missing_markers", "Replace explicitly selected missing markers with null.", "text", transforms.Marker,
          "The marker vocabulary requires confirmation.", Risk.MEDIUM, "Null values", "Only literal configured markers change.",
          "hidden_missing_candidate", transforms.markers),
    _tool("impute_missing", "Fill observed gaps from approved donors or a constant.", "scalar", transforms.Imputation,
          "Provide business context; a directional fill requires a unique explicit ordering.", Risk.HIGH, "Filled cells",
          "Keep existing nonmissing cells and validate configured rules.", MISSING, transforms.impute),
    _tool("remove_empty_rows", "Remove rows whose cells are all missing.", "row", resolution.Empty, "Select empty rows.",
          Risk.HIGH, "Row lineage", "Every removed row is fully empty and at least one row remains.", "empty_row", resolution.empty_rows),
    _tool("resolve_duplicates", "Investigate identifiers or retain one full-row duplicate.", "row", resolution.Duplicate,
          "Deletion requires full-row equality under the chosen comparison.", Risk.HIGH, "Flags or row lineage",
          "Check comparison and retention before removal.", DUPLICATES, resolution.duplicates),
    _tool("merge_records", "Merge two explicitly identified records.", "row", resolution.Merge,
          "Provide identity evidence and decide each conflicting field.", Risk.HIGH, "Retained row and incoming lineage",
          "Reject unresolved conflicts.", DUPLICATES, resolution.merge),
    _tool("convert_numeric", "Parse configured numeric, currency or percentage formats.", "text number", transforms.Numeric,
          "Select separators, rounding, abbreviations and percentage handling explicitly.", Risk.MEDIUM, "Numeric values or flags",
          "Reject incompatible currency targets and protect identifier columns.", NUMERIC, transforms.numeric),
    _tool("normalize_dates", "Parse explicit date formats and emit ISO values.", "text date datetime", transforms.DateFormat,
          "Provide explicit formats; UTC conversion requires an offset.", Risk.MEDIUM, "ISO values or flags",
          "Reject or flag ambiguous and invalid values.", DATES, transforms.dates),
    _tool("normalize_boolean", "Apply an explicit, disjoint Boolean vocabulary.", "text boolean number", transforms.Boolean,
          "Choose true and false tokens.", Risk.MEDIUM, "Boolean values or flags", "Unrecognized values remain flagged.",
          "mixed_data_types rule_type", transforms.boolean),
    _tool("map_categories", "Apply approved mappings or suggest bounded reference matches.", "text", resolution.Category,
          "Provide mappings, case policy, or a reviewed reference list.", Risk.HIGH, "Mapped values or ranked suggestions",
          "Check mapped values against the provided reference set.", CATEGORY, resolution.category),
    _tool("treat_outliers", "Flag or treat selected IQR and Z-score candidates.", "number numeric_text", advanced.Outliers,
          "Value changes require an explicit treatment and approval.", Risk.HIGH, "Flags or numerical edits",
          "Apply treatment only to detected candidates.", "iqr_outlier z_score_outlier group_iqr_outlier group_z_score_outlier "
          "skewed_distribution rule_range", advanced.outliers),
    _tool("convert_units", "Convert explicit compatible metric units.", "text number", advanced.Unit,
          "Declare compatible units and whether bare numbers use the source unit.", Risk.MEDIUM, "Converted values and factors",
          "Reject incompatible units and flag ambiguous inputs.", "measurement_units", advanced.units),
    _tool("align_schema", "Rename, normalize, reorder, or remove proven empty or redundant columns.", "column", resolution.Schema,
          "Use stable column IDs; retain evidence for redundant columns.", Risk.HIGH, "Updated headers and column lineage",
          "Validate unique headers, requested alignment and retained dimensions.", STRUCTURE, resolution.schema),
    _tool("reconcile_business_values", "Apply approved mappings, reference corrections or fixed arithmetic.", "scalar", advanced.Business,
          "Provide authoritative inputs and a documented business basis.", Risk.HIGH, "Reconciled values or reference flags",
          "Reject ambiguous reference keys and validate configured rules.", BUSINESS + " " + MISSING, advanced.business),
    _tool("protect_sensitive_values", "Mask, redact or locally pseudonymize selected values.", "scalar", advanced.Privacy,
          "Explicitly select fields; pseudonymization requires a trusted local key.", Risk.HIGH, "Masked or pseudonymized values",
          "Check all selected values and retain raw audit data only in the session.", "sensitive_column", advanced.privacy),
    _tool("derive_column", "Add an explicitly requested column using a typed local expression.", "scalar", features.Feature,
          "Specify reviewed source columns, output header, and expression parameters.", Risk.HIGH, "Derived column",
          "Preserve source values and reject invalid inputs or duplicate output headers.", "", features.derive),
)
REGISTRY = MappingProxyType({tool.operation_id: tool for tool in _tools})
MAPPING = MappingProxyType({
    "review_missing_value_policy": ("normalize_missing_markers", "impute_missing", "remove_empty_rows", "align_schema"),
    "review_duplicate_candidates": ("resolve_duplicates", "merge_records"),
    "map_reviewed_categories": ("map_categories",),
    "normalize_reviewed_text": ("normalize_text",),
    "review_statistical_candidate": ("treat_outliers", "map_categories"),
    "review_sensitive_data_handling": ("protect_sensitive_values",),
    "review_schema_structure": ("align_schema",),
    "review_rule_violation": ("reconcile_business_values", "convert_numeric", "normalize_dates", "normalize_boolean"),
    "standardize_reviewed_format": ("normalize_text", "convert_numeric", "normalize_dates", "normalize_boolean", "convert_units"),
})


def recommend_tools(item: Recommendation) -> tuple[str, ...]:
    """Return only matching tools. An empty tuple is explicitly unsupported."""
    preferred = MAPPING.get(item.suggested_operation, ())
    ordered = dict.fromkeys((*preferred, *REGISTRY))
    return tuple(name for name in ordered if item.category in REGISTRY[name].issue_categories)


def risk_for(tool: Tool, p: Model) -> Risk:
    if tool.operation_id == "normalize_text" and (p.case or p.remove_characters or p.replacements or p.unicode_form == "NFD"):
        return Risk.MEDIUM
    if (tool.operation_id == "treat_outliers" and p.action == "flag"
        or tool.operation_id == "map_categories" and p.suggest
        or tool.operation_id == "resolve_duplicates" and (p.investigate or p.comparison == "identifier")
        or tool.operation_id == "reconcile_business_values" and p.method == "reference_review"
        or tool.operation_id in {"convert_numeric", "normalize_dates"} and p.flags_only):
        return Risk.LOW
    return tool.risk
