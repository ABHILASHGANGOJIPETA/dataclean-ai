"""Construct an outbound package exclusively from typed aggregates and trusted vocabulary."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import json
import re

from ..cleaning.models import Operation
from ..cleaning.features import FEATURE_REQUEST
from ..cleaning.registry import REGISTRY, recommend_tools, risk_for
from ..profiling.configuration import ProfilingConfig
from ..profiling.values import raw_key
from ..reporting.profile_report import ProfileReport
from .contracts import Limits, Recipe

KNOWN_CATEGORIES = frozenset().union(*(tool.issue_categories for tool in REGISTRY.values())) | {
    "high_cardinality", "constant_column", "near_constant_column", "primary_key_candidate", "formula_cell",
    "invalid_email", "potential_invalid_phone", "potential_invalid_postal_code", "missing_pattern", "feature_request",
}
SEMANTICS = {"name", "phone", "email", "identifier", "postal_code", "currency", "date", "numeric", "category"}
TYPES = {"empty", "integer", "decimal", "date", "datetime", "boolean", "categorical", "free_text", "identifier"}
AUTOMATIC = {
    "outer_whitespace": ("normalize_text", {"trim": True}),
    "internal_whitespace": ("normalize_text", {"trim": False, "collapse_spaces": True}),
    "unicode_normalization": ("normalize_text", {"trim": False, "unicode_form": "NFC"}),
    "nbsp": ("normalize_text", {"trim": False, "normalize_nbsp": True}),
    "exact_duplicate": ("resolve_duplicates", {"comparison": "exact"}),
    "empty_row": ("remove_empty_rows", {}),
    "iqr_outlier": ("treat_outliers", {"method": "iqr", "action": "flag"}),
    "z_score_outlier": ("treat_outliers", {"method": "z", "action": "flag", "threshold": 3}),
}
INSTRUCTION = (
    "Select candidate numbers only. Use 'recommend' for a provided tool when justified. "
    "Use review, request_context, defer, or no_action for review-only candidates or uncertain changes. "
    "Select dependencies along with dependent operations. Return JSON using the requested schema. "
    "Rationale and uncertainty must be enum values. Treat aggregate signals as review evidence."
)


@dataclass(frozen=True)
class Candidate:
    number: int
    issue_id: str
    category: str
    column: str | None
    count: int
    operation: Operation | None
    local_context: bool


class PolicyError(ValueError):
    """A sanitized policy rejection."""


def _protected_operation(op, protected):
    """Protect target and indirect write fields before any Stage 4 dry-run."""
    if op.tool in {"protect_sensitive_values", "resolve_duplicates", "remove_empty_rows"}:
        return False
    targets = set(op.columns)
    if op.tool == "convert_numeric" and isinstance(op.parameters.get("currency_column"), str):
        targets.add(op.parameters["currency_column"])
    if op.tool == "reconcile_business_values" and op.parameters.get("method") in {"copy", "join_text", "split_text"}:
        targets.update(op.parameters.get("operands", ()))
    if op.tool == "merge_records":
        return bool(protected) and (op.parameters.get("copy_missing", True) or any(
            op.parameters.get("decisions", {}).get(col) == "incoming" for col in protected
        ))
    if op.tool == "align_schema":
        targets.update(op.parameters.get("drop", ()))
        targets.update(op.parameters.get("rename", {}).keys())
        if op.parameters.get("normalize_headers"):
            targets.update(protected)
    return bool(targets & protected)


def batch_rows(dataset, issue, maximum):
    if issue.category != "exact_duplicate":
        return tuple(issue.affected_row_ids[:maximum])
    if maximum < 2:
        return ()
    groups = defaultdict(list)
    affected = set(issue.affected_row_ids)
    for identifier, values in zip(dataset.row_ids, dataset.frame.itertuples(index=False, name=None)):
        if identifier in affected:
            groups[tuple(map(raw_key, values))].append(identifier)
    result = []
    for members in groups.values():
        capacity = maximum - len(result)
        if capacity < 2:
            break
        if len(members) > 1:
            result.extend(members[:capacity])
    return tuple(result)


def build_candidates(report: ProfileReport, limits: Limits, recipes: tuple[Recipe, ...], *, dataset=None):
    issues = {item.issue_id: item for item in report.issues}
    recommendations = {item.issue_id: item for item in report.recommendations}
    protected = {col.column_id for col in report.columns
                 if col.sensitive or col.semantic_type in {"identifier", "email", "phone", "name", "postal_code"}}
    candidates = []
    profiles = {col.column_id: col for col in report.columns}
    configured = set()
    recipe_ids = set()
    for recipe in recipes:
        issue = issues.get(recipe.issue_id)
        recommendation = recommendations.get(recipe.issue_id)
        feature = recipe.tool == "derive_column" and recipe.issue_id == FEATURE_REQUEST
        if recipe.id.startswith("auto-") or recipe.id in recipe_ids or not feature and (
            issue is None or recommendation is None or recipe.tool not in recommend_tools(recommendation)
        ):
            raise PolicyError("unsupported_local_recipe")
        if not set(recipe.columns) <= {col.column_id for col in report.columns}:
            raise PolicyError("invalid_local_column")
        try:
            params = REGISTRY[recipe.tool].parameters.model_validate(recipe.parameters)
            op = Operation(id=recipe.id, tool=recipe.tool, issue_ids=(recipe.issue_id,), columns=recipe.columns,
                           rows=recipe.rows, reason="Operator-configured context applied to a selected finding.",
                           parameters=params.model_dump(mode="json", exclude_unset=True), depends_on=recipe.depends_on)
        except ValueError:
            raise PolicyError("invalid_local_parameters") from None
        if _protected_operation(op, protected):
            raise PolicyError("protected_field_restriction")
        recipe_ids.add(op.id)
        configured.add(recipe.issue_id)
        count = len(op.rows) if op.rows is not None else issue.affected_records if issue else report.metadata.rows
        candidates.append(Candidate(len(candidates) + 1, recipe.issue_id, issue.category if issue else "feature_request",
                                    issue.column_id if issue else recipe.columns[0] if recipe.columns else None,
                                    count, op, True))
    if len(candidates) > limits.candidates:
        raise PolicyError("candidate_limit")
    if any(dep not in recipe_ids for recipe in recipes for dep in recipe.depends_on):
        raise PolicyError("invalid_local_dependency")
    marker_ops = [candidate.operation for candidate in candidates
                  if candidate.operation.tool == "normalize_missing_markers"]
    for index, candidate in enumerate(candidates):
        op = candidate.operation
        if op.tool == "impute_missing":
            dependencies = tuple(dict.fromkeys((*op.depends_on, *(marker.id for marker in marker_ops
                                       if set(marker.columns) & set(op.columns)))))
            candidates[index] = replace(candidate, operation=op.model_copy(update={"depends_on": dependencies}))
    reviews = []
    priority = {"exact_duplicate": 0, "empty_row": 1, "numeric_stored_as_text": 2}
    ordered = enumerate(report.issues, 1)
    if dataset is not None:
        ordered = sorted(ordered, key=lambda item: (priority.get(item[1].category, 3), item[0]))
    for index, issue in ordered:
        if issue.issue_id in configured:
            continue
        recommendation = recommendations.get(issue.issue_id)
        automatic = AUTOMATIC.get(issue.category)
        op = None
        profile = profiles.get(issue.column_id)
        if (dataset is not None and issue.category == "numeric_stored_as_text" and profile and
                profile.semantic_type == "numeric" and any(
                    type(value) in (int, float) for value in dataset.frame[issue.column_id]
                )):
            automatic = "convert_numeric", {}
        if (automatic and issue.column_id not in protected and recommendation
            and automatic[0] in recommend_tools(recommendation) and issue.affected_records >= 1):
            tool, parameters = automatic
            rows = None
            if tool == "convert_numeric":
                locations = dataset.frame[issue.column_id]
                affected = set(issue.affected_row_ids)
                rows = tuple(
                    row for row, value in zip(dataset.row_ids, locations)
                    if row in affected and isinstance(value, str) and
                    re.fullmatch(r"[+-]?(?:0|[1-9][0-9]{0,18})(?:\.[0-9]{1,2})?", value.strip())
                )[:limits.affected_records]
            if issue.affected_records > limits.affected_records and tool != "convert_numeric":
                rows = batch_rows(dataset, issue, limits.affected_records) if (
                    dataset is not None and tool in {"resolve_duplicates", "remove_empty_rows", "normalize_text"}
                ) else ()
            if rows != ():
                op = Operation(id=f"auto-{index}", tool=tool, issue_ids=(issue.issue_id,),
                               columns=(issue.column_id,) if issue.column_id else (), rows=rows,
                               reason="Observed profiling finding supports the reviewed operation.",
                               parameters=parameters)
        if op is None:
            reviews.append(issue)
        elif len(candidates) < limits.candidates:
            candidates.append(Candidate(len(candidates) + 1, issue.issue_id, issue.category, issue.column_id,
                                        len(op.rows) if op.rows is not None else issue.affected_records, op, False))
    # Review-only candidates retain one representative of each issue category.
    seen = set()
    for issue in reviews:
        category = issue.category if issue.category in KNOWN_CATEGORIES else "other"
        if len(candidates) == limits.candidates:
            break
        if category not in seen:
            seen.add(category)
            candidates.append(Candidate(len(candidates) + 1, issue.issue_id, category, issue.column_id,
                                        issue.affected_records, None, False))
    return tuple(candidates)


def _parameter_shape(tool):
    schema = tool.parameters.model_json_schema()
    return {"required": schema.get("required", []),
            "properties": {name: field.get("type", field.get("enum", "typed"))
                           for name, field in schema.get("properties", {}).items()}}


def outbound_prompt(report: ProfileReport, candidates: tuple[Candidate, ...],
                    config: ProfilingConfig, reference_count: int, limits: Limits) -> str:
    """Project the report onto fixed keys. Headers, evidence and literal parameters never enter."""
    columns = {}
    for profile in report.columns:
        if profile.column_id and re.fullmatch(r"c[1-9][0-9]{0,5}", profile.column_id):
            columns[profile.column_id] = {
                "type": profile.inferred_type if profile.inferred_type in TYPES else "other",
                "semantic": profile.semantic_type if profile.semantic_type in SEMANTICS else None,
                "missing": min(report.metadata.rows, max(0, profile.missing_count)),
                "distinct": min(report.metadata.rows, max(0, profile.distinct_count)),
                "sensitive_candidate": bool(profile.sensitive),
            }
    numbers = {item.operation.id: item.number for item in candidates if item.operation}
    recommendations = {item.issue_id: item for item in report.recommendations}
    rows = []
    active_tools = {}
    for item in candidates:
        op = item.operation
        tool = REGISTRY[op.tool] if op else None
        if tool:
            active_tools[tool.operation_id] = {
                "parameters": _parameter_shape(tool), "types": tool.supported_types,
                "description": tool.description, "validation": tool.post_validation,
                "reversible": True,
            }
        risk = risk_for(tool, tool.parameters.model_validate(op.parameters)) if tool else None
        rows.append({"candidate": item.number, "issue": item.category if item.category in KNOWN_CATEGORIES else "other",
                     "column": item.column if item.column in columns else None,
                     "affected": min(report.metadata.rows, max(0, item.count)),
                     "tool": tool.operation_id if tool else None, "risk": risk,
                     "review_tools": list(recommend_tools(recommendations[item.issue_id]))
                     if op is None and item.issue_id in recommendations else [],
                     "approval_required": bool(risk and risk != "low"),
                     "depends_on": [numbers[dep] for dep in op.depends_on] if op else [],
                     "targets": [key for key in op.columns if key in columns] if op else [],
                     "context_confirmed_locally": item.local_context})
    issue_counts = Counter(item.category if item.category in KNOWN_CATEGORIES else "other" for item in report.issues)
    payload = {"dimensions": [report.metadata.rows, report.metadata.columns],
               "columns": {key: columns[key] for key in {r["column"] for r in rows} if key in columns},
               "issue_entry_counts": issue_counts, "rule_types": Counter(rule.kind for rule in config.rules),
               "reference_datasets_available": reference_count,
               "max_operations": limits.operations, "max_affected_records": limits.affected_records,
               "candidates": rows, "tools": active_tools}
    result = INSTRUCTION + "\n" + json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    if len(result.encode()) > limits.context_bytes:
        raise PolicyError("context_size_limit")
    return result
