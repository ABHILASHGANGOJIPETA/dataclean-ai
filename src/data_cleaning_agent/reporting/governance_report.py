"""Deterministic explanation views over sanitized, durable records."""
from collections import Counter, defaultdict
from datetime import datetime
from uuid import UUID

from ..cleaning.registry import REGISTRY
from ..planning.agent import REASONS
from ..storage.governance_models import now
from ..storage.ledger import Ledger, LedgerError


def explain_run(ledger: Ledger, run_id: UUID, *, session_snapshot=None):
    records = ledger.records(run=run_id, limit=10000)
    kinds = defaultdict(list)
    for item in records:
        kinds[item["kind"]].append(item["record"])
    if not kinds["dataset"]:
        raise LedgerError("run_not_found")
    dataset = kinds["dataset"][0]
    profile = kinds["profile"][0] if kinds["profile"] else None
    changes = kinds["change"]
    counts = Counter(item["operation_id"] for item in changes)
    approvals = {item["operation_id"]: item["decision"] for item in kinds["approval"]}
    explanations = []
    columns = defaultdict(list)
    for item in kinds["explanation"]:
        tool = REGISTRY.get(item["tool"])
        executed = item["execution"] == "success"
        operation = {
            **item,
            "evidence": {"issue_category": item["category"], "affected_records": item["affected_records"],
                         "sample": "[masked]"},
            "rationale": REASONS.get(item["rationale_code"], "The stored planning record has no supported rationale code."),
            "assumptions": "Review configured context, similarity, and applicable business rules before changing source values.",
            "alternatives": ["retain_current_values", "request_authoritative_context"],
            "expected_benefit": tool.expected_output if tool else "Retain observations for review.",
            "required_validation": tool.post_validation if tool else "Review evidence locally.",
            "approval_decision": approvals.get(item["operation_id"], "not_recorded"),
            "actual_change_records": counts[item["operation_id"]] if executed else 0,
            "outcome_explanation": ("The deterministic engine recorded success." if executed else
                                    "The record does not establish a successful modification."),
            "memory_relevance": ("Matched schema, semantics, issue, approved mapping, and configured scope."
                                 if item["history"] else None),
        }
        explanations.append(operation)
        for col in item["columns"]:
            columns[col].append({"operation_id": item["operation_id"], "issue": item["category"],
                                 "strategy": item["strategy"], "affected_records": item["affected_records"],
                                 "validation": item["validation"]})
    snapshot = kinds["snapshot"][0].copy() if kinds["snapshot"] else None
    if snapshot and snapshot["availability"] == "session_only":
        if datetime.fromisoformat(snapshot["expires_at"]) <= now():
            snapshot["availability"] = "expired"
        elif session_snapshot is None or str(session_snapshot.snapshot_id) != snapshot["snapshot_id"]:
            snapshot["availability"] = "unavailable_after_restart"
    return {
        "source": "deterministic_templates",
        "run_id": str(run_id),
        "dataset": dataset,
        "profile": profile,
        "planning": kinds["planning"],
        "plans": kinds["plan"],
        "quality": kinds["quality"],
        "validation": kinds["validation"],
        "execution": kinds["execution"],
        "columns": {col: {"detected_categories": (profile or {}).get("column_categories", {}).get(col, {}),
                         "proposals": columns[col]} for col in (profile or {}).get("column_categories", {}).keys() | columns.keys()},
        "operations": explanations,
        "masked_changes": changes,
        "approvals": kinds["approval"],
        "rejections": kinds["rejected"],
        "rollback": snapshot,
        "sync": kinds["sync"],
        "record_limit": 10000,
        "may_be_truncated": len(records) == 10000,
        "limitations": [
            "Findings and uncertainty describe observed evidence or model-selected labels.",
            "The report cannot establish factual correctness or completeness of sensitivity detection.",
            "Raw values and snapshots are excluded from persisted explanations.",
        ],
    }
