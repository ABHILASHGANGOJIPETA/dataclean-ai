"""Local, per-finding explanations independent of the provider's selection budget."""
from collections import defaultdict
from functools import cache

from ..cleaning.registry import REGISTRY, recommend_tools


@cache
def _tool_option(key):
    tool = REGISTRY[key]
    return {"tool": key, "base_risk": tool.risk.value, "required": tool.parameters.model_json_schema().get("required", []),
            "impact": tool.expected_output, "validate": tool.post_validation}


def finding_coverage(profile, candidates=(), decisions=(), *, prior=None, comparison=None,
                     column_names=None, rejected=None):
    recommendations = {item.issue_id: item for item in profile.recommendations}
    offered = defaultdict(list)
    selected = defaultdict(list)
    for candidate in candidates:
        if candidate.operation:
            offered[candidate.issue_id].append(candidate.count)
    for decision in decisions:
        selected[decision.issue_id].append(decision)
    previous = {after: prior.get(before) for before, after in comparison.remaining} if comparison and prior else {}
    introduced = set(comparison.introduced) if comparison else set()
    rejected = rejected or {}
    names = column_names or {col.column_id: col.column_id for col in profile.columns}
    protected = {col.column_id for col in profile.columns if col.sensitive or
                 col.semantic_type in {"identifier", "email", "phone", "name", "postal_code"}}
    result = {}
    for issue in profile.issues:
        recommendation = recommendations.get(issue.issue_id)
        tools = recommend_tools(recommendation) if recommendation else ()
        choices = selected[issue.issue_id]
        operations = [item for item in choices if item.tool]
        earlier = previous.get(issue.issue_id)
        agent_disposition = choices[0].strategy if choices else None
        explicit_deferral = agent_disposition in {"no_action", "defer", "request_context"}
        observations = ("outlier" in issue.category or issue.category in {
            "rare_category", "skewed_distribution", "constant_column", "near_constant_column",
            "high_cardinality", "primary_key_candidate",
        })
        if issue.issue_id in introduced:
            reason = "Detected during post-cleaning profiling. Review before choosing a correction."
        elif earlier:
            reason = ("Finding remains after an operation. The operation may have covered only a batch."
                      if earlier["state"] == "selected" else earlier["reason"])
        elif operations:
            reason = ("A bounded batch was selected. Remaining records need another review."
                      if max(item.affected_count for item in operations) < issue.affected_records
                      else "Selected and validated in the dry run.")
        elif observations:
            reason = "Statistical observation. Confirm it is an error before changing any value."
        elif issue.column_id in protected and tools:
            reason = "Protected field. Use an applicable, explicitly reviewed operation or correct the authoritative source."
        elif not tools:
            reason = "No allowlisted correction matches this finding."
        elif issue.issue_id in rejected:
            reason = "Dry-run validation blocked the operation: " + rejected[issue.issue_id].replace("_", " ") + "."
        elif explicit_deferral:
            reason = choices[0].rationale
        elif offered[issue.issue_id]:
            reason = "A candidate was available but was deferred under selection or batch limits."
        elif choices:
            reason = choices[0].rationale
        else:
            reason = "No safe candidate was selected. Confirm the policy or supply a scoped local recipe."
        actionable = " ".join(f"{REGISTRY[tool].tool_name}: {REGISTRY[tool].preconditions}" for tool in tools)
        disposition = "deferred" if offered[issue.issue_id] else "review"
        if operations:
            disposition = "selected"
        elif not tools:
            disposition = "unsupported"
        elif issue.issue_id in rejected:
            disposition = "blocked"
        elif explicit_deferral:
            disposition = agent_disposition
        elif earlier and earlier["state"] == "selected":
            disposition = "eligible_for_next_review"
        elif observations:
            disposition = "statistical_observation"
        elif not offered[issue.issue_id]:
            disposition = "awaiting_business_context"
        result[issue.issue_id] = {
            "id": issue.issue_id, "type": issue.category, "column": names.get(issue.column_id) or "Dataset",
            "column_id": issue.column_id, "affected_records": issue.affected_records, "reason": reason,
            "action": actionable or (recommendation.rationale if recommendation else "Review the source."),
            "tools": list(tools),
            "tool_options": [_tool_option(key) for key in tools],
            "expected_affected_records": max((item.affected_count for item in operations), default=None),
            "risk": ", ".join(sorted({item.risk.value for item in operations if item.risk})) or None,
            "operation_ids": [item.proposal_id for item in operations],
            "execution": ", ".join(sorted({item.execution for item in operations})) or
                         (earlier.get("execution") if earlier else None),
            "approval": ("Required" if any(item.approval_required for item in operations) else
                         "Plan confirmation" if operations else
                         "Depends on the chosen operation" if tools else "Not applicable"),
            "evidence_type": ("Statistical observation" if observations else
                              "Configured rule violation" if issue.category.startswith("rule_") else
                              "Observed condition" if issue.category in {"exact_duplicate", "null_value", "empty_row",
                              "empty_string", "whitespace_only", "empty_column", "duplicate_header"} else "Candidate for review"),
            "state": disposition,
        }
    return result
