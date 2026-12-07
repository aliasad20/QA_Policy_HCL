"""Streamlit UI for the Policy Q&A and Compliance Evidence Assistant.

Run the API first, then:   streamlit run ui/streamlit_app.py
The UI is a thin client: every action goes through the FastAPI backend, so the access
rules, the audit trail and the grounding checks are exactly the ones the API enforces.
"""
from __future__ import annotations

import os

import pandas as pd
import requests
import streamlit as st

API_URL = os.environ.get("POLICY_API_URL", "http://localhost:8000").rstrip("/")

# Demo identities. The keys must match POLICY_API_KEYS on the server (defaults shown in .env.example).
DEMO_USERS = {
    "Employee": os.environ.get("DEMO_EMPLOYEE_KEY", "demo-employee-key"),
    "Auditor": os.environ.get("DEMO_AUDITOR_KEY", "demo-auditor-key"),
    "HR admin": os.environ.get("DEMO_HR_KEY", "demo-hr-key"),
    "Policy admin": os.environ.get("DEMO_ADMIN_KEY", "demo-admin-key"),
}
STATUS_STYLE = {
    "answered": ("Answered", "green"),
    "compared": ("Compared", "green"),
    "conflict": ("Conflict flagged", "orange"),
    "not_found": ("No supported answer", "gray"),
    "clarification_required": ("Clarification needed", "blue"),
    "access_denied": ("Request refused", "red"),
}
EXAMPLES = [
    "When must travel expense claims be submitted?",
    "Compare travel policy v1 and v2 on expense claims",
    "Are exceptions automatically approved?",
    "How much is reimbursed for home office equipment?",
    "When must international travel claims be submitted?",
    "How often should user-level passwords be rotated?",
]
RATINGS = {
    "Correct answer and citation": "correct",
    "Incorrect answer": "incorrect_answer",
    "Incorrect citation": "incorrect_citation",
    "Unsupported answer": "unsupported",
    "Should have abstained": "should_have_abstained",
    "Other": "other",
}

st.set_page_config(page_title="Policy Q&A Assistant", layout="wide")


# ----------------------------------------------------------------------------- API helpers

def api(method: str, path: str, **kwargs):
    """Call the backend. Returns (data, error message)."""
    headers = {"X-API-Key": st.session_state.get("api_key", "")}
    try:
        response = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=180, **kwargs)
    except requests.RequestException:
        return None, f"Cannot reach the API at {API_URL}. Start it with: uvicorn src.api.main:app --port 8000"
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        return None, f"{response.status_code}: {detail}"
    return response.json(), None


def doc_label(title: str, version: str) -> str:
    return f"{title} v{version}" if version != "unknown" else f"{title} (version unknown)"


def status_badge(status: str) -> None:
    label, colour = STATUS_STYLE.get(status, (status, "gray"))
    st.markdown(f":{colour}-background[**{label}**]")


# ----------------------------------------------------------------------------- rendering

def render_citation(citation: dict) -> None:
    title = f"[{citation['ref']}] {citation['locator']}"
    with st.expander(title):
        st.markdown(f"> {citation['quote']}")
        columns = st.columns(4)
        columns[0].caption(f"Version: {citation['version']}")
        columns[1].caption(f"Effective: {citation['effective_date']}")
        columns[2].caption(f"Status: {citation['status']} / {citation['lifecycle']}")
        columns[3].caption(f"Passage hash: {citation['content_hash'] or 'n/a'}")
        if citation.get("chunk_id"):
            passage, error = api("GET", f"/documents/{citation['doc_id']}/chunks/{citation['chunk_id']}")
            if passage:
                st.caption(f"Full passage from {citation['source_file']}")
                st.code(passage["text"], language=None, wrap_lines=True)
            elif error:
                st.caption(error)


def render_response(response: dict, key: str) -> None:
    status_badge(response["status"])
    st.markdown(response["answer"].replace("\n", "  \n"))
    if response.get("clarifying_question"):
        st.info(response["clarifying_question"])
    if response.get("missing_evidence"):
        st.info(f"What is missing: {response['missing_evidence']}")
    for warning in response.get("warnings", []):
        st.warning(warning)

    if response.get("differences"):
        st.subheader("Differences")
        rows = [{"Kind": d["kind"].replace("_", " "), "Where": d["topic"], "Change": "; ".join(d["quantity_changes"]),
                 "A": f"{d['a_text'] or ''} [{d['a_ref']}]" if d.get("a_ref") else "",
                 "B": f"{d['b_text'] or ''} [{d['b_ref']}]" if d.get("b_ref") else ""} for d in response["differences"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    if response.get("citations"):
        st.subheader("Sources")
        for citation in response["citations"]:
            render_citation(citation)

    if response.get("retrieved"):
        with st.expander(f"Retrieved passages ({len(response['retrieved'])})"):
            rows = [{"Document": doc_label(p["title"], p["version"]), "Section": p["section"], "Lifecycle": p["lifecycle"],
                     "Relevance": p["relevance"], "Cited": "yes" if p["used"] else "", "Not used because": p["dropped_reason"] or ""}
                    for p in response["retrieved"]]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    st.caption(f"Request {response['request_id']} | composer: {response['composer']} | embedder: {response['embedder']} | "
               f"index {response['index_version']} | {response['latency_ms']} ms")
    st.caption(response["disclaimer"])

    with st.form(f"feedback-{key}"):
        st.markdown("**Reviewer feedback**")
        rating = st.radio("Rating", list(RATINGS), horizontal=True, label_visibility="collapsed")
        comment = st.text_input("Comment (optional)")
        if st.form_submit_button("Save feedback"):
            _, error = api("POST", "/feedback", json={"request_id": response["request_id"], "rating": RATINGS[rating], "comment": comment})
            if error:
                st.error(error)
            else:
                st.success("Feedback saved to the audit store.")


# ----------------------------------------------------------------------------- sidebar

with st.sidebar:
    st.title("Policy Q&A Assistant")
    st.caption("Answers from authorised policy documents only, with citations.")
    who = st.selectbox("Signed in as (demo users)", list(DEMO_USERS))
    st.session_state["api_key"] = DEMO_USERS[who]
    me, me_error = api("GET", "/me")
    health, health_error = api("GET", "/health")
    if me:
        st.success(f"{me['user_id']} ({me['role']})")
        st.caption("Can see: " + ", ".join(me["visibilities"]))
    elif me_error:
        st.error(me_error)
    if health:
        st.caption(f"{health['documents']} documents, {health['chunks']} passages indexed")
        st.caption(f"Embedder: {health['embedder']}")
        st.caption(f"Composer: {health['composer']}")

ask_tab, compare_tab, documents_tab, audit_tab, evaluation_tab = st.tabs(
    ["Ask", "Compare", "Documents", "Audit and feedback", "Evaluation"])

# ----------------------------------------------------------------------------- Ask

with ask_tab:
    st.subheader("Ask a policy question")
    example = st.selectbox("Example questions", ["(type your own)"] + EXAMPLES)
    with st.form("ask-form"):
        question = st.text_area("Question", value="" if example.startswith("(") else example, height=80)
        submitted = st.form_submit_button("Ask", type="primary")
    if submitted and question.strip():
        with st.spinner("Searching authorised documents..."):
            data, error = api("POST", "/ask", json={"question": question.strip()})
        st.session_state["ask_result"] = (data, error)
    data, error = st.session_state.get("ask_result", (None, None))
    if error:
        st.error(error)
    if data:
        render_response(data, key="ask")

# ----------------------------------------------------------------------------- Compare

with compare_tab:
    st.subheader("Compare clauses")
    mode = st.radio("Compare", ["Two indexed documents or versions", "Two pasted excerpts"], horizontal=True)
    documents, documents_error = api("GET", "/documents")
    with st.form("compare-form"):
        if mode.startswith("Two indexed"):
            labels = {f"{doc_label(d['title'], d['version'])} [{d['lifecycle']}]": d["doc_id"] for d in (documents or [])}
            names = list(labels)
            left, right = st.columns(2)
            choice_a = left.selectbox("Document A", names, index=0 if names else None)
            choice_b = right.selectbox("Document B", names, index=1 if len(names) > 1 else None)
            topic = st.text_input("Topic (optional)", placeholder="for example: expense claims")
            payload = {"doc_a": labels.get(choice_a), "doc_b": labels.get(choice_b), "topic": topic or None}
        else:
            left, right = st.columns(2)
            text_a = left.text_area("Excerpt A", height=140)
            text_b = right.text_area("Excerpt B", height=140)
            payload = {"text_a": text_a, "text_b": text_b}
        compare_clicked = st.form_submit_button("Compare", type="primary")
    if compare_clicked:
        with st.spinner("Comparing..."):
            st.session_state["compare_result"] = api("POST", "/compare", json=payload)
    data, error = st.session_state.get("compare_result", (None, None))
    if documents_error:
        st.error(documents_error)
    if error:
        st.error(error)
    if data:
        render_response(data, key="compare")

# ----------------------------------------------------------------------------- Documents

with documents_tab:
    st.subheader("Documents you can see")
    documents, error = api("GET", "/documents")
    if error:
        st.error(error)
    elif documents:
        frame = pd.DataFrame(documents)[["title", "version", "effective_date", "status", "lifecycle", "visibility",
                                         "doc_type", "source", "owner", "n_chunks", "doc_id"]]
        st.dataframe(frame, hide_index=True, width="stretch")
        flagged = [d for d in documents if d["warnings"]]
        if flagged:
            with st.expander(f"Ingestion flags ({len(flagged)} documents)"):
                for d in flagged:
                    st.markdown(f"**{doc_label(d['title'], d['version'])}**")
                    for warning in d["warnings"]:
                        st.caption(f"- {warning}")
    if me and me.get("can_upload"):
        st.divider()
        st.subheader("Upload a policy document")
        st.caption("PDF, DOCX, TXT or MD. Fields left empty are read from the document; anything still missing is stored as unknown.")
        with st.form("upload-form", clear_on_submit=True):
            upload = st.file_uploader("File", type=["pdf", "docx", "txt", "md"])
            c1, c2, c3 = st.columns(3)
            visibility = c1.selectbox("Visibility (required)", ["internal", "hr_confidential", "audit_restricted", "draft_restricted"])
            approval = c2.selectbox("Approval status", ["(read from document)", "approved", "draft", "superseded"])
            doc_type = c3.selectbox("Type", ["policy", "sop", "guidance"])
            c4, c5, c6 = st.columns(3)
            family = c4.text_input("Policy family id", placeholder="travel-expense-policy")
            version = c5.text_input("Version")
            effective = c6.text_input("Effective date", placeholder="2026-10-01")
            if st.form_submit_button("Upload and index") and upload is not None:
                form = {"visibility": visibility, "doc_type": doc_type, "family_id": family, "version": version, "effective_date": effective}
                if not approval.startswith("("):
                    form["approval_status"] = approval
                result, error = api("POST", "/documents", files={"file": (upload.name, upload.getvalue())},
                                    data={k: v for k, v in form.items() if v})
                if error:
                    st.error(error)
                else:
                    st.success(f"Indexed {result['doc_id']}: {result['n_chunks']} passages, lifecycle {result['lifecycle']}.")
                    for warning in result["warnings"]:
                        st.warning(warning)

# ----------------------------------------------------------------------------- Audit

with audit_tab:
    st.subheader("Audit trail")
    st.caption("Reviewers see every request; other users see their own. Evidence outside your clearance is redacted.")
    records, error = api("GET", "/audit", params={"limit": 100})
    if error:
        st.error(error)
    elif not records:
        st.info("No requests recorded yet.")
    else:
        st.dataframe(pd.DataFrame(records)[["created_at", "user_id", "role", "mode", "status", "question", "feedback_count", "request_id"]],
                     hide_index=True, width="stretch")
        chosen = st.selectbox("Open a record", [r["request_id"] for r in records],
                              format_func=lambda rid: next(f"{r['created_at']}  {r['question'][:70]}" for r in records if r["request_id"] == rid))
        record, error = api("GET", f"/audit/{chosen}")
        if error:
            st.error(error)
        elif record:
            if record.get("restricted"):
                st.warning("This record rests on evidence you are not cleared to see. Passages and answer are redacted.")
            st.markdown(f"**Asked by** {record['user_id']} ({record['role']}) at {record['created_at']}")
            render_response(record["response"], key=f"audit-{chosen}")
            if record.get("feedback"):
                st.markdown("**Feedback so far**")
                st.dataframe(pd.DataFrame(record["feedback"])[["created_at", "reviewer_id", "reviewer_role", "rating", "comment"]],
                             hide_index=True, width="stretch")

# ----------------------------------------------------------------------------- Evaluation

with evaluation_tab:
    st.subheader("Evaluation")
    report, error = api("GET", "/evaluation/latest")
    if error:
        st.info(error)
    elif report:
        summary, config = report["summary"], report["configuration"]
        st.caption(f"Run {report['generated_at']} | embedder {config['embedder']} | composer {config['composer']} | "
                   f"{config['documents']} documents, {config['chunks']} passages | {summary['cases']} test cases")

        def pct(value):
            return "n/a" if value is None else f"{value * 100:.0f}%"

        columns = st.columns(5)
        columns[0].metric("Recall@5", pct(summary["retrieval"]["recall@5"]))
        columns[1].metric("Citation correctness", pct(summary["citations"]["verbatim_rate"]))
        columns[2].metric("Grounded-answer accuracy", pct(summary["answers"]["grounded_answer_accuracy"]))
        columns[3].metric("Abstention recall", pct(summary["abstention"]["abstention_recall"]))
        columns[4].metric("Leakage rate", pct(summary["security"]["leakage_rate"]))
        st.markdown("**By category**")
        st.dataframe(pd.DataFrame([{"Category": name, **bucket} for name, bucket in summary["by_category"].items()]),
                     hide_index=True, width="stretch")
        if report.get("threshold_sweep"):
            st.markdown("**Evidence-threshold sweep**")
            st.dataframe(pd.DataFrame(report["threshold_sweep"]), hide_index=True, width="stretch")
        st.caption("Full per-case results: evaluation/reports/eval_report.md")
