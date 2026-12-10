"""Streamlit analytics and review interface. Processing runs in the local API."""
from collections import Counter
from datetime import date, datetime, timezone
import json

import plotly.graph_objects as go
import streamlit as st

from apps import ui_client
from apps.design import ICONS, PAGES, brand, go as navigate, header, next_step

BLUE, TEAL, AMBER = "#2563aa", "#087e83", "#b45309"
PENDING = {"profiling", "planning", "executing", "evaluating"}
MODES = {"manual": "Deterministic", "mock": "Scripted demo", "live": "Live AI"}


def api(method, path, **kwargs):
    if path.startswith("/runs/") and st.session_state.get("current_dataset"):
        kwargs["params"] = {**kwargs.get("params", {}), "dataset_id": st.session_state["current_dataset"]}
    return ui_client.request(method, path, access_token(), **kwargs)


def access_token():
    if ui_client.local_mode():
        return ui_client.local_session(st.get_option("server.address")).token.get_secret_value()
    return st.session_state["access"]


def labelled(items, label, key, context):
    if not items:
        st.info("Upload a dataset to begin." if context == "current_dataset" else
                "Generate a recommendation plan to start a cleaning run.")
        return None
    index = {item["id"]: item for item in items}
    selected = st.session_state.get(context)
    if selected in index and st.session_state.get(key) != selected:
        st.session_state[key] = selected

    def remember():
        st.session_state[context] = st.session_state[key]

    identifier = st.selectbox(label, list(index), format_func=lambda value: (
        f"{index[value].get('name', MODES.get(index[value].get('mode'), 'Run'))} · "
        f"{value[:8]} · {index[value]['state'].replace('_', ' ')}"
    ), key=key, on_change=remember)
    st.session_state[context] = identifier
    return index[identifier]


def dataset(key, *, prefer_profiled=False):
    item = st.session_state.get("active_dataset")
    if not item:
        st.info("Upload a dataset to begin.")
    return item


def run(key, *, show_empty=True):
    item = st.session_state.get("active_dataset")
    if not item:
        st.info("Upload a dataset to begin.")
        return None
    rows = api("GET", "/runs", params={"dataset_id": item["id"], "history": False})
    rows.sort(key=lambda row: row["state"] not in PENDING | {"awaiting_approval", "preview_ready"})
    row = next((value for value in rows if value["id"] == st.session_state.get("current_run")), None)
    row = row or (rows[0] if rows else None)
    if row is None:
        st.session_state.pop("current_run", None)
        if show_empty:
            st.info("No cleaning recommendations have been generated for this dataset yet.")
        if key != "planning-run":
            next_step(3, "Generate recommendations", key=f"{key}-empty")
        return None
    st.session_state["current_run"] = row["id"]
    return row


PHASES = {
    "queued": "Waiting for a local worker", "profiling_dataset": "Profiling the dataset",
    "loading_dataset": "Loading dataset", "retrieving_findings": "Retrieving profiling findings",
    "preparing_context": "Preparing planning context", "checking_providers": "Checking provider availability",
    "retrieving_memory": "Retrieving compatible rules", "analyzing_issues": "Analyzing detected issues",
    "selecting_strategies": "Selecting cleaning strategies", "validating_recommendations": "Validating recommendations",
    "generating_dry_run": "Generating dry-run previews", "preparing_final_plan": "Preparing final cleaning plan",
    "executing_operations": "Executing approved operations", "validating_corrections": "Checking correction outcomes",
    "reprofiling": "Reprofiling cleaned data", "preparing_reports": "Preparing explanations and reports",
}


@st.fragment(run_every=1.5)
def monitor(resource, key):
    poll_key = f"poll-{key}"
    window_key = f"poll-window-{key}"
    try:
        current = api("GET", resource, timeout=5)
    except ui_client.ApiError:
        count = st.session_state.get(poll_key, 0) + 1
        st.session_state[poll_key] = count
        if count >= 3:
            st.rerun()
        st.warning("Connection interrupted. Retrying the status check.")
        return
    st.session_state[poll_key] = 0
    if current["state"] not in PENDING:
        st.rerun()
    job = current.get("job") or {}
    started = job.get("started_at") or current.get("created")
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds() if started else 0
    now_seconds = datetime.now(timezone.utc).timestamp()
    if now_seconds - st.session_state.setdefault(window_key, now_seconds) > 1200:
        st.session_state[poll_key] = 3
        st.rerun()
    stage = job.get("phase")
    st.info(f"{PHASES.get(stage, 'Checking job state')} · {max(0, int(elapsed))} seconds elapsed",
            icon=":material/hourglass_top:")
    finished = [PHASES[name] for name in job.get("seconds", {}) if name != stage and name in PHASES]
    if finished:
        st.caption("Completed: " + " · ".join(finished))
    if current["state"] == "planning" and stage != "preparing_final_plan":
        st.caption("Next: finish validation and publish the plan.")
    elif current["state"] in {"executing", "evaluating"} and stage != "preparing_reports":
        st.caption("Next: finish checks and publish reports.")


def status(item):
    name = item.get("state", "unknown")
    st.badge(name.replace("_", " ").title(),
             color="blue" if name in PENDING else "green" if name in {"completed", "profile_ready"} else "gray")
    if item.get("code"):
        st.caption(item["code"].replace("_", " ").capitalize())
    if name in PENDING:
        key = item["id"]
        poll_key = f"poll-{key}"
        if st.session_state.get(poll_key, 0) >= 3:
            st.warning("Automatic status checks have paused. The backend job may still be running.")
            if st.button("Retry status checks", key=f"retry-{key}"):
                st.session_state[poll_key] = 0
                st.session_state.pop(f"poll-window-{key}", None)
                st.rerun()
        else:
            monitor(f"/datasets/{key}" if "metadata" in item else f"/runs/{key}", key)
    if name in {"interrupted", "failed"}:
        st.warning("Check the status above, then start a fresh plan or retry analysis. Interrupted work is not replayed.")


def score(value):
    return "N/A" if value is None else f"{value:.4f}%"


def bar(title, labels, values, *, color=BLUE, key=None):
    if not labels:
        return
    figure = go.Figure(go.Bar(x=list(labels), y=list(values), marker_color=color,
                               hovertemplate="%{x}<br>%{y}<extra></extra>"))
    figure.update_layout(title=title, margin=dict(l=10, r=10, t=48, b=15), height=300,
                         xaxis_title=None, yaxis_title=None, paper_bgcolor="white", plot_bgcolor="white",
                         font=dict(color="#24405A"))
    st.plotly_chart(figure, width="stretch", key=key)


def quality_chart(before, after=None, *, title="Quality dimensions", key=None):
    labels = {name: f"{name} (N/A)" if value is None and (after is None or after.get(name) is None)
              else name for name, value in before.items()}
    figure = go.Figure(go.Bar(name="Before" if after else "Score", x=list(labels.values()), y=list(before.values()),
                               marker_color=BLUE, hovertemplate="%{x}: %{y:.4f}%<extra></extra>"))
    if after:
        figure.add_bar(name="After", x=[labels.get(name, name) for name in after], y=list(after.values()), marker_color=TEAL,
                       hovertemplate="%{x}: %{y:.4f}%<extra></extra>")
    figure.update_layout(title=title, barmode="group", margin=dict(l=10, r=10, t=48, b=15),
                         yaxis=dict(range=[0, 100.5], ticksuffix="%"), height=330,
                         paper_bgcolor="white", plot_bgcolor="white", font=dict(color="#24405A"))
    st.plotly_chart(figure, width="stretch", key=key)
    if after and any(value is None for value in (*before.values(), *after.values())):
        st.caption("N/A means a dimension lacked an applicable assessment. It is excluded from the overall score.")


def category_chart(values, *, key):
    if not values:
        return
    ranked = sorted(values.items(), key=lambda item: (-item[1], item[0]))
    display = [(label.replace("_", " ").capitalize(), count) for label, count in ranked[:10]]
    if len(ranked) > 10:
        display.append(("All other categories", sum(count for _, count in ranked[10:])))
    labels, counts = zip(*reversed(display))
    figure = go.Figure(go.Bar(x=counts, y=labels, orientation="h", marker_color=BLUE,
                               hovertemplate="%{y}: %{x} findings<extra></extra>"))
    figure.update_layout(title="Findings by category", height=335, margin=dict(l=12, r=14, t=47, b=22),
                         paper_bgcolor="white", plot_bgcolor="white", font=dict(color="#24405A"),
                         yaxis=dict(automargin=True), xaxis=dict(rangemode="tozero"))
    st.plotly_chart(figure, width="stretch", key=key)


def comparison(view, prefix):
    if not view:
        st.info("A before-and-after comparison is available after cleaning and validation.")
        return
    first, second = st.columns(2)
    first.metric("Before", score(view["overall_before"]))
    second.metric("After", score(view["overall_after"]))
    quality_chart(view["quality_before"], view["quality_after"], key=f"{prefix}-dimensions")
    bar("Cleaning outcomes", ["Resolved", "Remaining", "New"],
        [len(view[name]) for name in ("resolved", "remaining", "introduced")], color=TEAL, key=f"{prefix}-outcomes")


def overview():
    header(0, "Track data quality, cleaning progress, and review decisions across your workspace.")
    data = api("GET", "/overview")
    row = st.columns(4)
    for container, label, value in zip(row, ("Datasets", "Profiled records", "Latest quality", "Findings"),
                                       (data["datasets"], data["processed_rows"],
                                        score(data["latest"]["overall_score"]) if data["latest"] else "Not assessed",
                                        data["findings"])):
        container.metric(label, value)
    row = st.columns(3)
    for container, label, value in zip(row, ("Completed operations", "Pending approvals", "Resolved findings"),
                                       (data["completed_operations"], data["pending_approvals"], data["resolved"])):
        container.metric(label, value)
    if not data["datasets"]:
        with st.container(border=True):
            st.subheader("Start with a dataset")
            st.write("Upload a CSV or Excel file to profile its quality. You’ll review proposed changes before cleaning.")
            next_step(1, "Upload your first dataset", key="first-upload")
        return
    if data["pending_approvals"]:
        next_step(4, "Review pending approvals", key="overview-review")
    elif data["latest"]:
        next_step(2, "Explore data quality", key="overview-quality")
    else:
        next_step(1, "Open a dataset", key="overview-upload")
    if data["latest"]:
        category_chart(data["latest"]["categories"], key="overview-issues")
    if data["latest_comparison"]:
        comparison(data["latest_comparison"], "overview")
    elif data["latest"]:
        quality_chart({key: value["score"] for key, value in data["latest"]["quality"].items()}, key="overview-baseline")
    if data["quality_history"]:
        items = data["quality_history"]
        figure = go.Figure()
        for key, color in (("before", BLUE), ("after", TEAL)):
            figure.add_scatter(y=[item[key] for item in items], mode="lines+markers", name=key.title(), line_color=color)
        figure.update_layout(title="Historical quality scores", xaxis_title="Run order", yaxis_title="Quality %",
                             height=300, margin=dict(l=10, r=10, t=48, b=15))
        st.plotly_chart(figure, width="stretch", key="overview-history")
    if data["recent_runs"]:
        with st.expander("Workspace history and demonstrations"):
            st.dataframe([{key: row[key] for key in ("id", "mode", "state", "created")}
                          for row in data["recent_runs"]], hide_index=True, width="stretch")
            item = st.session_state.get("active_dataset")
            if item and st.checkbox("Inspect history for the active dataset"):
                history = api("GET", "/runs", params={"dataset_id": item["id"], "history": True})
                choices = {run["id"]: run for run in history if run["ledger_id"]}
                if choices:
                    selected = st.selectbox("Historical run", list(choices), format_func=lambda key:
                                            f"{choices[key]['created'][:16]} · {choices[key]['mode']} · {choices[key]['state']}")
                    details = api("GET", f"/runs/{selected}/history")
                    st.json({key: details[key] for key in ("execution", "validation", "quality")})
                    token = access_token()
                    st.download_button("Download historical audit", lambda: ui_client.request(
                        "GET", f"/runs/{selected}/downloads/audit", token, params={"dataset_id": item["id"]}, file=True),
                        disabled=choices[selected]["state"] not in {"completed", "rolled_back"}, file_name="historical-audit.json")
    st.caption(f"Dashboard totals cover the latest {data['workspace_window']} dataset and run records.")


def upload_page():
    header(1, "Add a CSV or Excel workbook, check a masked preview, then start analysis.")
    with st.container(border=True):
        st.subheader("Add a source file")
        st.caption("CSV or XLSX · up to 32 MiB · original files stay on this machine")
        with st.form("upload", border=False):
            uploaded = st.file_uploader("CSV or Excel workbook", type=["csv", "xlsx"], label_visibility="collapsed")
            with st.expander("Workbook options"):
                initial_sheet = st.number_input("Initial worksheet index for Excel", min_value=0, max_value=2047, value=0)
            submit = st.form_submit_button("Upload dataset", type="primary", icon=":material/upload:")
    if submit:
        if uploaded is None:
            st.warning("Choose a CSV or Excel file first.")
        else:
            with st.spinner("Validating source and file limits"):
                item = api("POST", "/datasets", params={"name": uploaded.name, "sheet": initial_sheet},
                           content=uploaded.getvalue(), headers={"Content-Type": "application/octet-stream"})
            st.session_state["current_dataset"] = item["id"]
            st.session_state.pop("current_run", None)
            st.rerun()
    item = dataset("upload-dataset")
    if not item:
        return
    path = f"/datasets/{item['id']}"
    status(item)
    metadata = item["metadata"]
    for col, title, val in zip(st.columns(3), ("Rows", "Columns", "File size"),
                               (metadata["rows"], metadata["columns"], f"{metadata['file_bytes']:,} bytes")):
        col.metric(title, val)
    st.caption(f"SHA-256 {metadata['fingerprint']}")
    if item["sheets"]:
        sheet = st.selectbox("Worksheet", range(len(item["sheets"])), index=item["sheet"],
                             format_func=lambda i: item["sheets"][i], key=f"sheet-{item['id']}")
        if st.button("Open selected worksheet", icon=":material/table_view:"):
            result = api("POST", path + "/sheet", json={"index": sheet})
            st.session_state["current_dataset"] = result["id"]
            st.rerun()
    page = st.number_input("Preview page", min_value=1, max_value=max(1, (metadata["rows"] + 24) // 25),
                           value=1, key=f"preview-page-{item['id']}")
    view = api("GET", path + "/preview", params={"offset": (page - 1) * 25, "limit": 25})
    headings = [f"{col['id']} · {col['name']}" for col in view["columns"]]
    st.caption("Preview values are masked. Empty cells remain visible as blanks.")
    st.dataframe([dict(zip(headings, row["values"])) for row in view["rows"]],
                 hide_index=True, width="stretch")
    if item["state"] == "profile_ready" and st.checkbox("Show inferred column types", key=f"types-{item['id']}"):
        typed = api("GET", path + "/profile", params={"limit": 1})["columns"]
        st.dataframe([{"column": col["column_id"], "type": col["inferred_type"],
                       "semantic": col["semantic_type"]} for col in typed], hide_index=True, width="stretch")
    if "execute" in st.session_state.identity["permissions"]:
        advanced = st.expander("Optional profiling rules")
        raw = advanced.text_area("Profiling configuration JSON", "{}", key=f"profile-config-{item['id']}")
        references = advanced.text_area("Reference dataset IDs by name (JSON)", "{}", key=f"profile-refs-{item['id']}")
        sheets = advanced.multiselect(
            "Reference worksheets", [index for index in range(len(item["sheets"])) if index != item["sheet"]],
            format_func=lambda index: f"{item['sheets'][index]} (sheet_{index + 1})",
            help="Use the displayed alias in an explicit reference or accuracy rule. These tabs are read-only.",
        ) if len(item["sheets"]) > 1 else []
        if st.button("Start Analysis", type="primary", disabled=item["state"] == "profiling", icon=":material/analytics:"):
            api("POST", path + "/profile", json={"config": parse_json(raw, dict), "references": parse_json(references, dict),
                                                 "reference_sheets": {f"sheet_{index + 1}": index for index in sheets}})
            navigate(2)
    if item["state"] == "profile_ready":
        next_step(2, "View analysis", key="upload-next")


def data_quality():
    header(2, "See what the profiler found, where it found it, and what is worth reviewing.")
    item = dataset("quality-dataset", prefer_profiled=True)
    if not item:
        return
    status(item)
    if item["state"] != "profile_ready":
        if item["state"] not in PENDING:
            st.info("Start profiling from Dataset upload.")
        return
    endpoint = f"/datasets/{item['id']}/profile"
    initial = api("GET", endpoint, params={"limit": 1})
    categories = initial["categories"]
    summaries = (
        ("Overall quality", score(initial["overall_score"])),
        ("Missing cells", initial["quality"]["completeness"]["violations"]),
        ("Exact duplicate rows", initial.get("exact_duplicate_rows",
                                          initial["quality"]["uniqueness"]["violations"])),
        ("Outlier findings", sum(n for key, n in categories.items() if "outlier" in key)),
    )
    for col, (label, value) in zip(st.columns(4), summaries):
        col.metric(label, value)
    st.caption(f"{sum(n for key, n in categories.items() if key.startswith('rule_'))} business-rule findings · "
               f"{sum(n for key, n in categories.items() if key.startswith('category_'))} category findings · "
               f"{sum(n for key, n in categories.items() if key.startswith(('invalid_', 'ambiguous_')))} format or interpretation findings")
    st.caption("Statistical findings require review. A high score can coexist with unresolved findings.")
    quality_chart({key: value["score"] for key, value in initial["quality"].items()}, key="profile-quality")
    left, right = st.columns(2)
    with left:
        values = initial["severity"]
        bar("Severity distribution", values, values.values(), color=AMBER, key="profile-severity")
    with right:
        category_chart(initial["categories"], key="profile-categories")
    columns = {col["column_id"]: col for col in initial["columns"]}
    bar("Column missing values (%)", columns, [col["missing_percent"] for col in columns.values()],
        color=TEAL, key="profile-missing")
    bar("Column completeness (%)", columns, [100 - col["missing_percent"] for col in columns.values()],
        key="profile-complete")
    st.dataframe([{k: col[k] for k in ("column_id", "inferred_type", "semantic_type", "missing_count", "distinct_count", "sensitive")}
                  for col in columns.values()], hide_index=True, width="stretch")
    numeric = [col for col in columns.values() if col["statistics"].get("min") is not None]
    if numeric:
        col = st.selectbox("Numeric summary", numeric, format_func=lambda value: value["column_id"])
        stats = col["statistics"]
        keys = [key for key in ("min", "p05", "q1", "median", "q3", "p95", "max") if key in stats]
        bar("Observed numeric quantiles", keys, [stats[key] for key in keys], color=TEAL, key="profile-quantiles")
        with st.expander("Numeric statistics"):
            st.dataframe([{"Statistic": key, "Value": value} for key, value in stats.items()],
                         hide_index=True, width="stretch")
    with st.expander("Findings by column, category, severity and tool", expanded=True):
        column = st.selectbox("Column", ["All", *columns])
        category = st.selectbox("Category", ["All", *initial["categories"]])
        severity = st.selectbox("Severity", ["All", *initial["severity"]])
        catalog = api("GET", "/system/capabilities")["tools"]
        tool = st.selectbox("Supported tool", ["All", *(item["id"] for item in catalog)])
        review_filter = st.selectbox("Review status on page", ["All", "eligible", "review_only"])
        page = st.number_input("Findings page", min_value=1, max_value=max(1, (initial["findings"] + 24) // 25), value=1)
        params = {k: v for k, v in (("column", column), ("category", category), ("severity", severity), ("tool", tool)) if v != "All"}
        result = api("GET", endpoint, params={**params, "offset": (page - 1) * 25, "limit": 25})
        st.caption(f"{result['filtered_findings']} findings match the backend filters.")
        st.dataframe([item for item in result["issues"] if review_filter == "All" or item["review_status"] == review_filter],
                     hide_index=True, width="stretch")
    with st.expander("Profiling limitations"):
        for warning in initial["warnings"]:
            st.caption(warning)
    next_step(3, "Continue to AI Recommendations", key="quality-next")


def parse_json(raw, expected):
    try:
        value = json.loads(raw)
    except ValueError:
        raise ui_client.ApiError("Enter valid JSON before submitting.") from None
    if not isinstance(value, expected):
        raise ui_client.ApiError(f"JSON must contain a {expected.__name__}.")
    return value


def recommendations():
    header(3, "Turn profiling findings into a reviewable cleaning plan.")
    item = dataset("planning-dataset", prefer_profiled=True)
    if not item:
        return
    selected = run("planning-run", show_empty=False)
    can_plan = "execute" in st.session_state.identity["permissions"]
    if item and item["state"] != "profile_ready":
        st.info("Analyze this dataset before generating a recommendation plan.")
        next_step(1, "Open dataset analysis setup", key="recs-upload")
    if item and item["state"] == "profile_ready" and can_plan:
        parent = selected.get("parent_run_id") if selected else None
        if parent and selected["state"] == "completed":
            parent = selected["id"]
        if parent and st.checkbox("Start a separate plan from the original upload", key=f"original-{selected['id']}"):
            parent = None
        baseline = api("GET", f"/datasets/{item['id']}/summary")["profile"] if not parent else None
        if parent:
            st.caption("Planning from the previous run’s cleaned working dataset.")
        elif baseline:
            left, right = st.columns(2)
            left.metric("Data quality", score(baseline["overall_score"]))
            right.metric("Detected findings", baseline["findings"])
        allowed_live = api("GET", "/system/providers")["live_enabled"] and not st.session_state.get("local_planning_only", False)
        confirm = st.checkbox("Allow sanitized profiling context to be shared with AI providers",
                              key=f"ai-consent-{item['id']}") if allowed_live else False
        if not allowed_live:
            st.caption("This workspace uses local recommendations. No external request will be made.")
        with st.expander("Optional local cleaning recipes"):
            if st.checkbox("Choose a finding and configure a tool", key=f"show-strategies-{item['id']}"):
                strategies = api("GET", f"/runs/{parent}/findings" if parent else f"/datasets/{item['id']}/strategies")
                recipe = recipe_editor(strategies, parent or item["id"])
            else:
                recipe = (st.text_area("Validated recipe JSON", "[]", key=f"recipes-{item['id']}"), None, "{}")
            st.caption("For optional new columns, use the derive_column tool with finding ID operator-feature. "
                       "The recipe must name the source columns and a reviewed expression.")
            budget = st.number_input("Maximum affected record references", min_value=2, max_value=5000, value=500,
                                     key=f"record-budget-{item['id']}")
            iterations = st.number_input("Maximum cleaning passes", min_value=1, max_value=12, value=5,
                                         key=f"iteration-budget-{item['id']}", disabled=bool(parent))
        if st.button("Generate AI Recommendations", type="primary",
                     disabled=bool(selected and selected["state"] in PENDING | {"preview_ready", "awaiting_approval"}),
                     icon=":material/auto_awesome:"):
            queued = api("POST", f"/datasets/{item['id']}/plans", json={
                "mode": "auto", "confirm_live": confirm, "recipes": reviewed_recipes(recipe), "parent_run_id": parent,
                "affected_record_limit": budget, "iteration_limit": iterations,
            })
            st.session_state["current_run"] = queued["id"]
            st.rerun()
    if selected is None:
        st.info("No cleaning recommendations have been generated for this dataset yet.")
        return
    status(selected)
    if selected["state"] in PENDING or selected["state"] == "interrupted" and not selected["revision"]:
        return
    if selected["state"] == "failed" and not selected["revision"]:
        return
    view = api("GET", f"/runs/{selected['id']}/plan")
    origin = view.get("planning_source", view["mode"])
    st.badge({"live_ai": "Live AI", "local_fallback": "Local fallback",
              "deterministic": "Deterministic local recommendations", "manual": "Deterministic local recommendations"
              }.get(origin, origin.replace("_", " ").title()), color="green")
    if origin == "local_fallback":
        st.info("Gemini and Groq did not return an acceptable plan. The recommendations below were generated locally.")
    with st.expander("AI Engine Details"):
        st.caption(f"{view['planning_seconds']:.3f} seconds of planning · {view['generation_requests']} provider requests")
        if view["attempts"]:
            st.dataframe(view["attempts"], hide_index=True, width="stretch")
        if selected.get("profile_revision"):
            st.caption("Profile revision " + selected["profile_revision"])
    if selected["revision"] and selected["state"] in {"awaiting_approval", "preview_ready", "completed"}:
        next_step(4, "Proceed to Cleaning Workspace", key="planning-next")
    if view["decisions"]:
        proposed = [decision for decision in view["decisions"] if decision["tool"]]
        deferred = [decision for decision in view["decisions"] if not decision["tool"]]
        st.caption(f"{len(proposed)} proposed operations · {len(view['requests'])} require approval · "
                   f"{len(deferred)} findings flagged for review or context")
        for decision in proposed:
            title = decision["tool"].replace("_", " ").title()
            with st.expander(f"{title} · {decision['category'].replace('_', ' ')}"):
                st.write(decision["category"].replace("_", " ").capitalize())
                st.write(decision["rationale"])
                st.caption(f"{decision['affected_count']} affected records · Risk: {decision['risk'] or 'Not applicable'}"
                           f" · Uncertainty: {decision['uncertainty']}")
                st.caption("Alternatives: " + ", ".join(item.replace("_", " ") for item in decision["alternatives"]))
        if deferred:
            with st.expander("Findings needing context or review"):
                st.dataframe([{"Finding": item["category"].replace("_", " "), "Records": item["affected_count"],
                               "Reason": item["rationale"]} for item in deferred], hide_index=True, width="stretch")
    else:
        st.info("No compatible proposal is available. Review the finding dispositions and configure a strategy if you have verified context.")
    if view["memory"]:
        with st.expander("Relevant approved memory"):
            st.dataframe(view["memory"], hide_index=True, width="stretch")
    with st.expander("Disposition of every finding"):
        finding_table(view.get("findings", {}))
    if selected["state"] in {"awaiting_approval", "preview_ready"}:
        st.caption("Reject a proposed operation to close this plan before generating a revised one.")


def cleaning():
    header(4, "Inspect exact changes, record required reviews, and execute only the selected plan.")
    selected = run("cleaning-run")
    if selected is None:
        return
    status(selected)
    if selected["state"] in {"failed", "interrupted", "needs_review"}:
        messages = {
            "consumed_plan": "This execution authorization was already used.",
            "restart_interrupted": "The local service stopped before the run could finish.",
            "operation_failed_or_skipped": "An operation failed a check or was skipped. Review the operation results below.",
            "rule_no_longer_available": "A reusable rule used by this plan was revoked or expired.",
            "post_cleaning_evaluation_failed": "Post-cleaning validation could not be completed.",
            "export_generation_failed": "The operations ran, but the cleaned downloads could not be prepared.",
            "job_failed": "The local worker stopped unexpectedly. Check the audit events for the last recorded step.",
        }
        if message := messages.get(selected.get("code")):
            st.warning(message)
        st.info("Generate a fresh plan for this dataset to continue. Any required approvals must be recorded again.")
        next_step(3, "Generate a fresh plan", key=f"recover-{selected['id']}")
    if selected["state"] in PENDING or not selected["revision"]:
        return
    endpoint = f"/runs/{selected['id']}"
    view = api("GET", endpoint + "/plan")
    with st.expander("Operation coverage", expanded=False):
        finding_table(view.get("findings", {}))
    active = selected["state"] in {"awaiting_approval", "preview_ready"}
    can_edit = "execute" in st.session_state.identity["permissions"]
    reviews = {item["operation"]: item for item in view["reviews"]}
    requested = {item["operation_id"]: item for item in view["requests"]}
    previews = {item["operation_id"]: item for item in view.get("previews", [])}
    waiting = sum(reviews.get(op, {}).get("decision") != "approve" for op in requested)
    for col, (name, count) in zip(st.columns(3), (("Proposed operations", len(view["plan"])),
                                                  ("Require approval", len(requested)), ("Awaiting review", waiting if active else 0))):
        col.metric(name, count)
    st.caption(f"{sum(item['affected_rows'] for item in previews.values())} affected records across operations · "
               f"{sum(item['risk'] == 'high' for item in previews.values())} high-risk operations. "
               "A record can be counted by more than one operation.")
    operations = {operation["id"]: operation for operation in view["plan"]}
    choice = st.selectbox("Operation to review", list(operations), key=f"operations-{selected['id']}",
                          format_func=lambda op: f"{operations[op]['tool'].replace('_', ' ').title()} · {op}") if operations else None
    if choice:
        operation = operations[choice]
        operation_id = operation["id"]
        evidence = requested.get(operation_id)
        decision = reviews.get(operation_id, {}).get("decision")
        with st.container(border=True):
            st.subheader(operation["tool"].replace("_", " ").title())
            st.caption("Source findings: " + ", ".join(operation["issues"]))
            if operation["depends_on"]:
                st.caption("Runs after: " + ", ".join(operation["depends_on"]))
            preview = previews.get(operation_id)
            if preview:
                st.write(f"Risk **{preview['risk']}** · {preview['affected_rows']} affected records")
                names = view.get("column_names", {})

                def source_row(identifier):
                    suffix = (identifier or "").rsplit(":r", 1)[-1]
                    return int(suffix) if suffix.isascii() and suffix.isdigit() else None

                detail_labels = {"reference_index": "Reference index", "similarity": "Similarity",
                                 "factor": "Conversion factor", "source_unit": "Source unit", "target_unit": "Target unit"}
                st.dataframe([{"Source row": source_row(item.get("row_id")),
                               "Column": names.get(item.get("column_id")) or "—",
                               "Before": item.get("before"), "After": item.get("after"),
                               "Retained row": source_row(item.get("retained_row_id")),
                               **{label: item[key] for key, label in detail_labels.items() if key in item}}
                              for item in preview["evidence"]], hide_index=True, width="stretch")
                st.caption("Source row numbering includes the header. Cell contents stay masked and the preview may show safe formatting details.")
                if preview["risk"] == "low" and not preview["approval_required"]:
                    st.caption("This operation is classified as low risk. Policy allows it under your confirmation of the full plan.")
            with st.expander("Reviewed parameters"):
                st.json(operation["reviewed_parameters"])
            if evidence:
                st.caption(evidence["rationale"])
                st.caption(f"Approval status: {decision or 'pending'}")
            if active and can_edit:
                approve, reject = st.columns(2)
                if approve.button("Approve operation", key=f"approve-{operation_id}", icon=":material/check_circle:",
                                  disabled=not evidence or decision == "approve"):
                    api("POST", endpoint + f"/operations/{operation_id}/review",
                        json={"decision": "approve", "revision": selected["revision"]})
                    st.rerun()
                if reject.button("Reject operation", key=f"reject-{operation_id}", icon=":material/cancel:"):
                    api("POST", endpoint + f"/operations/{operation_id}/review",
                        json={"decision": "reject", "revision": selected["revision"]})
                    st.rerun()
    if active and can_edit:
        confirm = st.checkbox("Execute this exact reviewed plan on a working copy", key=f"confirm-{selected['id']}")
        if st.button("Execute Cleaning", type="primary", icon=":material/play_arrow:",
                     disabled=not confirm or any(reviews.get(op, {}).get("decision") != "approve" for op in requested)):
            api("POST", endpoint + "/execute", json={"revision": selected["revision"], "confirm": True})
            st.rerun()
    if selected["state"] in {"completed", "needs_review", "failed", "rolled_back"}:
        details = api("GET", endpoint + "/validation")
        findings = {}
        if details["execution"]:
            st.subheader("Operation results")
            history = api("GET", endpoint + "/history")
            outcomes = {item["operation_id"]: item for item in history["operations"]}
            result = details["execution"][0]
            st.dataframe([{"Operation": operations.get(op, {}).get("tool", op).replace("_", " ").title(),
                           "Result": state.replace("_", " ").capitalize(),
                           "Validation": (outcomes.get(op, {}).get("validation") or "unavailable").replace("_", " ")}
                          for op, state in result["statuses"].items()], hide_index=True, width="stretch")
            st.caption(f"{result['changed_cells']} changed cells · {result['removed_rows']} removed rows")
        if details["validation"]:
            st.subheader("Post-cleaning validation")
            result = details["validation"][0]
            for col, field in zip(st.columns(3), ("resolved", "remaining", "introduced")):
                col.metric(field.title(), result[field])
            st.caption(f"Validation status: {result['status'].replace('_', ' ')}")
            findings = api("GET", endpoint + "/findings")
            with st.expander("Remaining and newly detected findings", expanded=True):
                finding_table(findings)
        snap = details["rollback"]
        can_restore = bool(snap and snap["availability"] == "session_only" and selected["state"] == "completed"
                           and "restore" in st.session_state.identity["permissions"])
        if not can_restore:
            st.caption("Session rollback is unavailable for this run.")
        if st.button("Restore working snapshot", disabled=not can_restore):
            api("POST", endpoint + "/rollback", json={"revision": selected["revision"], "confirm": True})
            st.rerun()
        if selected["state"] == "completed":
            if details["follow_up_available"] and can_edit:
                with st.expander("Configure strategies for the next plan"):
                    configured = recipe_editor(findings, selected["id"])
                if st.button("Generate Next Cleaning Plan", type="primary", key=f"next-plan-{selected['id']}"):
                    queued = api("POST", f"/datasets/{selected['dataset_id']}/plans", json={
                        "mode": "auto", "parent_run_id": selected["id"],
                        "recipes": reviewed_recipes(configured),
                    })
                    st.session_state["current_run"] = queued["id"]
                    navigate(3)
            else:
                st.caption("This run reached its pass limit or its cleaned working dataset is unavailable in this session.")
            next_step(5, "Explain changes", key="cleaning-next")


def finding_table(findings):
    if not findings:
        st.info("No findings were recorded for this view.")
        return
    st.dataframe([{"Finding": value["id"], "Type": value["type"].replace("_", " "),
                   "Column": value["column"], "Affected records": value["affected_records"],
                   "Expected impact (records)": value.get("expected_affected_records"),
                   "Risk": value.get("risk") or ", ".join(sorted({
                       tool["base_risk"] for tool in value.get("tool_options", [])
                   })) or "—",
                   "Evidence": value["evidence_type"], "Disposition": value["state"].replace("_", " ").title(),
                   "Reason": value["reason"],
                   "Recommended action": value["action"], "Approval": value["approval"],
                   "Execution": value.get("execution") or "—",
                   "Dependencies": ", ".join(value.get("dependencies", []))}
                  for value in findings.values()], hide_index=True, width="stretch")


def recipe_editor(findings, key):
    options = {item["id"]: item for item in findings.values() if item["tools"]}
    choice = st.selectbox("Finding to configure", options, index=None, key=f"strategy-finding-{key}",
                          format_func=lambda item: f"{options[item]['column']} · {options[item]['type'].replace('_', ' ')}")
    recipe, parameters = None, "{}"
    if choice:
        item = options[choice]
        st.caption(item["action"])
        tool = st.selectbox("Cleaning tool", item["tools"], key=f"strategy-tool-{key}-{choice}",
                            format_func=lambda value: value.replace("_", " ").title())
        columns = st.text_input("Target column IDs", value=item["column_id"] or "", key=f"strategy-columns-{key}-{choice}",
                                help="Use comma-separated column IDs. Leave blank for a dataset-level tool.")
        parameters = st.text_area("Tool parameters (JSON)", "{}", key=f"strategy-parameters-{key}-{choice}-{tool}")
        with st.expander("Parameter reference"):
            catalog = api("GET", "/system/capabilities")["tools"]
            selected_tool = next(entry for entry in catalog if entry["id"] == tool)
            st.caption(f"{selected_tool['description']} Base risk: {selected_tool['risk']}.")
            st.json(selected_tool["parameter_schema"], expanded=False)
        recipe = {"id": "reviewed-strategy", "issue_id": choice, "tool": tool,
                  "columns": [value.strip() for value in columns.split(",") if value.strip()]}
    extra = st.text_area("Additional local recipes (JSON)", "[]", key=f"next-recipes-{key}",
                         help="Use this for multiple strategies or explicitly scoped rows. Parameters stay local.")
    return extra, recipe, parameters


def reviewed_recipes(editor):
    extra, recipe, parameters = editor
    return parse_json(extra, list) + ([{**recipe, "parameters": parse_json(parameters, dict)}] if recipe else [])


def audit_page():
    header(5, "Trace each recommendation from its profiling evidence to its recorded outcome.")
    selected = run("audit-run")
    if not selected or not selected["ledger_id"]:
        return
    endpoint = f"/runs/{selected['id']}"
    history = api("GET", endpoint + "/history")
    st.badge("Audit integrity verified" if history["integrity_verified"] else "Audit integrity check failed",
             color="green" if history["integrity_verified"] else "red", icon=":material/verified:")
    with st.expander("Dataset and column findings"):
        st.json({key: history[key] for key in ("dataset", "profile", "columns", "quality", "validation")})
    st.subheader("Operation explanations")
    if not history["operations"]:
        st.info("There are no recorded decisions for this run yet.")
    for explanation in history["operations"]:
        identifier = explanation["operation_id"]
        title = (explanation["tool"] or explanation["strategy"]).replace("_", " ").title()
        with st.expander(f"{title} · {identifier}", expanded=explanation["execution"] == "success"):
            st.markdown("**What was detected?**")
            st.write(f"{explanation['category'].replace('_', ' ').capitalize()} · {explanation['issue_id']}")
            st.markdown("**Why this approach?**")
            st.write(explanation["rationale"])
            st.caption(f"{explanation['affected_records']} affected records · "
                       f"Uncertainty: {explanation['uncertainty']} · Risk: {explanation['risk'] or 'Not applicable'}")
            st.caption("Alternatives: " + ", ".join(item.replace("_", " ") for item in explanation["alternatives"]))
            st.markdown("**Who approved it, and what happened?**")
            st.write(f"Provider: {explanation['provider']} · Model: {explanation['model']}")
            st.write(f"Human approval: {'Required' if explanation['approval_required'] else 'Not required'}"
                     f" · Decision: {explanation['approval_decision'].replace('_', ' ')}")
            st.write(explanation["outcome_explanation"])
            st.caption(f"Validation: {explanation['validation'].replace('_', ' ')} · {explanation['required_validation']}")
            st.caption("Historical rules: " + (", ".join(explanation["history"]) if explanation["history"] else "None"))
            cells = [item for item in history["masked_changes"] if item["operation_id"] == identifier]
            if cells:
                st.markdown("**Original and corrected values (masked)**")
                st.dataframe([{"Row": item["row_id"], "Column": item["column_id"], "Original": item["before"],
                               "Corrected": item["after"], "Validated": item["validation_passed"]} for item in cells],
                             hide_index=True, width="stretch")
    st.subheader("Audit events")
    col1, col2, col3 = st.columns(3)
    operation = col1.text_input("Filter operation ID")
    event = col2.text_input("Filter event type")
    use_dates = col3.checkbox("Filter by date")
    filters = {key: value for key, value in (("operation", operation), ("event", event)) if value}
    if use_dates:
        filters["date_from"] = st.date_input("From", date.today()).isoformat()
        filters["date_to"] = st.date_input("To", date.today()).isoformat()
    page = st.number_input("Audit page", min_value=1, value=1)
    result = api("GET", endpoint + "/audit", params={**filters, "offset": (page - 1) * 25, "limit": 25})
    st.caption(f"{result['total']} matching events.")
    st.dataframe(result["items"], hide_index=True, width="stretch")
    if selected["state"] == "completed":
        next_step(7, "Open reports and downloads", key="audit-next")


def memory():
    header(6, "Keep verified cleaning knowledge reusable. Approve rules separately from one-time cleaning.")
    rules = api("GET", "/rules")
    for col, state in zip(st.columns(3), ("approved", "draft", "revoked")):
        col.metric(state.title(), sum(item["state"] == state for item in rules))
    if rules:
        st.dataframe([{**{key: rule[key] for key in ("rule_id", "version", "state", "created_at", "last_used_at", "approval_ref")},
                       **rule["spec"]} for rule in rules], hide_index=True, width="stretch")
    else:
        st.info("This workspace has no reusable rules.")
    item = dataset("memory-dataset", prefer_profiled=True)
    if item and item["state"] == "profile_ready":
        path = f"/datasets/{item['id']}/rules"
        evidence = api("GET", path)
        st.subheader("Matches for the selected dataset")
        if evidence["matches"]:
            st.dataframe(evidence["matches"], hide_index=True, width="stretch")
        else:
            st.caption("No approved rules match this dataset's schema and findings.")
        if evidence["excluded"]:
            st.caption("Excluded: " + ", ".join(f"{key.replace('_', ' ')} ({total})"
                                               for key, total in evidence["excluded"].items()))
        if "manage_rules" in st.session_state.identity["permissions"]:
            with st.form("mapping-draft"):
                st.write("Create a category mapping draft")
                findings = api("GET", f"/datasets/{item['id']}/profile", params={"tool": "map_categories", "limit": 100})["issues"]
                compatible = {finding["id"]: finding for finding in findings if finding["column"]}
                if compatible:
                    issue = st.selectbox("Finding", list(compatible), format_func=lambda value:
                                         f"{compatible[value]['category'].replace('_', ' ').title()} · {compatible[value]['column']} · {value}")
                    before, after = st.columns(2)
                    old = before.text_input("Existing category code")
                    new = after.text_input("Approved category code")
                else:
                    st.caption("This dataset has no category mapping findings.")
                if st.form_submit_button("Save draft rule", disabled=not compatible):
                    if not old.strip() or not new.strip():
                        raise ui_client.ApiError("Enter both category codes.")
                    api("POST", path, json={"column": compatible[issue]["column"], "issue": issue,
                                            "mapping": {old.strip(): new.strip()}})
                    st.rerun()
    if rules and "manage_rules" in st.session_state.identity["permissions"]:
        selected = st.selectbox("Rule version to manage", rules, format_func=lambda rule: (
            f"{rule['rule_id'][:8]} · v{rule['version']} · {rule['state']}"
        ))
        states = {"draft": ("approved", "revoked"), "approved": ("deactivated", "revoked"), "deactivated": ("revoked",), "revoked": ()}
        if states[selected["state"]]:
            action = st.selectbox("Rule action", states[selected["state"]])
            confirm = st.checkbox("Confirm this separate reusable-rule decision")
            if st.button("Apply rule action", disabled=not confirm):
                api("POST", f"/rules/{selected['rule_id']}/versions/{selected['version']}/state", json={"status": action})
                st.rerun()
        with st.expander("Draft a new rule version"):
            spec = st.text_area("Complete rule specification JSON", json.dumps(selected["spec"], indent=2))
            if st.button("Save new version draft"):
                api("POST", f"/rules/{selected['rule_id']}/versions", json={"specification": parse_json(spec, dict)})
                st.rerun()


def exports():
    header(7, "Review the final quality scores and download the cleaned dataset or supporting records.")
    selected = run("export-run")
    if not selected:
        return
    status(selected)
    endpoint = f"/runs/{selected['id']}"
    if selected["state"] == "completed":
        history = api("GET", endpoint + "/history")
        if history["quality"]:
            points = history["quality"][0]
            left, right = st.columns(2)
            left.metric("Before", score(points["overall_before"]))
            right.metric("After", score(points["overall_after"]))
            if points.get("quality_excludes_new_features"):
                st.caption(f"Comparable quality excludes new derived columns. Full output score: "
                           f"{score(points.get('overall_after_all_columns'))}.")
            quality_chart(points["before"], points["after"], key="export-dimensions")
        if history["validation"]:
            for col, key in zip(st.columns(3), ("resolved", "remaining", "introduced")):
                col.metric(key.title(), history["validation"][0][key])
    complete = selected["state"] == "completed"

    def button(widget, kind, label, *, available, primary=False):
        credential = access_token()
        dataset_id = selected["dataset_id"]
        def download():
            return ui_client.request("GET", endpoint + f"/downloads/{kind}", credential,
                                     params={"dataset_id": dataset_id}, file=True)

        ext = "xlsx" if kind in {"xlsx-layout", "xlsx-table"} else "csv" if kind == "csv" else "json"
        widget.download_button(label, download, file_name=f"dataclean-{kind}.{ext}",
                               type="primary" if primary else "secondary", icon=":material/download:",
                               width="stretch", on_click="ignore", disabled=not available)

    st.subheader("Cleaned dataset")
    if not complete:
        st.caption("Dataset downloads unlock after successful execution and validation.")
    options = api("GET", endpoint + "/export-options") if complete else None
    if options and options["source_format"] == "xlsx":
        button(st, "xlsx-layout", "Download cleaned Excel — Preserve Original Layout",
               available=options["layout_available"], primary=True)
        if options["layout_reason"]:
            st.warning(options["layout_reason"])
        for note in options["notes"]:
            st.caption(note)
        st.caption("Standard Table Format exports the cleaned data only. Original worksheets, layout, and live formulas are excluded.")
    left, right = st.columns(2)
    button(left, "csv", "Download cleaned CSV", available=complete)
    button(right, "xlsx-table", "Download cleaned Excel — Standard Table Format", available=complete,
           primary=not options or options["source_format"] == "csv")
    st.subheader("Reports")
    for index, (kind, label) in enumerate({
        "profile": "Data quality report", "quality": "Before-and-after comparison", "plan": "AI recommendation report",
        "decisions": "Explainable AI report", "audit": "Masked audit history", "changes": "Masked change history",
        "summary": "Run summary",
    }.items()):
        if index % 2 == 0:
            columns = st.columns(2)
        button(columns[index % 2], kind, label, available=complete or (
            kind == "plan" and bool(selected["revision"])
        ) or (selected["state"] == "rolled_back" and kind not in {"csv", "xlsx"}))
    storage = api("GET", "/system/storage")
    if storage["cloud_opt_in_enabled"] and selected["state"] == "completed" and "sync" in st.session_state.identity["permissions"]:
        confirm = st.checkbox("Authorize sanitized run-summary synchronization for this run")
        if st.button("Synchronize summary", disabled=not confirm):
            st.json(api("POST", endpoint + "/sync", json={"revision": selected["revision"], "confirm": True}))


def settings():
    with st.sidebar.expander("System settings"):
        providers = api("GET", "/system/providers")
        storage = api("GET", "/system/storage")
        st.caption(f"SQLite: {storage['sqlite']} · Astra configured: {'Yes' if storage['astra_configured'] else 'No'}")
        st.caption(f"Live planning: {'Enabled' if providers['live_enabled'] else 'Disabled'}")
        st.toggle("Local-only planning", key="local_planning_only")
        for entry in providers["models"]:
            st.caption(f"{entry['model']} · {entry['generation'].replace('_', ' ')}")
        if providers["checked_at"]:
            st.caption(f"Last model check: {providers['checked_at']}")
        st.caption("32 MiB upload · 100,000 rows · Local jobs")
        st.caption(f"Cloud sync: {'Opt-in available' if storage['cloud_opt_in_enabled'] else 'Disabled'}")


def main():
    st.set_page_config(page_title="DataClean AI", page_icon=":material/analytics:",
                       layout="wide", initial_sidebar_state="expanded")
    brand()
    local = ui_client.local_mode()
    if local:
        try:
            session = ui_client.local_session(st.get_option("server.address"))
            identity = ui_client.request("GET", "/me", session.token.get_secret_value())
            if identity["workspace"] != session.workspace or "execute" not in identity["permissions"]:
                raise ui_client.ApiError("The backend and dashboard are using different workspace settings.")
            st.session_state["identity"] = identity
        except ui_client.ApiError as exc:
            header(0, "The dashboard is waiting for its local backend.")
            st.error(str(exc))
            st.button("Retry local connection", icon=":material/refresh:")
            return
    elif "access" not in st.session_state:
        st.title("Explainable Data Cleaning")
        st.write("Sign in with a provisioned token for your local workspace.")
        with st.form("login"):
            token = st.text_input("Local access token", type="password")
            if st.form_submit_button("Sign in", type="primary"):
                try:
                    identity = ui_client.request("GET", "/me", token.strip())
                except ui_client.ApiError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["access"], st.session_state["identity"] = token.strip(), identity
                    st.rerun()
        return
    st.sidebar.caption(f"Workspace · {st.session_state.identity['workspace']}")
    if not local and st.sidebar.button("Sign out"):
        st.session_state.clear()
        st.rerun()
    if "next_page" in st.session_state:
        st.session_state["navigation"] = st.session_state.pop("next_page")
    page = st.sidebar.radio("Workspace navigation", PAGES, key="navigation", label_visibility="collapsed",
                            format_func=lambda label: f":material/{ICONS[label]}: {label}")
    handlers = (overview, upload_page, data_quality, recommendations, cleaning, audit_page, memory, exports)
    try:
        items = api("GET", "/datasets")
        if items:
            index = {item["id"]: item for item in items}
            totals = Counter(item["name"] for item in items)
            seen = Counter()
            labels = {}
            for entry in reversed(items):
                name = entry["name"]
                seen[name] += 1
                labels[entry["id"]] = f"{name} · upload {seen[name]}" if totals[name] > 1 else name
            active = st.session_state.get("current_dataset")
            if active not in index:
                active = next((item["id"] for item in items if item["state"] == "profile_ready"), items[0]["id"])
            if st.session_state.get("active_dataset_widget") != active:
                st.session_state["active_dataset_widget"] = active

            def change_dataset():
                st.session_state["current_dataset"] = st.session_state["active_dataset_widget"]
                st.session_state.pop("current_run", None)
                st.session_state.pop("download", None)

            chosen = st.sidebar.selectbox("Active dataset", list(index), key="active_dataset_widget",
                                          format_func=labels.__getitem__, on_change=change_dataset)
            item = index[chosen]
            st.session_state["current_dataset"], st.session_state["active_dataset"] = chosen, item
            st.caption(f"{item['name']} · {item['metadata']['rows']:,} records · {item['metadata']['columns']} columns · "
                       f"{item['state'].replace('_', ' ')}")
        else:
            st.session_state.pop("active_dataset", None)
            st.session_state.pop("current_dataset", None)
        handlers[PAGES.index(page)]()
        settings()
    except ui_client.ApiError as exc:
        st.error(str(exc))


if __name__ == "__main__":
    main()
