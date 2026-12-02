"""
Shared QCL graph presentation.

Compatible with the supplied Streamlit/Plotly dashboard.
Does not change statistical calculations or simulation probabilities.
"""

import inspect

import plotly.graph_objects as go
import streamlit as st


GOLD = "#e6bf55"
BLUE = "#38bdf8"
GREEN = "#58d39a"
RED = "#ef7277"

PALETTE = [
    GOLD,
    BLUE,
    GREEN,
    "#a78bfa",
    "#fb7185",
    "#fb923c",
    "#2dd4bf",
    "#93c5fd",
]


def _plain_number(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def chart(figure, *args, **kwargs):
    """
    Render an existing Plotly figure using QCL's shared graph style.

    Preserves:
      - data and statistical calculations
      - explicit semantic colors
      - reversed axes
      - category order
      - radar ranges
      - existing hover templates
      - chart-selection arguments supplied by the caller
    """
    fig = go.Figure(figure)

    title = str(fig.layout.title.text or "")
    is_galaxy = "Player Galaxy" in title
    is_probability_strip = (
        _plain_number(fig.layout.height, 450) <= 160
    )

    cartesian_types = {
        "bar", "scatter", "scattergl",
        "histogram", "heatmap", "box", "violin",
    }
    trace_types = {trace.type for trace in fig.data}
    cartesian = bool(trace_types & cartesian_types)

    has_lines = any(
        trace.type in {"scatter", "scattergl"}
        and "lines" in (getattr(trace, "mode", "") or "")
        for trace in fig.data
    )

    font = dict(
        family="Inter, system-ui, -apple-system, sans-serif",
        color="#e5edf8",
        size=12,
    )

    fig.update_layout(
        template="plotly_dark",
        autosize=True,
        paper_bgcolor="#101722" if not is_galaxy else "#080b18",
        plot_bgcolor="#101722" if not is_galaxy else "#080b18",
        font=font,
        colorway=PALETTE,
        hoverlabel=dict(
            bgcolor="#192539",
            bordercolor="#526581",
            font=dict(
                family=font["family"],
                color="#f8fafc",
                size=13,
            ),
            namelength=-1,
        ),
        legend=dict(
            bgcolor="rgba(0,0,0,0)",
            font=dict(color="#c4d0e1", size=11),
            itemclick="toggle",
            itemdoubleclick="toggleothers",
        ),
    )

    # Remove fixed figure widths: let Streamlit fit the current column.
    fig.layout.width = None

    if title:
        fig.update_layout(
            title=dict(
                text=title,
                x=0.025,
                xanchor="left",
                font=dict(color="#f1f5fb", size=17),
            )
        )

    if not is_probability_strip:
        height = _plain_number(fig.layout.height, 440)
        fig.layout.height = int(max(380, height))

        # Keep enough room for titles and chart controls.
        fig.update_layout(
            margin=dict(
                l=24,
                r=24,
                t=75 if title else 45,
                b=70,
            )
        )

    if cartesian and not is_galaxy:
        fig.update_xaxes(
            automargin=True,
            gridcolor="rgba(148,163,184,.09)",
            zerolinecolor="rgba(148,163,184,.25)",
            linecolor="rgba(148,163,184,.18)",
            tickfont=dict(color="#aebed3", size=11),
            title_font=dict(color="#cbd5e1", size=12),
        )
        fig.update_yaxes(
            automargin=True,
            gridcolor="rgba(148,163,184,.09)",
            zerolinecolor="rgba(148,163,184,.25)",
            linecolor="rgba(148,163,184,.18)",
            tickfont=dict(color="#aebed3", size=11),
            title_font=dict(color="#cbd5e1", size=12),
        )

        # Unified hover helps time-series comparison, but is not appropriate
        # for unrelated player scatter points.
        if has_lines:
            fig.update_layout(hovermode="x unified")
            fig.update_xaxes(
                showspikes=True,
                spikecolor="#8da2be",
                spikethickness=1,
                spikedash="dot",
                spikemode="across",
            )
        elif fig.layout.hovermode is None:
            fig.update_layout(hovermode="closest")

    if "scatterpolar" in trace_types:
        fig.update_layout(
            polar=dict(
                bgcolor="#101722",
                radialaxis=dict(
                    gridcolor="rgba(148,163,184,.18)",
                    linecolor="rgba(148,163,184,.18)",
                    tickfont=dict(color="#93a6bf", size=10),
                ),
                angularaxis=dict(
                    gridcolor="rgba(148,163,184,.14)",
                    linecolor="rgba(148,163,184,.18)",
                    tickfont=dict(color="#d2dcea", size=11),
                ),
            ),
            margin=dict(l=65, r=65, t=75, b=70),
        )

    # Bar borders improve readability without overriding W/L/team colors.
    for trace in fig.data:
        if trace.type in {"bar", "histogram"}:
            trace.update(
                marker_line_color="rgba(255,255,255,.12)",
                marker_line_width=0.6,
            )

        if trace.type in {"scatter", "scattergl"}:
            mode = getattr(trace, "mode", "") or ""
            if "lines" in mode:
                existing = _plain_number(trace.line.width, 2)
                trace.line.width = max(2.5, existing)

    if is_galaxy:
        fig.update_layout(
            height=620,
            dragmode="pan",
            hovermode="closest",
            margin=dict(l=10, r=10, t=65, b=30),
            legend=dict(
                orientation="h",
                yanchor="top",
                y=-0.02,
                x=0,
                title_text="Archetype",
            ),
        )

    config = {
        "displaylogo": False,
        "responsive": True,
        "displayModeBar": not is_probability_strip,
        # Avoid trapping normal page scrolling on phones.
        "scrollZoom": False,
        "doubleClick": "reset+autosize",
        "modeBarButtonsToRemove": [
            "lasso2d",
            "select2d",
        ],
        "toImageButtonOptions": {
            "format": "png",
            "filename": "qcl-analytics",
            "scale": 2,
        },
    }
    config.update(kwargs.pop("config", {}) or {})

    kwargs["theme"] = None

    # Support both the supplied older Streamlit floor and newer versions.
    parameters = inspect.signature(st.plotly_chart).parameters
    use_container_width = kwargs.pop("use_container_width", True)

    if "width" in parameters:
        kwargs.setdefault(
            "width",
            "stretch" if use_container_width else "content",
        )
    else:
        kwargs["use_container_width"] = use_container_width

    # Preserve user zoom/legend state while the chart's data stays the same.
    # Changes to the figure data appropriately reset the view.
    if fig.layout.uirevision is None:
        import hashlib

        identity = go.Figure(data=fig.data).to_json()
        fig.layout.uirevision = hashlib.sha256(
            identity.encode("utf-8")
        ).hexdigest()[:16]

    return st.plotly_chart(
        fig,
        *args,
        config=config,
        **kwargs,
    )
