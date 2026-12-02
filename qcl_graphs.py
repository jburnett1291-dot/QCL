"""
Modern QCL charts.

Presentation changes only:
- Modern Plotly styling.
- Radar polygons become normalized horizontal comparisons.
- Histograms become aligned binned-frequency curves.
- Spotlight bars become game-by-game point/line traces.

Does not change league statistics or simulation outcomes.
"""

import hashlib
import inspect

import numpy as np
import plotly.graph_objects as go
import streamlit as st


GOLD = "#f4cf76"
BLUE = "#64d8ff"
GREEN = "#63deb0"
RED = "#ff8597"

PALETTE = [
    GOLD, BLUE, GREEN, "#b7a1ff",
    RED, "#ffb879", "#66dfd7", "#aac5ff",
]

OLD_COLORS = {
    "#d4af37": GOLD,
    "#e6bf55": GOLD,
    "#ffd700": GOLD,
    "#00bfff": BLUE,
    "#cc0000": RED,
    "#ff5555": RED,
    "#00ff88": GREEN,
    "#2f6b3f": GREEN,
    "#6b2f2f": RED,
}


def _number(value, fallback):
    try:
        value = float(value)
        return value if np.isfinite(value) else fallback
    except (TypeError, ValueError):
        return fallback


def _color(value):
    if isinstance(value, str):
        return OLD_COLORS.get(value.lower(), value)
    if isinstance(value, (list, tuple, np.ndarray)):
        return [
            OLD_COLORS.get(item.lower(), item)
            if isinstance(item, str) else item
            for item in value
        ]
    return value


def _comparison(source):
    """Replace radar geometry, retaining its normalized comparison values."""
    traces = [
        trace for trace in source.data
        if trace.type == "scatterpolar"
    ]
    if not traces:
        return source

    # Do not discard other trace types in a mixed figure.
    if len(traces) != len(source.data):
        return source

    categories = list(traces[0].theta or [])
    if len(categories) > 1 and categories[-1] == categories[0]:
        categories.pop()

    if not categories:
        return source

    result = go.Figure()
    colors = [
        _color(trace.line.color) or PALETTE[index % len(PALETTE)]
        for index, trace in enumerate(traces)
    ]

    if len(traces) == 2:
        first = list(traces[0].r)[:len(categories)]
        second = list(traces[1].r)[:len(categories)]
        xs, ys = [], []

        for category, left, right in zip(categories, first, second):
            xs.extend([left, right, None])
            ys.extend([category, category, None])

        result.add_trace(go.Scatter(
            x=xs,
            y=ys,
            mode="lines",
            line=dict(color="rgba(190,205,230,.25)", width=5),
            hoverinfo="skip",
            showlegend=False,
        ))

    for index, trace in enumerate(traces):
        result.add_trace(go.Scatter(
            x=list(trace.r)[:len(categories)],
            y=categories,
            mode="markers",
            name=trace.name,
            marker=dict(
                color=colors[index],
                size=13 if index == 0 else 10,
                line=dict(color="#101622", width=2),
            ),
            hovertemplate=(
                "<b>%{y}</b><br>"
                "Normalized score: %{x:.1f} / 100"
                "<extra>%{fullData.name}</extra>"
            ),
        ))

    result.update_layout(
        title=source.layout.title.to_plotly_json(),
        height=max(380, len(categories) * 48 + 130),
        xaxis=dict(
            range=[-3, 103],
            title="Normalized comparison · 0–100",
            tickvals=[0, 25, 50, 75, 100],
        ),
        yaxis=dict(
            categoryorder="array",
            categoryarray=categories,
            autorange="reversed",
        ),
        showlegend=True,
        meta=dict(qcl_comparison=True),
    )
    return result


def _distribution(source):
    """Aligned frequency curves; original simulation samples stay unchanged."""
    histograms = [
        trace for trace in source.data
        if trace.type == "histogram"
    ]

    if not histograms or len(histograms) != len(source.data):
        return source

    # Leave specialized or weighted histograms untouched.
    if any(
        trace.y is not None
        or trace.histnorm not in (None, "")
        or trace.histfunc not in (None, "count")
        or trace.cumulative.enabled
        or trace.orientation == "h"
        for trace in histograms
    ):
        return source

    arrays = []
    for trace in histograms:
        try:
            values = np.asarray(trace.x, dtype=float)
            values = values[np.isfinite(values)]
        except (TypeError, ValueError):
            return source
        if not len(values):
            return source
        arrays.append(values)

    combined = np.concatenate(arrays)
    requested = max(
        int(trace.nbinsx or 32)
        for trace in histograms
    )
    bins = np.histogram_bin_edges(
        combined,
        bins=min(60, max(12, requested)),
    )
    centers = (bins[:-1] + bins[1:]) / 2

    result = go.Figure(layout=source.layout)
    for index, (trace, values) in enumerate(zip(histograms, arrays)):
        counts, _ = np.histogram(values, bins=bins)
        color = _color(trace.marker.color)
        if not isinstance(color, str):
            color = PALETTE[index % len(PALETTE)]

        result.add_trace(go.Scatter(
            x=centers,
            y=counts,
            customdata=np.column_stack([bins[:-1], bins[1:]]),
            name=trace.name or "Simulations",
            mode="lines",
            line=dict(color=color, width=3),
            fill="tozeroy",
            fillcolor=_rgba(color, .10),
            hovertemplate=(
                "Bin %{customdata[0]:.1f}–%{customdata[1]:.1f}"
                "<br>%{y:,} simulated games"
                "<extra>%{fullData.name}</extra>"
            ),
        ))

    result.update_yaxes(title="Simulated games per bin", rangemode="tozero")
    return result


def _rgba(color, opacity):
    if isinstance(color, str) and len(color) == 7 and color.startswith("#"):
        try:
            values = [
                int(color[index:index + 2], 16)
                for index in (1, 3, 5)
            ]
            return f"rgba({values[0]},{values[1]},{values[2]},{opacity})"
        except ValueError:
            pass
    return f"rgba(100,216,255,{opacity})"


def _spotlight(source):
    """Modernize the supplied bar + rolling-average player trend."""
    bars = [trace for trace in source.data if trace.type == "bar"]
    lines = [
        trace for trace in source.data
        if trace.type == "scatter"
        and trace.name == "3-game avg"
    ]

    if len(bars) != 1 or len(lines) != 1:
        return source

    result = go.Figure(layout=source.layout)
    for trace in source.data:
        if trace is bars[0]:
            result.add_trace(go.Scatter(
                x=trace.x,
                y=trace.y,
                name=trace.name,
                mode="lines+markers",
                line=dict(color="rgba(164,184,215,.35)", width=2),
                marker=dict(
                    size=8,
                    color=_color(trace.marker.color),
                    line=dict(color="#101622", width=2),
                ),
                hovertemplate=(
                    "Game %{x}<br>%{y:.1f}"
                    "<extra>%{fullData.name}</extra>"
                ),
            ))
        else:
            result.add_trace(trace)

    return result


def chart(figure, *args, **kwargs):
    fig = go.Figure(figure)
    fig = _comparison(fig)
    fig = _distribution(fig)
    fig = _spotlight(fig)

    title = str(fig.layout.title.text or "")
    galaxy = "Player Galaxy" in title
    strip = _number(fig.layout.height, 450) <= 160
    comparison = (
        isinstance(fig.layout.meta, dict)
        and fig.layout.meta.get("qcl_comparison")
    )

    fig.update_layout(
        template="plotly_dark",
        autosize=True,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=PALETTE,
        font=dict(
            family="Inter, ui-sans-serif, system-ui, sans-serif",
            size=12,
            color="#dbe5f4",
        ),
        title=dict(
            text=title,
            x=.01,
            xanchor="left",
            font=dict(size=18, color="#f5f8ff"),
        ),
        hoverlabel=dict(
            bgcolor="#192338",
            bordercolor="rgba(170,193,230,.25)",
            font=dict(size=13, color="#f5f8ff"),
            namelength=-1,
        ),
        legend=dict(
            orientation="h",
            x=0,
            y=-.18,
            xanchor="left",
            yanchor="top",
            bgcolor="rgba(0,0,0,0)",
            font=dict(size=11, color="#b7c6dc"),
            title_text="",
        ),
        hovermode="closest",
        bargap=.28,
    )
    fig.layout.width = None

    if not strip:
        fig.update_layout(
            height=int(max(400, _number(fig.layout.height, 460))),
            margin=dict(l=15, r=20, t=65 if title else 25, b=85),
        )

    if not galaxy:
        fig.update_xaxes(
            automargin=True,
            showline=False,
            showgrid=bool(comparison),
            gridcolor="rgba(166,190,225,.08)",
            zeroline=False,
            ticks="",
            tickfont=dict(size=11, color="#8fa3bf"),
            title_font=dict(size=12, color="#9eb0ca"),
        )
        fig.update_yaxes(
            automargin=True,
            showline=False,
            showgrid=not bool(comparison),
            gridcolor="rgba(166,190,225,.08)",
            zeroline=True,
            zerolinecolor="rgba(166,190,225,.16)",
            ticks="",
            tickfont=dict(size=11, color="#9eb0ca"),
            title_font=dict(size=12, color="#9eb0ca"),
        )

    for trace in fig.data:
        if hasattr(trace, "marker"):
            if trace.marker.color is not None:
                trace.marker.color = _color(trace.marker.color)
            if trace.type in {"bar", "histogram"}:
                trace.marker.line.width = 0
            elif trace.type in {"scatter", "scattergl"}:
                trace.marker.line.update(
                    color="rgba(240,248,255,.6)", width=1,
                )

        if trace.type in {"scatter", "scattergl"}:
            mode = trace.mode or ""
            if trace.line.color:
                trace.line.color = _color(trace.line.color)
            if "lines" in mode and not comparison:
                trace.line.width = max(
                    2.5, _number(trace.line.width, 2.5)
                )

        if trace.type == "bar":
            # Rounded bars when supported by the installed Plotly version.
            if "cornerradius" in trace.marker._valid_props:
                trace.marker.cornerradius = 5

    if any(
        trace.type == "scatter"
        and "lines" in (trace.mode or "")
        for trace in fig.data
    ) and not comparison and not galaxy:
        fig.update_layout(hovermode="x unified")

    if galaxy:
        fig.update_layout(
            height=620,
            dragmode="pan",
            margin=dict(l=5, r=5, t=60, b=90),
        )

    if fig.layout.uirevision is None:
        identity = go.Figure(data=fig.data).to_json()
        fig.layout.uirevision = hashlib.sha256(
            identity.encode()
        ).hexdigest()[:16]

    config = {
        "displaylogo": False,
        "responsive": True,
        "displayModeBar": False if strip else "hover",
        "scrollZoom": False,
        "doubleClick": "reset+autosize",
        "modeBarButtonsToRemove": ["lasso2d", "select2d"],
        "toImageButtonOptions": {
            "format": "png",
            "filename": "qcl-analytics",
            "scale": 2,
        },
    }
    config.update(kwargs.pop("config", {}) or {})

    kwargs["theme"] = None
    stretch = kwargs.pop("use_container_width", True)
    parameters = inspect.signature(st.plotly_chart).parameters

    if "width" in parameters:
        kwargs.setdefault("width", "stretch" if stretch else "content")
    else:
        kwargs["use_container_width"] = stretch

    return st.plotly_chart(
        fig, *args, config=config, **kwargs
    )
