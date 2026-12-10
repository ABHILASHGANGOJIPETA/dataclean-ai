"""Business-readable projections of recorded run evidence."""
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from io import BytesIO
import re
from typing import Any

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .profile_report import ProfileReport

TITLES = {
    "profile-pdf": "Data Quality Report",
    "quality-pdf": "Cleaning Comparison Report",
    "plan-pdf": "AI Recommendation Report",
    "decisions-pdf": "Explainable AI Report",
    "audit-pdf": "Masked Audit Report",
    "summary-pdf": "Run Summary",
    "complete-pdf": "Complete Consolidated Data Intelligence Report",
}
NAVY = "#0F172A"
TEAL = "#0D9488"
SLATE = "#475569"
LIGHT = "#F1F5F9"
ROW_LIMIT = 100
DIMENSIONS = ("completeness", "uniqueness", "validity", "consistency", "integrity", "accuracy")
SOURCES = {"deterministic": "Deterministic local rules", "local_fallback": "Deterministic local fallback",
           "scripted": "Scripted test provider", "live_ai": "Live AI",
           "unavailable": "No accepted planning result"}
Row = dict[str, Any]


@dataclass
class ReportEvidence:
    dataset_id: str
    run_id: str
    state: str
    rows: int
    columns: int
    source_format: str
    sheet: int | None
    history: Row = field(default_factory=dict)
    plan: Row = field(default_factory=dict)
    profile: ProfileReport | None = None
    profile_stage: str = ""
    remaining: dict[str, Row] = field(default_factory=dict)
    changes: list[Row] = field(default_factory=list)
    change_count: int = 0
    events: list[Row] = field(default_factory=list)
    reviews: list[Row] = field(default_factory=list)
    event_count: int = 0
    verified: bool | None = None

    @property
    def planning_source(self) -> str:
        source = self.plan.get("planning_source")
        if source == "live_ai":
            for attempt in reversed(self.plan.get("attempts", [])):
                if attempt.get("status") == "accepted" and attempt.get("provider") in {"gemini", "groq"}:
                    return "Live AI (" + attempt["provider"].title() + ")"
        return SOURCES.get(source, "Planning source unavailable in this record")


def words(value: Any) -> str:
    return str(value).replace("_", " ").strip().capitalize() if value is not None else "N/A"


def score(value: Any) -> str:
    return f"{value:.2f}%" if isinstance(value, (int, float)) else "N/A"


def number(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) else "N/A"


def counted(value: Any, singular: str, plural: str) -> str:
    return f"{number(value)} {singular if value == 1 else plural}"


def column(value: Any) -> str:
    match = re.fullmatch(r"c([1-9]\d{0,5})", str(value))
    return f"Column {match[1]}" if match else "Dataset / structure"


def source_row(value: Any) -> int | None:
    match = re.search(r":r([1-9]\d{0,6})$", str(value))
    return int(match[1]) if match else None


def timestamp(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except ValueError:
        return "N/A"


def operation_labels(plan: Row, history: Row) -> dict[str, str]:
    ids = dict.fromkeys([item["id"] for item in plan.get("plan", [])] +
                        [item["operation_id"] for item in history.get("operations", [])])
    return {key: f"Operation {index}" for index, key in enumerate(ids, 1)}


def text(value: Any) -> str:
    return escape(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value)))


class Document:
    def __init__(self, title: str, evidence: ReportEvidence):
        self.data = evidence
        self.title = title
        self.story = []
        self.now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        self.labels = operation_labels(evidence.plan, evidence.history)
        self.body = ParagraphStyle("Body", fontName="Helvetica", fontSize=10, leading=14, textColor=colors.HexColor(NAVY),
                                   spaceAfter=9, splitLongWords=True)
        self.heading = ParagraphStyle("Heading", parent=self.body, fontName="Helvetica-Bold", fontSize=16,
                                      leading=21, spaceBefore=14, spaceAfter=8, keepWithNext=True)
        self.cell = ParagraphStyle("Cell", parent=self.body, fontSize=8.3, leading=11.4, spaceAfter=0)
        self.white = ParagraphStyle("TableHeading", parent=self.cell, fontName="Helvetica-Bold", textColor=colors.white)
        self.cover = ParagraphStyle("Title", parent=self.heading, fontSize=30, leading=34, spaceAfter=12)
        self.story.append(Paragraph(text(title), self.cover))
        self.para(f"Generated {self.now}  |  Dataset {evidence.dataset_id[:12]}  |  Run {evidence.run_id[:12]}")
        self.para(f"Status: {words(evidence.state)}. Column labels are positional. Source row numbers include the header.")
        if evidence.state == "rolled_back":
            self.para("This run was rolled back. Results below describe its recorded execution before rollback.")
        self.section("Executive summary")
        execution = self.latest("execution")
        validation = self.latest("validation")
        quality = self.latest("quality")
        self.kpis(("Source records", number(evidence.rows)), ("Source columns", number(evidence.columns)),
                  ("Baseline findings", number((evidence.history.get("profile") or {}).get("total"))))
        if execution:
            cells = counted(execution.get("changed_cells"), "corrected cell", "corrected cells")
            removals = counted(execution.get("removed_rows"), "removed record", "removed records")
            self.para(f"The run recorded {cells} and {removals}. Validation: {words(validation.get('status'))}.")
        else:
            self.para("Execution results are unavailable for this run.")
        self.para(f"Planning source: {evidence.planning_source}. "
                  f"Quality after execution: {score(quality.get('overall_after'))}. "
                  "Quality reflects assessed checks. Correction accuracy requires separately labeled evidence.")

    def latest(self, key: str) -> Row:
        return next(iter(self.data.history.get(key) or []), {})

    def section(self, title: str):
        self.story.append(Paragraph(text(title), self.heading))

    def para(self, value: str):
        self.story.append(Paragraph(text(value), self.body))

    def table(self, headers: tuple[str, ...], rows: Iterable[Iterable[Any]], weights: tuple[int, ...]):
        body = [[Paragraph(text(value if value is not None else "N/A"), self.cell) for value in row] for row in rows]
        if not body:
            self.para("No matching records are available.")
            return
        widths = [(A4[0] - 100) * weight / sum(weights) for weight in weights]
        table = LongTable([[Paragraph(text(name), self.white) for name in headers], *body],
                          colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(LIGHT)]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5), ("LINEBELOW", (0, 0), (-1, 0), 1.5, colors.HexColor(TEAL)),
        ]))
        self.story.extend((table, Spacer(1, 9)))

    def kpis(self, *pairs: tuple[str, str]):
        self.table(tuple(name for name, _ in pairs), [tuple(value for _, value in pairs)], (1,) * len(pairs))

    def chart(self, series: dict[str, dict[str, Any]]):
        assessed = [name for name in DIMENSIONS if any(values.get(name) is not None for values in series.values())]
        if not assessed:
            return
        figure = Figure(figsize=(7.1, 2.45), layout="constrained")
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        width = .65 / len(series)
        for offset, (label, values) in enumerate(series.items()):
            positions = [(i, values.get(name)) for i, name in enumerate(assessed) if values.get(name) is not None]
            axis.bar([i + width * (offset - (len(series) - 1) / 2) for i, _ in positions],
                     [value for _, value in positions], width=width, label=label,
                     color="#2563EB" if label == "Before" else TEAL)
        axis.set_ylim(0, 105)
        axis.set_ylabel("Score (%)", fontsize=8)
        axis.set_xticks(range(len(assessed)), [item.title() for item in assessed], fontsize=8)
        axis.tick_params(axis="y", labelsize=8)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#CBD5E1", linewidth=.5)
        axis.spines[["top", "right"]].set_visible(False)
        if len(series) > 1:
            axis.legend(loc="lower left", bbox_to_anchor=(0, 1.01), borderaxespad=0, ncol=2, fontsize=8, frameon=False)
        buffer = BytesIO()
        figure.savefig(buffer, format="png", dpi=145)
        self.story.append(Image(buffer, width=495, height=170, hAlign="LEFT"))

    def profile(self):
        self.section("Dataset overview and quality assessment")
        data = self.data
        sheet = f", worksheet {data.sheet + 1}" if data.sheet is not None else ""
        self.para(f"Source format: {data.source_format.upper()}{sheet}. "
                  f"Registered source: {number(data.rows)} records and {number(data.columns)} columns.")
        baseline = data.history.get("profile") or {}
        scores = baseline.get("quality", {})
        self.para(f"Baseline overall quality: {score(baseline.get('overall'))}. Unassessed dimensions are shown as N/A.")
        self.chart({"Baseline quality": scores})
        self.table(("Quality dimension", "Baseline score"), ((name.title(), score(scores.get(name))) for name in DIMENSIONS), (2, 1))
        profile = data.profile
        if profile:
            self.para(f"Detailed profile: {data.profile_stage}, {number(profile.metadata.rows)} records and "
                      f"{number(profile.metadata.columns)} columns. Overall quality: {score(profile.overall_score)}.")
            categories = Counter(issue.category for issue in profile.issues)
            self.kpis(("Missing cells", number(profile.quality["completeness"].violations) if "completeness" in profile.quality else "N/A"),
                      ("Exact duplicate members", number(sum(issue.affected_records for issue in profile.issues if issue.category == "exact_duplicate"))),
                      ("Outlier findings", number(sum(count for key,count in categories.items() if "outlier" in key))),
                      ("Business-rule findings", number(sum(count for key,count in categories.items() if key.startswith("rule_")))))
            self.table(("Severity", "Findings"), ((words(name), number(count)) for name,count in profile.severity_distribution.items()), (2, 1))
            self.section("Column statistics")
            self.table(("Column", "Inferred type", "Missing", "Distinct", "Numeric summary (min / median / max)"),
                       ((column(item.column_id), words(item.inferred_type), number(item.missing_count), number(item.distinct_count),
                         "N/A" if item.sensitive else " / ".join(f"{item.statistics[key]:.4g}" if key in item.statistics else "N/A"
                                                              for key in ("min", "median", "max")))
                        for item in profile.columns), (1, 1, 1, 1, 2))
        else:
            categories = baseline.get("categories", {})
            self.para("Detailed column statistics and severity are unavailable for this run revision. The recorded baseline summary follows.")
        self.section("Finding categories")
        self.table(("Category", "Findings"), ((words(name), number(count)) for name,count in sorted(categories.items())), (3, 1))
        if profile:
            self.section("Recommended actions")
            grouped = Counter((item.category, item.suggested_operation, item.risk) for item in profile.recommendations)
            self.table(("Finding", "Suggested action", "Risk", "Findings"),
                       ((words(category), words(action), words(risk), number(count))
                        for (category, action, risk), count in sorted(grouped.items())), (2, 2, 1, 1))
        self.para("Review statistical outliers in business context. Confirm duplicate retention rules and use authoritative references to resolve rule violations.")

    def comparison(self):
        self.section("Cleaning results and quality comparison")
        quality, validation, execution = (self.latest(key) for key in ("quality", "validation", "execution"))
        self.kpis(("Before", score(quality.get("overall_before"))), ("After", score(quality.get("overall_after"))),
                  ("Corrected cells", number(execution.get("changed_cells"))), ("Removed records", number(execution.get("removed_rows"))))
        self.kpis(("Resolved findings", number(validation.get("resolved"))), ("Remaining findings", number(validation.get("remaining"))),
                  ("Introduced findings", number(validation.get("introduced"))))
        self.para(f"Validation result: {words(validation.get('status'))}. "
                  f"Execution duration: {execution['seconds']:.2f} seconds." if "seconds" in execution else
                  f"Validation result: {words(validation.get('status'))}. Execution duration is unavailable.")
        if quality:
            self.chart({"Before": quality["before"], "After": quality["after"]})
            self.table(("Quality dimension", "Before", "After"),
                       ((name.title(), score(quality["before"].get(name)), score(quality["after"].get(name))) for name in DIMENSIONS),
                       (2, 1, 1))
            if quality.get("quality_excludes_new_features"):
                self.para("Comparable scores exclude new derived columns. "
                          f"Full output quality: {score(quality.get('overall_after_all_columns'))}.")
        self.operation_results()

    def operation_results(self):
        execution = self.latest("execution")
        explanations = {item["operation_id"]: item for item in self.data.history.get("operations", [])}
        self.table(("Operation", "Tool", "Outcome", "Validation"),
                   ((self.labels.get(key, "Operation"), words(explanations.get(key, {}).get("tool")), words(state),
                     words(explanations.get(key, {}).get("validation"))) for key,state in execution.get("statuses", {}).items()),
                   (1, 2, 1, 1))

    def recommendations(self):
        self.section("AI recommendations and approval requirements")
        self.para(f"Planning source: {self.data.planning_source}. The following decisions were recorded by the planning workflow.")
        previews = {item["operation_id"]: item for item in self.data.plan.get("previews", [])}
        self.table(("Operation", "Selected tool", "Affected records", "Risk", "Approval"),
                   ((self.labels[key], words(item.get("tool")), number(previews.get(key, {}).get("affected_rows")),
                     words(previews.get(key, {}).get("risk")), "Individual approval" if previews.get(key, {}).get("approval_required")
                     else "Plan confirmation" if key in previews else "Unavailable")
                    for item in self.data.plan.get("plan", []) for key in [item["id"]]), (1, 2, 1, 1, 1.5))
        findings = list(self.data.plan.get("findings", {}).values())
        grouped = Counter((row.get("type"), row.get("state"), ", ".join(words(tool) for tool in row.get("tools", [])))
                          for row in findings)
        self.table(("Detected issue", "Disposition", "Available strategies", "Findings"),
                   ((words(category), words(state), tools or "Review source", number(count))
                    for (category, state, tools),count in grouped.most_common(ROW_LIMIT)), (2, 2, 2, 1))
        if len(grouped) > ROW_LIMIT:
            self.para(f"Shows {ROW_LIMIT} of {len(grouped)} finding groups. Technical AI recommendation JSON contains the complete published plan.")
        self.para("Deferred and unsupported findings need more evidence or a business decision before changes are applied.")

    def explain(self):
        self.section("Explainable AI and masked change evidence")
        entries = self.data.history.get("operations", [])
        self.table(("Operation / tool", "Strategy and recorded rationale", "Approval", "Validation"),
                   ((f"{self.labels[item['operation_id']]} / {words(item['tool'])}" if item.get("tool") else "Finding review",
                     f"{words(item.get('strategy'))}. {item.get('rationale', '')}", words(item.get("approval_decision")),
                     words(item.get("validation"))) for item in entries[:ROW_LIMIT]), (2, 3, 1, 1))
        if len(entries) > ROW_LIMIT or self.data.history.get("may_be_truncated"):
            self.para(f"Shows {min(len(entries), ROW_LIMIT)} available explanation entries. Additional planning decisions are available in the technical plan export.")
        self.para(f"Showing {len(self.data.changes)} of {number(self.data.change_count)} recorded masked changes. "
                  "Use the Masked Change History workbook for the complete ledger detail.")
        self.table(("Operation", "Source row", "Column", "Change", "Before", "After", "Validated"),
                   ((self.labels.get(row["operation_id"], "Operation"), source_row(row.get("row_id")), column(row.get("column_id")),
                     words(row["kind"]), "[masked]", "[masked]", "Yes" if row["validation_passed"] else "No")
                    for row in self.data.changes), (1, 1, 1, 1.4, 1, 1, 1))

    def audit(self):
        self.section("Execution and approval audit")
        status = {True: "Verified", False: "Verification failed", None: "Unavailable"}[self.data.verified]
        self.para(f"Workspace audit chain integrity: {status}. "
                  f"Showing {len(self.data.events)} of {number(self.data.event_count)} events for this run. "
                  "The complete masked audit JSON contains every recorded event.")
        self.operation_results()
        self.table(("Approval time (UTC)", "Operation", "Decision"),
                   ((timestamp(item.get("at")).removesuffix(" UTC"), self.labels.get(item.get("operation"), "Operation"),
                     words(item.get("decision"))) for item in self.data.reviews), (2, 1, 1))
        self.table(("Time (UTC)", "Event", "Operation", "Result"),
                   ((timestamp(item.get("at")).removesuffix(" UTC"), words(item.get("event")),
                     self.labels.get(item.get("operation_id"), "—"), words(item.get("code"))) for item in self.data.events),
                   (2, 2, 1, 2))

    def remaining(self):
        self.section("Remaining issues and business recommendations")
        counts = Counter((item.get("type"), item.get("evidence_type")) for item in self.data.remaining.values())
        self.table(("Finding category", "Evidence", "Findings"),
                   ((words(kind), words(evidence), number(count)) for (kind,evidence),count in counts.most_common(ROW_LIMIT)), (2, 2, 1))
        if len(counts) > ROW_LIMIT:
            self.para(f"Shows {ROW_LIMIT} of {len(counts)} finding groups. Use the technical remaining findings export for details.")
        self.para("Prioritize confirmed rule violations. Assign an owner to unresolved findings, confirm business policies and "
                  "verify proposed corrections against an authoritative reference before approving another pass.")
        self.para("Source cells and headers are masked. Statistical evidence can identify unusual values and still require human review. "
                  "Unassessed dimensions are reported as N/A.")

    def build(self) -> bytes:
        stream = BytesIO()
        doc = SimpleDocTemplate(stream, pagesize=A4, topMargin=68, bottomMargin=59, leftMargin=44, rightMargin=44,
                                title=self.title, author="DataClean AI")

        def decorate(canvas, document):
            width, height = A4
            canvas.setFillColor(colors.HexColor(NAVY))
            canvas.rect(0, height - 46, width, 46, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor(TEAL))
            canvas.rect(0, height - 49, width, 3, fill=1, stroke=0)
            canvas.setFillColor(colors.white)
            canvas.setFont("Helvetica-Bold", 13)
            canvas.drawString(44, height - 29, "DataClean AI")
            canvas.setFont("Helvetica", 9)
            canvas.drawRightString(width - 44, height - 28, "Intelligent Data Quality & Automation")
            canvas.setStrokeColor(colors.HexColor("#CBD5E1"))
            canvas.line(44, 43, width - 44, 43)
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(colors.HexColor(SLATE))
            canvas.drawString(44, 29, f"Masked local report  |  Run {self.data.run_id[:12]}")
            canvas.drawRightString(width - 44, 29, f"Page {document.page}")

        doc.build(self.story, onFirstPage=decorate, onLaterPages=decorate)
        return stream.getvalue()


def render_pdf(kind: str, evidence: ReportEvidence) -> bytes:
    doc = Document(TITLES[kind], evidence)
    sections = {"profile-pdf": (doc.profile,), "quality-pdf": (doc.comparison,), "plan-pdf": (doc.recommendations,),
                "decisions-pdf": (doc.explain,), "audit-pdf": (doc.audit,),
                "summary-pdf": (doc.comparison, doc.remaining),
                "complete-pdf": (doc.profile, doc.recommendations, doc.comparison, doc.explain, doc.audit, doc.remaining)}
    for section in sections[kind]:
        section()
    return doc.build()


def export_changes_xlsx(evidence: ReportEvidence, changes: Iterable[Row]) -> bytes:
    workbook = Workbook(write_only=True)
    cover = workbook.create_sheet("Run details")
    cover.append(["Dataset ID", evidence.dataset_id])
    cover.append(["Run ID", evidence.run_id])
    cover.append(["Run status", words(evidence.state)])
    cover.append(["Generated (UTC)", datetime.now(timezone.utc).isoformat()])
    cover.append(["Privacy", "Values and headers are masked. Source row numbers include the header."])
    cover.append(["Scope", "Every masked change recorded in the workspace ledger for this run."])
    worksheet = workbook.create_sheet("Masked changes")
    worksheet.freeze_panes = "A2"
    headers = ["Operation ID", "Finding IDs", "Source row", "Column", "Change type",
               "Before", "After", "Retained source row", "Validated"]
    for letter, width in zip("ABCDEFGHI", (26, 35, 14, 22, 22, 16, 16, 22, 14)):
        worksheet.column_dimensions[letter].width = width

    def safe_cell(value: Any):
        cell = WriteOnlyCell(worksheet, value=value)
        if isinstance(value, str):
            cell.data_type = "s"
        return cell

    heading = []
    for title in headers:
        cell = safe_cell(title)
        cell.fill = PatternFill("solid", fgColor=NAVY.removeprefix("#"))
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(vertical="center")
        heading.append(cell)
    worksheet.append(heading)
    count = 0
    for row in changes:
        values = (row["operation_id"], ", ".join(row["issues"]), source_row(row.get("row_id")), column(row.get("column_id")),
                  words(row["kind"]), "[masked]", "[masked]", source_row(row.get("retained_row")), row["validation_passed"])
        worksheet.append([safe_cell(value) for value in values])
        count += 1
    worksheet.auto_filter.ref = f"A1:I{count + 1}"
    cover.append(["Masked changes", count])
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
