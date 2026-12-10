"""Workspace-scoped, versioned advisory rules with deterministic retrieval."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from ..cleaning.registry import REGISTRY, recommend_tools
from ..planning.contracts import Recipe
from ..profiling.values import missing_kind
from .governance_models import Authority, ColumnID, Digest, Preference, Versioned, canonical, digest, now
from .ledger import Ledger, LedgerError

RuleTool = Literal["map_categories", "normalize_dates", "normalize_missing_markers", "reconcile_business_values"]
Semantic = Literal["category", "date", "numeric", "currency", "other"]
SAFE_LITERAL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}|\?|[Nn]/[Aa]")


def schema_signature(dataset):
    # Store only a digest of the actual ordered column identity and header types.
    return digest([(col, type(header).__name__, str(header)) for col, header in zip(dataset.column_ids, dataset.headers)])


class RuleSpec(Versioned):
    schema_signature: Digest
    dataset_fingerprint: Digest | None = None
    context_signature: Digest | None = None
    column_id: ColumnID
    semantic: Semantic
    issue_category: str = Field(pattern=r"^[a-z_]{1,64}$")
    tool: RuleTool
    parameters: dict[str, JsonValue] = Field(repr=False)
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_rule(self):
        registered = REGISTRY[self.tool]
        if self.issue_category not in registered.issue_categories:
            raise ValueError("unsupported_rule_issue")
        params = registered.parameters.model_validate(self.parameters)
        permitted = {
            "map_categories": {"mappings", "reference"},
            "normalize_dates": {"formats", "output", "invalid"},
            "normalize_missing_markers": {"markers"},
            "reconcile_business_values": {"method", "basis", "operands"},
        }[self.tool]
        if self.parameters.keys() - permitted:
            raise ValueError("unsupported_persistent_rule_parameter")
        if self.tool == "map_categories":
            if self.semantic != "category" or not params.mappings or len(params.mappings) > 100 or (
                any(not SAFE_LITERAL.fullmatch(value) for value in (*params.mappings.keys(), *params.mappings.values(), *params.reference))
            ):
                raise ValueError("use_approved_non_sensitive_category_codes")
        elif self.tool == "normalize_dates":
            if self.semantic != "date" or any(not re.fullmatch(r"[%a-zA-Z0-9 :./+\-]{1,48}", fmt) for fmt in params.formats):
                raise ValueError("unsupported_date_convention")
        elif self.tool == "normalize_missing_markers":
            if any(not SAFE_LITERAL.fullmatch(value) for value in params.markers):
                raise ValueError("unsupported_missing_marker")
        elif self.tool == "reconcile_business_values":
            if (self.semantic not in {"numeric", "currency"} or self.context_signature is None
                or params.method not in {"add", "subtract", "multiply", "divide"} or params.basis != "approved_arithmetic"
                or len(params.operands) != 2 or not all(re.fullmatch(r"c[1-9][0-9]{0,5}", col) for col in params.operands)):
                raise ValueError("unsupported_persistent_business_rule")
        return self


class RuleRecord(Versioned):
    rule_id: UUID
    version: int = Field(ge=1)
    spec: RuleSpec
    state: Literal["draft", "approved", "deactivated", "revoked"]
    created_by: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime
    approved_by: UUID | None = None
    approval_ref: UUID | None = None
    last_used_at: AwareDatetime | None = None

    @property
    def reference(self):
        return f"{self.rule_id.hex}-v{self.version}"


@dataclass(frozen=True)
class Match:
    rule: RuleRecord
    recipe: Recipe
    reason: str


@dataclass(frozen=True)
class Retrieval:
    matches: tuple[Match, ...]
    excluded: dict[str, int]


class RuleMemory:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def _store(self, db, item):
        db.execute("""INSERT INTO gov_rules VALUES (?,?,?,?,?,?)
                   ON CONFLICT(workspace,rule_id,version) DO UPDATE SET state=excluded.state,payload=excluded.payload""",
                   (self.ledger.workspace, str(item.rule_id), item.version, item.spec.schema_signature,
                    item.state, canonical(item)))

    def _load(self, db, rule_id, version):
        row = db.execute("SELECT payload FROM gov_rules WHERE workspace=? AND rule_id=? AND version=?",
                         (self.ledger.workspace, str(rule_id), version)).fetchone()
        if row is None:
            raise LedgerError("rule_version_unknown")
        return RuleRecord.model_validate_json(row[0])

    def create(self, spec: RuleSpec, authority: Authority, rule_id: UUID | None = None):
        authority.require(self.ledger.workspace, "manage_rules")
        spec = RuleSpec.model_validate(spec.model_dump(mode="python"))
        stamp = now()
        with self.ledger.transaction() as db:
            version = 1
            if rule_id is not None:
                row = db.execute("SELECT MAX(version) FROM gov_rules WHERE workspace=? AND rule_id=?",
                                 (self.ledger.workspace, str(rule_id))).fetchone()
                if not row[0]:
                    raise LedgerError("rule_version_unknown")
                version = row[0] + 1
            item = RuleRecord(rule_id=rule_id or uuid4(), version=version, spec=spec, state="draft",
                              created_by=authority.subject, created_at=stamp, updated_at=stamp)
            self._store(db, item)
            self.ledger.append(db, "rule_created", operation_id=item.reference, subject=authority.subject)
        return item

    def change_state(self, rule_id: UUID, version: int, target: Literal["approved", "deactivated", "revoked"],
                     authority: Authority):
        authority.require(self.ledger.workspace, "manage_rules")
        with self.ledger.transaction() as db:
            rule = self._load(db, rule_id, version)
            allowed = {"draft": {"approved", "revoked"}, "approved": {"deactivated", "revoked"},
                       "deactivated": {"revoked"}, "revoked": set()}
            if target not in allowed[rule.state]:
                raise LedgerError("invalid_rule_transition")
            if target == "approved":
                if rule.spec.expires_at and rule.spec.expires_at <= now():
                    raise LedgerError("rule_expired")
                earlier = db.execute("""SELECT payload FROM gov_rules WHERE workspace=? AND rule_id=?
                    AND (state='approved' OR version>?)""", (self.ledger.workspace, str(rule_id), version)).fetchall()
                for row in earlier:
                    previous = RuleRecord.model_validate_json(row[0])
                    if previous.version > version and previous.approval_ref is not None:
                        raise LedgerError("rule_superseded")
                    if previous.state == "approved":
                        self._store(db, previous.model_copy(update={"state": "deactivated", "updated_at": now()}))
                        self.ledger.append(db, "rule_deactivated", operation_id=previous.reference, subject=authority.subject)
                rule = rule.model_copy(update={"approved_by": authority.subject, "approval_ref": uuid4()})
            result = rule.model_copy(update={"state": target, "updated_at": now()})
            self._store(db, result)
            self.ledger.append(db, f"rule_{target}", operation_id=result.reference, subject=authority.subject)
        return result

    def history(self, *, limit=100):
        if not 1 <= limit <= 1000:
            raise ValueError("invalid_rule_limit")
        with self.ledger.transaction(write=False) as db:
            rows = db.execute("SELECT payload FROM gov_rules WHERE workspace=? ORDER BY rule_id,version DESC LIMIT ?",
                              (self.ledger.workspace, limit)).fetchall()
        return [RuleRecord.model_validate_json(row[0]) for row in rows]

    def preference(self, name, enabled, authority: Authority):
        authority.require(self.ledger.workspace, "preferences")
        item = Preference(name=name, enabled=enabled, principal=authority.subject)
        with self.ledger.transaction() as db:
            self.ledger.put_record(db, "preference", f"{authority.subject.hex}-{name}", item)
        return item

    def preferences(self, principal: UUID):
        with self.ledger.transaction(write=False) as db:
            rows = db.execute("SELECT payload FROM gov_records WHERE workspace=? AND kind='preference' AND id LIKE ?",
                              (self.ledger.workspace, f"{principal.hex}-%")).fetchall()
        return {item.name: item.enabled for item in (Preference.model_validate_json(row[0]) for row in rows)}

    def mark_used(self, matches):
        with self.ledger.transaction() as db:
            for match in matches:
                rule = self._load(db, match.rule.rule_id, match.rule.version)
                if rule.state != "approved" or rule.spec.expires_at and rule.spec.expires_at <= now():
                    raise LedgerError("rule_no_longer_available")
                self._store(db, rule.model_copy(update={"last_used_at": now(), "updated_at": now()}))

    def retrieve(self, dataset, profile, *, context_signature=None, limit=12):
        if not 1 <= limit <= 50:
            raise ValueError("invalid_memory_limit")
        signature = schema_signature(dataset)
        with self.ledger.transaction(write=False) as db:
            rows = db.execute(
                """SELECT payload FROM gov_rules WHERE workspace=? AND schema_signature=?
                   ORDER BY CASE state WHEN 'approved' THEN 0 ELSE 1 END, rule_id, version DESC LIMIT 500""",
                (self.ledger.workspace, signature),
            ).fetchall()
            other = db.execute("SELECT COUNT(*) FROM gov_rules WHERE workspace=? AND schema_signature<>?",
                               (self.ledger.workspace, signature)).fetchone()[0]
        excluded = Counter()
        if other:
            excluded["schema_mismatch"] = other
        by_id = {col.column_id: col for col in profile.columns}
        recommendations = {rec.issue_id: rec for rec in profile.recommendations}
        issue_map = defaultdict(list)
        for issue in profile.issues:
            issue_map[issue.column_id, issue.category].append(issue)
        row_positions = {row: index for index, row in enumerate(dataset.row_ids)}
        candidates = defaultdict(list)
        stamp = now()
        for stored in rows:
            rule = RuleRecord.model_validate_json(stored[0])
            spec = rule.spec
            column = by_id.get(spec.column_id)
            if rule.state != "approved" or rule.approval_ref is None:
                excluded[rule.state] += 1
            elif spec.expires_at and spec.expires_at <= stamp:
                excluded["expired"] += 1
            elif spec.dataset_fingerprint and spec.dataset_fingerprint != dataset.metadata.fingerprint:
                excluded["dataset_scope"] += 1
            elif spec.context_signature and spec.context_signature != context_signature:
                excluded["business_context"] += 1
            elif (column is None or column.sensitive or column.semantic_type in {"identifier", "name", "phone", "email", "postal_code"}
                  or (column.semantic_type or ("category" if column.inferred_type == "categorical" else
                      "numeric" if column.inferred_type in {"integer", "decimal"} else "other")) != spec.semantic):
                excluded["semantic_or_protection"] += 1
            else:
                found = issue_map[spec.column_id, spec.issue_category]
                eligible = [issue for issue in found if issue.issue_id in recommendations
                            and spec.tool in recommend_tools(recommendations[issue.issue_id])]
                matched = False
                for issue in eligible:
                    selected = []
                    for row in issue.affected_row_ids:
                        if row not in row_positions:
                            continue
                        value = dataset.frame[spec.column_id].iat[row_positions[row]]
                        if missing_kind(value) is not None:
                            continue
                        if spec.tool == "map_categories" and str(value) not in spec.parameters["mappings"]:
                            continue
                        if spec.tool == "normalize_missing_markers" and str(value).strip().casefold() not in {
                            item.strip().casefold() for item in spec.parameters["markers"]
                        }:
                            continue
                        selected.append(row)
                    if selected:
                        matched = True
                        candidates[issue.issue_id].append(Match(
                            rule, Recipe(id=f"mem-{rule.reference}", issue_id=issue.issue_id, tool=spec.tool,
                                         columns=(spec.column_id,), rows=tuple(selected), parameters=spec.parameters),
                            "schema_semantics_issue_and_configured_scope_match",
                        ))
                        break
                if not matched:
                    excluded["issue_or_mapping_mismatch"] += 1
        compatible = []
        for matches in candidates.values():
            if len({canonical([item.recipe.tool, item.recipe.parameters]) for item in matches}) > 1:
                excluded["conflict"] += len(matches)
                continue
            compatible.append(min(matches, key=lambda item: (
                item.rule.spec.dataset_fingerprint is None, item.rule.spec.context_signature is None,
                -item.rule.version, item.rule.reference,
            )))
        compatible.sort(key=lambda item: (item.rule.spec.dataset_fingerprint is None,
                                          item.rule.spec.context_signature is None, item.rule.reference))
        return Retrieval(tuple(compatible[:limit]), dict(excluded))
