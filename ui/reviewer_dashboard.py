"""Streamlit reviewer dashboard backed by the authenticated HTTP interface."""

from __future__ import annotations

from typing import Any

import streamlit as st

from ui.api_client import APIClient


STATUS_FILTERS = {
    "All applications": None,
    "Ready for review": "ready_for_review",
    "Needs follow-up": "needs_follow_up",
    "Draft": "draft",
}


def _session_key(name: str) -> str:
    return f"reviewer_{name}"


def _clear_session() -> None:
    for key in (
        _session_key("token"),
        _session_key("user"),
        _session_key("selected_application"),
    ):
        st.session_state.pop(key, None)


def _client(base_url: str) -> APIClient:
    return APIClient(
        base_url=base_url,
        access_token=st.session_state.get(_session_key("token")),
    )


def _recommendation_color(recommendation: str | None) -> str:
    return {
        "shortlist": "🟢",
        "review": "🟡",
        "reject": "🔴",
    }.get(recommendation or "", "⚪")


def _summary_table(applications: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "Application": item.get("application_id", ""),
            "Status": item.get("status", "").replace("_", " ").title(),
            "Recommendation": (
                f"{_recommendation_color(item.get('latest_review_recommendation'))} "
                f"{item.get('latest_review_recommendation') or 'Not reviewed'}"
            ),
            "Score": (
                f"{item['latest_review_score']:.1f}/{item['latest_review_maximum']:.1f}"
                if item.get("latest_review_score") is not None
                and item.get("latest_review_maximum") is not None
                else "—"
            ),
            "Updated": item.get("updated_at", ""),
        }
        for item in applications
    ]


def _render_login(base_url: str) -> APIClient | None:
    st.title("🧭 Reviewer dashboard")
    st.caption("Organization-scoped queue, evidence review, and defensible shortlist.")
    with st.form("reviewer_login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")
    if submitted:
        if not username or not password:
            st.error("Enter both username and password.")
        else:
            try:
                client = APIClient(base_url)
                response = client.login(username, password)
                user = response["user"]
                if user["role"] not in {"reviewer", "admin"}:
                    st.error("This dashboard is available to reviewers and admins only.")
                else:
                    st.session_state[_session_key("token")] = response["access_token"]
                    st.session_state[_session_key("user")] = user
                    st.rerun()
            except RuntimeError as error:
                st.error(f"Sign-in failed: {error}")
    return None


def _render_review_detail(client: APIClient, application_id: str) -> None:
    st.subheader(f"Application: {application_id}")
    try:
        application = client.get_application(application_id)
        reviews = client.get_reviews(application_id).get("reviews", [])
    except RuntimeError as error:
        st.error(f"Could not load application detail: {error}")
        return

    evidence = application.get("evidence", {})
    established = sum(
        entry.get("status") == "established"
        for entry in evidence.values()
        if isinstance(entry, dict)
    )
    total_fields = len(evidence)
    left, right = st.columns(2)
    left.metric("Workflow status", application.get("status", "").replace("_", " ").title())
    right.metric("Established fields", f"{established}/{total_fields}")

    if not reviews:
        st.info("This application has not been reviewed yet.")
        return

    latest = reviews[-1].get("result", {})
    score_col, recommendation_col, variant_col = st.columns(3)
    score_col.metric(
        "Score",
        f"{latest.get('total_score', 0):g}/{latest.get('maximum_score', 0):g}",
    )
    recommendation_col.metric(
        "Recommendation",
        f"{_recommendation_color(latest.get('recommendation'))} "
        f"{latest.get('recommendation', 'unknown').title()}",
    )
    variant_col.metric("Grid variant", latest.get("variant", "unknown"))
    st.info(latest.get("justification", "No justification recorded."))

    exclusions = latest.get("exclusions", [])
    contradictions = latest.get("contradictions", [])
    questions = latest.get("open_questions", [])
    tabs = st.tabs(["Criterion scores", "Contradictions & exclusions", "Site-visit questions"])
    with tabs[0]:
        for criterion in latest.get("criterion_scores", []):
            st.markdown(
                f"**{criterion.get('name')}** — "
                f"{criterion.get('score', 0):g}/{criterion.get('maximum', 0):g}"
            )
            st.progress(
                min(
                    1.0,
                    criterion.get("score", 0) / criterion.get("maximum", 1),
                )
            )
            st.caption(criterion.get("reason", ""))
            fields = ", ".join(criterion.get("evidence_fields", [])) or "No established fields"
            st.caption(f"Evidence fields: {fields}")
    with tabs[1]:
        if exclusions:
            st.error("Exclusions")
            for exclusion in exclusions:
                st.markdown(f"- **{exclusion.get('code')}**: {exclusion.get('message')}")
        if contradictions:
            st.warning("Contradictions")
            for contradiction in contradictions:
                st.markdown(
                    f"- **{contradiction.get('code')}**: "
                    f"{contradiction.get('message')}"
                )
        if not exclusions and not contradictions:
            st.success("No exclusions or contradictions recorded.")
    with tabs[2]:
        if questions:
            for question in questions:
                st.checkbox(question, key=f"site_visit_{application_id}_{question}")
        else:
            st.success("No open site-visit questions.")

    with st.expander("Evidence snapshot"):
        st.json(evidence)


def render_reviewer_dashboard() -> None:
    """Render the complete reviewer workflow as a Streamlit page."""

    base_url = st.sidebar.text_input(
        "Reviewer API URL",
        value="http://localhost:8000",
        help="URL of the FastAPI application.",
    )
    if st.session_state.get(_session_key("token")) is None:
        _render_login(base_url)
        return

    user = st.session_state.get(_session_key("user"), {})
    st.sidebar.success(f"Signed in as {user.get('username', 'reviewer')}")
    st.sidebar.caption(f"Organization: {user.get('organization_id', 'unknown')}")
    if st.sidebar.button("Sign out", key="reviewer_sign_out"):
        _clear_session()
        st.rerun()

    client = _client(base_url)
    st.title("🧭 Reviewer dashboard")
    st.caption("Ranked queue with transparent evidence, contradictions, and site-visit questions.")
    filter_label = st.selectbox("Application queue", list(STATUS_FILTERS))
    limit = st.slider("Applications to load", min_value=1, max_value=100, value=25)
    status_filter = STATUS_FILTERS[filter_label]

    try:
        response = client.list_applications(status=status_filter, limit=limit)
        applications = response.get("applications", [])
    except RuntimeError as error:
        st.error(f"Could not load reviewer queue: {error}")
        return

    shortlist_count = sum(
        item.get("latest_review_recommendation") == "shortlist"
        for item in applications
    )
    reviewed_count = sum(item.get("latest_review_recommendation") is not None for item in applications)
    metric_a, metric_b, metric_c = st.columns(3)
    metric_a.metric("Applications", len(applications))
    metric_b.metric("Reviewed", reviewed_count)
    metric_c.metric("Current shortlist", shortlist_count)

    if not applications:
        st.info("No applications match this queue filter.")
        return

    st.dataframe(_summary_table(applications), use_container_width=True, hide_index=True)
    application_ids = [item["application_id"] for item in applications]
    selected_ids = st.multiselect(
        "Select applications for a batch review",
        application_ids,
        default=application_ids,
    )
    batch_col, detail_col = st.columns(2)
    with batch_col:
        shortlist_size = st.number_input(
            "Shortlist size",
            min_value=1,
            max_value=max(1, len(selected_ids)),
            value=min(5, max(1, len(selected_ids))),
        )
        if st.button("Run batch review", type="primary", disabled=not selected_ids):
            try:
                result = client.batch_review(
                    application_ids=selected_ids,
                    shortlist_size=int(shortlist_size),
                )
                st.session_state[_session_key("batch_result")] = result
            except RuntimeError as error:
                st.error(f"Batch review failed: {error}")
    with detail_col:
        selected_detail = st.selectbox("Inspect application", application_ids)
        if st.button("Load evidence and review detail"):
            st.session_state[_session_key("selected_application")] = selected_detail

    batch_result = st.session_state.get(_session_key("batch_result"))
    if batch_result:
        st.subheader("Ranked shortlist")
        ranked = batch_result.get("ranked_results", [])
        st.dataframe(
            [
                {
                    "Rank": index,
                    "Application": item.get("application_id"),
                    "Recommendation": item.get("recommendation"),
                    "Score": f"{item.get('total_score', 0):g}/{item.get('maximum_score', 0):g}",
                    "Eligible": item.get("eligible"),
                    "Justification": item.get("justification"),
                }
                for index, item in enumerate(ranked, start=1)
            ],
            use_container_width=True,
            hide_index=True,
        )
        shortlist = batch_result.get("shortlist", [])
        if shortlist:
            st.success(
                "Shortlist: "
                + ", ".join(item.get("application_id", "") for item in shortlist)
            )

    selected_application = st.session_state.get(_session_key("selected_application"))
    if selected_application:
        _render_review_detail(client, selected_application)
