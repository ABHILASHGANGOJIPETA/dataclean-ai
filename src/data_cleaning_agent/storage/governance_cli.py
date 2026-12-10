"""Local history queries and a two-process synthetic memory demonstration."""
import argparse
import csv
import json
from time import perf_counter
from uuid import UUID

from ..cleaning.cli import _json, _path
from ..ingestion.loader import load_dataset
from ..planning.agent import Agent
from ..planning.agent_cli import ScriptedProvider
from ..planning.contracts import Recipe, State
from ..planning.governed_run import Grant, GovernedRun
from ..profiling.configuration import ProfilingConfig
from ..profiling.engine import profile_dataset
from ..reporting.cleaning_report import export_dataset
from ..reporting.governance_report import explain_run
from .backend import StorageError
from .cloud_sync import sync_run
from .governance_models import Authority, digest
from .ledger import Ledger, LedgerError
from .rule_memory import RuleMemory, RuleSpec, schema_signature

DEMO_AUTHORITY = Authority(subject=UUID("1ad94fbb-9941-4fe6-bc65-83e14773a18d"), workspace="synthetic",
                           permissions=frozenset({"execute", "manage_rules", "sync", "restore", "preferences"}))


def _fixture(path, group):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["status", "reference"])
        for i in range(24):
            value = "active" if i in (1, 4) else "Active" if i % 2 else "Pending"
            writer.writerow([value, f"{group}-{i}"])


def _agent(path):
    dataset = load_dataset(path)
    config = ProfilingConfig(semantic_overrides={"status": "category"})
    profile = profile_dataset(dataset, config)
    return Agent(dataset, profile, ScriptedProvider(labeled_only=True), source_path=path, config=config)


def _grants(run):
    """Explicit test approval limited to this synthetic demonstration."""
    return tuple(Grant(operation_id=operation, challenge=challenge) for operation, challenge in run.challenges().items())


def _finish(run, directory, name):
    expected = run.agent.dataset.frame["c1"].tolist().count("active")
    report = run.execute(DEMO_AUTHORITY, _grants(run))
    if report.state != State.COMPLETED or report.execution is None or report.comparison is None:
        raise LedgerError("fixture_execution_failed")
    cleaned = run.agent.engine.snapshot()
    if "active" in cleaned.frame["c1"].tolist() or len(report.execution.changes) != expected:
        raise LedgerError("fixture_values_do_not_match_expectations")
    export_dataset(cleaned, directory / f"{name}-cleaned.csv")
    run.record_export()
    _json(directory / f"{name}-explanations.json", explain_run(run.ledger, run.id, session_snapshot=run.snapshot))
    return report


def first(directory):
    directory.mkdir(parents=True, exist_ok=False)
    source = directory / "first.csv"
    _fixture(source, "first")
    ledger = Ledger(directory / "history.sqlite3", DEMO_AUTHORITY.workspace)
    agent = _agent(source)
    run = GovernedRun(ledger, agent)
    issue = next(item for item in agent.profile.issues if item.category == "category_representation")
    rows = tuple(row for row, status in zip(agent.dataset.row_ids, agent.dataset.frame["c1"]) if status == "active")
    parameters = {"mappings": {"active": "Active"}}
    recipe = Recipe(id="fixture-category", issue_id=issue.issue_id, tool="map_categories",
                    columns=("c1",), rows=rows, parameters=parameters)
    no_memory = run.propose((recipe,), include_memory=False)
    if no_memory.state != State.AWAITING_APPROVAL:
        raise LedgerError("fixture_approval_not_requested")
    start = perf_counter()
    result = _finish(run, directory, "first")
    execute_and_persist = perf_counter() - start
    memory = RuleMemory(ledger)
    spec = RuleSpec(schema_signature=schema_signature(agent.dataset), column_id="c1", semantic="category",
                    issue_category="category_representation", tool="map_categories", parameters=parameters)
    stamp = perf_counter()
    draft = memory.create(spec, DEMO_AUTHORITY)
    if draft.approval_ref is not None:
        raise LedgerError("draft_was_preapproved")
    approved = memory.change_state(draft.rule_id, draft.version, "approved", DEMO_AUTHORITY)
    rule_write_seconds = perf_counter() - stamp
    bad_schema = memory.create(spec.model_copy(update={"schema_signature": digest("different fixture schema")}), DEMO_AUTHORITY)
    memory.change_state(bad_schema.rule_id, bad_schema.version, "approved", DEMO_AUTHORITY)
    revoked = memory.create(spec, DEMO_AUTHORITY)
    memory.change_state(revoked.rule_id, revoked.version, "approved", DEMO_AUTHORITY)
    memory.change_state(revoked.rule_id, revoked.version, "revoked", DEMO_AUTHORITY)
    with ledger.transaction() as db:
        record = ledger.get_record(db, "quality", str(run.id))
        duplicate_prevented = not ledger.put_record(db, "quality", str(run.id), record, run.id)
    restored = run.rollback(DEMO_AUTHORITY)
    rollback_ok = restored.frame.equals(load_dataset(source).frame)
    summary = {"run_id": str(run.id), "rule": approved.reference, "separate_rule_approval": approved.approval_ref is not None,
               "audit_events": len(ledger.audit()), "audit_integrity": ledger.verify_audit(),
               "write_rule_seconds": round(rule_write_seconds, 6),
               "execute_persist_export_seconds": round(execute_and_persist, 6), "duplicate_prevented": duplicate_prevented,
               "source_preserved": result.source_preserved, "session_rollback_verified": rollback_ok,
               "prompt_bytes_without_memory": no_memory.outbound_max_bytes}
    _json(directory / "first-summary.json", summary)
    print(json.dumps(summary))


class OfflineAstra:
    name = "astra"

    def get(self, key):
        raise StorageError("astra_timeout")


def second(directory):
    stamp = perf_counter()
    first_summary = json.loads((directory / "first-summary.json").read_text(encoding="utf-8"))
    first_id = UUID(first_summary["run_id"])
    ledger = Ledger(directory / "history.sqlite3", DEMO_AUTHORITY.workspace)
    old = explain_run(ledger, first_id)
    restart_read = perf_counter() - stamp
    source = directory / "second.csv"
    _fixture(source, "second")
    run = GovernedRun(ledger, _agent(source))
    preview = run.propose()
    if preview.state != State.AWAITING_APPROVAL or not run.retrieval or len(run.retrieval.matches) != 1:
        raise LedgerError("fixture_memory_did_not_influence_plan")
    with ledger.transaction(write=False) as db:
        old_approval = db.execute(
            "SELECT id FROM gov_records WHERE workspace=? AND kind='approval' AND run_id=?",
            (ledger.workspace, str(first_id)),
        ).fetchone()
        old_digest = ledger.get_record(db, "approval", old_approval["id"]).token_digest
    denied = False
    try:
        run.execute(DEMO_AUTHORITY, (Grant(operation_id=preview.requests[0].operation_id, challenge=old_digest),))
    except LedgerError as exc:
        denied = str(exc) == "fresh_approval_required"
    if not denied:
        raise LedgerError("fixture_reused_approval")
    result = _finish(run, directory, "second")
    # Retry the original authorization in the reopened ledger.
    replay_denied = False
    try:
        with ledger.transaction() as db:
            original = ledger.get_record(db, "plan", str(first_id))
            ledger.claim(db, first_id, original.fingerprint)
    except LedgerError as exc:
        replay_denied = str(exc) == "consumed_plan"
    if not replay_denied:
        raise LedgerError("fixture_replay_was_not_blocked")
    status = sync_run(ledger, run.id, OfflineAstra(), DEMO_AUTHORITY, max_attempts=2)
    final = explain_run(ledger, run.id)
    app = result.comparison
    summary = {"run_id": str(run.id), "restart_records_read": bool(old["masked_changes"] and old["approvals"]),
               "restart_read_seconds": round(restart_read, 6), "memory_retrieval_seconds": round(run.retrieval_seconds, 6),
               "relevant_rules": len(run.retrieval.matches), "excluded": run.retrieval.excluded,
               "historical_challenge_denied": denied, "durable_replay_denied": replay_denied,
               "mocked_cloud": status.model_dump(mode="json"), "audit_events": len(ledger.audit()),
               "audit_integrity": ledger.verify_audit(), "explanations_with_rule": sum(bool(o["history"]) for o in final["operations"]),
               "masked_changes": len(final["masked_changes"]), "source_preserved": result.source_preserved,
               "prompt_bytes_with_memory": preview.outbound_max_bytes, "planning_seconds": preview.planning_seconds,
               "execution_seconds": result.execution_seconds, "quality_before": app.overall_before, "quality_after": app.overall_after,
               "historical_snapshot_status": old["rollback"]["availability"], "current_snapshot_after_restart_status": final["rollback"]["availability"]}
    _json(directory / "second-summary.json", summary)
    print(json.dumps(summary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("demo-first", "demo-second"):
        command = sub.add_parser(name)
        command.add_argument("directory")
    query = sub.add_parser("history")
    query.add_argument("database")
    query.add_argument("--workspace", required=True)
    query.add_argument("--fingerprint")
    query.add_argument("--run", type=UUID)
    query.add_argument("--rules", action="store_true")
    query.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        if args.command == "demo-first":
            first(_path(args.directory))
        elif args.command == "demo-second":
            second(_path(args.directory))
        else:
            path = _path(args.database)
            if not path.is_file():
                raise LedgerError("database_not_found")
            ledger = Ledger(path, args.workspace)
            if args.run:
                result = explain_run(ledger, args.run)
                result["audit_events"] = [event.model_dump(mode="json") for event in ledger.audit(args.run)]
            else:
                result = {"runs": [run.model_dump(mode="json") for run in ledger.runs(args.fingerprint)]}
            if args.rules:
                result["rules"] = [rule.model_dump(mode="json", exclude={"spec": {"parameters"}})
                                   for rule in RuleMemory(ledger).history()]
            result["audit_integrity"] = ledger.verify_audit()
            _json(_path(args.output), result)
    except LedgerError as exc:
        parser.exit(1, f"Governance command failed: {exc}\n")
    except (ValueError, OSError):
        parser.exit(1, "Governance command failed. Verify local inputs, configuration, and exclusive output paths.\n")


if __name__ == "__main__":
    main()
