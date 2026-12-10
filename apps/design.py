"""Static styling and guided navigation for the Streamlit workspace."""
import streamlit as st

PAGES = (
    "Overview Dashboard", "Dataset Upload", "Data Quality Analysis", "AI Recommendations",
    "Cleaning Workspace", "Explainable AI", "Agent Memory", "Reports and Downloads",
)
ICONS = dict(zip(PAGES, ("dashboard", "upload_file", "analytics", "auto_awesome", "tune",
                        "fact_check", "library_books", "download"), strict=True))
WORKFLOW = (1, 2, 3, 4, 5, 7)
WORKFLOW_LABELS = ("Upload", "Analyze", "Recommend", "Review & clean", "Explain", "Download")

STYLE = """
<style>
:root { --dc-ink:#142840; --dc-muted:#53667c; --dc-border:#dce6ee; --dc-accent:#087977; }
.stApp { background:#f4f7fb; }
[data-testid="stSidebar"] { background:#102239; border-right:1px solid #223b54; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] { color:#e4eef9; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color:#bacde0; }
[data-testid="stSidebar"] [data-testid="stRadio"] label { padding:.52rem .48rem; border-radius:.55rem; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) {
    background:#244761; box-shadow:inset 3px 0 #4cd3bf;
}
[data-testid="stSidebar"] [data-testid="stRadio"] label:hover { background:#1c3850; }
[data-testid="stHeader"] { background:transparent; }
[data-testid="stToolbar"], #MainMenu, footer { visibility:hidden; }
.main .block-container, [data-testid="stMainBlockContainer"] {
    max-width:1360px; padding-top:2.7rem; padding-bottom:2rem;
}
.st-key-hero {
    background:linear-gradient(110deg,#fff 35%,#eaf5fa);
    border:1px solid var(--dc-border); border-top:4px solid #168987;
    border-radius:1rem; padding:1rem 1.35rem .95rem; margin-bottom:.2rem;
}
.st-key-hero h1 { font-size:clamp(1.85rem, 3.4vw, 2.7rem); letter-spacing:-.04em;
    color:var(--dc-ink); margin:0; padding-top:.12rem; }
.st-key-hero p { color:var(--dc-muted); }
[data-testid="stMetric"] { background:#fff; border:1px solid var(--dc-border);
    border-radius:.8rem; padding:.75rem .95rem; min-height:6.5rem;
    box-shadow:0 2px 6px rgba(15,38,65,.04); }
[data-testid="stMetricValue"] { letter-spacing:-.035em; color:var(--dc-ink); }
[data-testid="stVerticalBlockBorderWrapper"] { background:#fff; border-radius:.8rem; }
[data-testid="stFileUploaderDropzone"] { background:#f5fbff !important; border:1px dashed #69a6b8;
    min-height:8rem; border-radius:.8rem; }
.dc-flow { display:flex; gap:.42rem; flex-wrap:wrap; align-items:center; margin:.35rem 0 .8rem; }
.dc-step { display:inline-flex; align-items:center; gap:.36rem; border:1px solid #d9e5ef;
    background:#fff; color:#465e74; padding:.30rem .64rem; border-radius:999px; font-size:.82rem; }
.dc-step b { font-variant-numeric:tabular-nums; font-weight:700; }
.dc-step.current { background:#dff4f0; border-color:#79bdb4; color:#11605e; font-weight:700; }
.dc-brand { display:flex; gap:.65rem; align-items:center; margin:.3rem 0 .2rem; color:#f2f7ff; font-size:1.4rem; font-weight:750; }
.dc-brand-mark { background:#146f73; color:white; border-radius:.55rem; width:2rem; height:2rem;
    display:inline-grid; place-items:center; font-size:.83rem; letter-spacing:.03em; }
@media(max-width:700px) {
    [data-testid="stMainBlockContainer"] { padding:2.2rem .9rem 1.4rem; }
    .st-key-hero { padding:.85rem; }
    [data-testid="stMetric"] { min-height:5rem; padding:.55rem; }
}
</style>
"""


def brand():
    st.html(STYLE)
    st.sidebar.html('<div class="dc-brand"><span class="dc-brand-mark">DC</span>DataClean AI</div>')


def header(index, description):
    with st.container(key="hero"):
        st.title(PAGES[index])
        st.write(description)
    current = WORKFLOW.index(index) if index in WORKFLOW else -1
    steps = "".join(
        f'<span class="dc-step{" current" if pos == current else ""}"'
        f'{" aria-current=step" if pos == current else ""}><b>{pos + 1:02}</b>{label}</span>'
        for pos, label in enumerate(WORKFLOW_LABELS)
    )
    st.html(f'<nav class="dc-flow" aria-label="Cleaning workflow">{steps}</nav>')


def go(index):
    st.session_state["next_page"] = PAGES[index]
    st.rerun()


def next_step(index, text, *, key):
    if st.button(text, type="primary", icon=":material/arrow_forward:", key=key):
        go(index)
