from __future__ import annotations

from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from dashboard_data import (
    COMPONENT_LABELS,
    area_rows,
    build_summary,
    component_breakdown,
    get_engineer,
    leaderboard_rows,
    load_dashboard_data,
    top_pr_rows,
)


ROOT = Path(__file__).parent
DATA_PATH = ROOT / "data" / "impact_scores.json"


@st.cache_data(show_spinner=False)
def cached_data(path: str) -> dict:
    return load_dashboard_data(path)


def score_gap(engineers: list[dict], index: int) -> str:
    if index + 1 >= len(engineers):
        return "last in top 5"
    gap = engineers[index]["weightedScore"] - engineers[index + 1]["weightedScore"]
    return f"+{gap:.2f} vs next"


def strongest_component(engineer: dict) -> str:
    components = engineer.get("components") or {}
    best_key = max(
        components,
        key=lambda key: (components.get(key) or {}).get("weightedPoints", 0),
        default="shipped",
    )
    return COMPONENT_LABELS.get(best_key, best_key)


def top_areas(engineer: dict, limit: int = 2) -> str:
    rows = area_rows(engineer)[:limit]
    if not rows:
        return "no dominant area"
    return ", ".join(f"{row['Area']} ({row['Raw impact']:.1f})" for row in rows)


def inject_css() -> None:
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.8rem;
            padding-bottom: 2rem;
        }
        div[data-testid="stMetric"] {
            border: 1px solid #e8e8e8;
            border-radius: 8px;
            padding: 0.8rem 0.9rem;
            background: #fff;
        }
        div[data-testid="stMetricValue"] {
            font-size: 1.75rem;
        }
        .small-muted {
            color: #666;
            font-size: 0.9rem;
        }
        .pr-line {
            border-top: 1px solid #eee;
            padding: 0.65rem 0;
        }
        .pr-meta {
            color: #666;
            font-size: 0.85rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_top_five(engineers: list[dict]) -> None:
    st.subheader("Top 5 Impact")
    cols = st.columns(5)
    for index, engineer in enumerate(engineers[:5]):
        with cols[index]:
            st.metric(
                label=f"#{index + 1} {engineer['login']}",
                value=f"{engineer['weightedScore']:.2f}",
                delta=score_gap(engineers[:5], index),
                delta_color="normal",
            )
            st.caption(f"{engineer['prsAuthored']} PRs · {strongest_component(engineer)}")


def render_leaderboard(data: dict, top_n: int) -> None:
    rows = leaderboard_rows(data, limit=top_n)
    frame = pd.DataFrame(rows)

    chart = (
        alt.Chart(frame)
        .mark_bar(cornerRadiusEnd=3)
        .encode(
            x=alt.X("Score:Q", scale=alt.Scale(domain=[0, 100]), title="Weighted impact score"),
            y=alt.Y("Engineer:N", sort="-x", title=None),
            color=alt.Color("Score:Q", scale=alt.Scale(scheme="tealblues"), legend=None),
            tooltip=["Rank", "Engineer", "Score", "PRs", "Shipped", "Risk / complexity", "Reliability", "Delivery"],
        )
        .properties(height=max(260, 24 * len(frame)))
    )
    st.altair_chart(chart, width="stretch")

    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        column_config={
            "Score": st.column_config.NumberColumn("Score", format="%.2f"),
            "Shipped": st.column_config.NumberColumn("Shipped", format="%.2f"),
            "Risk / complexity": st.column_config.NumberColumn("Risk / complexity", format="%.2f"),
            "Reliability": st.column_config.NumberColumn("Reliability", format="%.2f"),
            "Delivery": st.column_config.NumberColumn("Delivery", format="%.2f"),
        },
    )


def render_engineer_detail(data: dict, login: str) -> None:
    engineer = get_engineer(data, login)
    rank = next(
        index + 1
        for index, row in enumerate(data.get("engineers") or [])
        if row.get("login") == login
    )

    st.subheader(f"#{rank} {login}")
    cols = st.columns(4)
    cols[0].metric("Score", f"{engineer['weightedScore']:.2f}")
    cols[1].metric("PRs shipped", f"{engineer['prsAuthored']}")
    cols[2].metric("Strongest signal", strongest_component(engineer))
    cols[3].metric("Primary areas", top_areas(engineer, limit=1).split(" (")[0])

    st.markdown(
        f"""
        <p class="small-muted">
        Impact is driven by <strong>{strongest_component(engineer)}</strong>.
        The largest raw work areas are <strong>{top_areas(engineer)}</strong>.
        </p>
        """,
        unsafe_allow_html=True,
    )

    left, right = st.columns([1.1, 0.9])
    with left:
        component_df = pd.DataFrame(component_breakdown(engineer))
        component_chart = (
            alt.Chart(component_df)
            .mark_bar(cornerRadiusEnd=3)
            .encode(
                x=alt.X("Score:Q", scale=alt.Scale(domain=[0, 100]), title="Component score"),
                y=alt.Y("Component:N", sort=None, title=None),
                color=alt.Color("Weight:Q", scale=alt.Scale(scheme="goldgreen"), legend=None),
                tooltip=["Component", "Score", "Weight", "Weighted points", "Raw contribution"],
            )
            .properties(height=190)
        )
        st.altair_chart(component_chart, width="stretch")
        st.dataframe(
            component_df,
            hide_index=True,
            width="stretch",
            column_config={
                "Score": st.column_config.NumberColumn("Score", format="%.2f"),
                "Weighted points": st.column_config.NumberColumn("Weighted points", format="%.2f"),
                "Raw contribution": st.column_config.NumberColumn("Raw contribution", format="%.2f"),
            },
        )

    with right:
        areas_df = pd.DataFrame(area_rows(engineer))
        if not areas_df.empty:
            area_chart = (
                alt.Chart(areas_df)
                .mark_bar(cornerRadiusEnd=3)
                .encode(
                    x=alt.X("Raw impact:Q", title="Raw weighted PR impact"),
                    y=alt.Y("Area:N", sort="-x", title=None),
                    color=alt.Color("Raw impact:Q", scale=alt.Scale(scheme="blues"), legend=None),
                    tooltip=["Area", "Raw impact"],
                )
                .properties(height=250)
            )
            st.altair_chart(area_chart, width="stretch")
        else:
            st.caption("No area breakdown available.")

    st.subheader("Top PRs")
    pr_rows = top_pr_rows(engineer)
    if not pr_rows:
        st.caption("No top PRs available.")
        return

    pr_df = pd.DataFrame(pr_rows)
    table_df = pr_df.rename(columns={"URL": "Open PR"})
    st.dataframe(
        table_df,
        hide_index=True,
        width="stretch",
        column_config={
            "Raw score": st.column_config.NumberColumn("Raw score", format="%.2f"),
            "Open PR": st.column_config.LinkColumn("Open PR"),
        },
    )

    for pr in pr_rows:
        st.markdown(
            f"""
            <div class="pr-line">
              <strong><a href="{pr['URL']}" target="_blank">{pr['PR']} · {pr['Title']}</a></strong>
              <div class="pr-meta">{pr['Area']} · raw score {pr['Raw score']:.2f}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_methodology(data: dict) -> None:
    metadata = data.get("metadata") or {}
    weights = metadata.get("weights") or {}
    notes = metadata.get("scoringNotes") or []
    fields = ((metadata.get("sourceMetadata") or {}).get("fieldsCollected")) or []

    st.subheader("Scoring Model")
    weights_df = pd.DataFrame(
        [
            {"Component": COMPONENT_LABELS.get(key, key), "Weight": value}
            for key, value in weights.items()
        ]
    )
    st.dataframe(weights_df, hide_index=True, width="stretch")
    for note in notes:
        st.markdown(f"- {note}")

    with st.expander("Data fields collected"):
        for field in fields:
            st.code(field, language=None)


def main() -> None:
    st.set_page_config(
        page_title="PostHog Engineering Impact",
        layout="wide",
    )
    inject_css()

    data = cached_data(str(DATA_PATH))
    summary = build_summary(data)
    engineers = data.get("engineers") or []

    st.title("PostHog Engineering Impact")
    st.caption(f"{summary['repo']} · {summary['window']} · {summary['scoredPRs']:,} merged PRs scored")

    with st.sidebar:
        st.header("View")
        top_n = st.slider("Leaderboard size", min_value=5, max_value=min(50, len(engineers)), value=20)
        selected_login = st.selectbox(
            "Engineer",
            options=[engineer["login"] for engineer in engineers],
            index=0,
        )
        st.divider()
        st.metric("Engineers", f"{summary['engineers']}")
        st.metric("Dataset complete", "Yes" if summary["complete"] else "No")

    render_top_five(engineers)

    leaderboard_tab, engineer_tab, methodology_tab = st.tabs(
        ["Leaderboard", "Engineer detail", "Methodology"]
    )
    with leaderboard_tab:
        render_leaderboard(data, top_n)
    with engineer_tab:
        render_engineer_detail(data, selected_login)
    with methodology_tab:
        render_methodology(data)


if __name__ == "__main__":
    main()
