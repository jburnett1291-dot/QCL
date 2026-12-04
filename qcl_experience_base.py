"""Shared QCL themes, immersive charts, and a read-only tournament bracket."""

import hashlib
import html
import inspect
import json
import logging
import math
import random
import re
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

import qcl_graphs as original_graphs


ROOT = Path(__file__).resolve().parent

PRESETS = {
    "christmas": {
        "label": "Christmas Cosmos",
        "bg": "#050b18",
        "surface": "#101c30",
        "surface2": "#15263c",
        "text": "#f5f3e9",
        "muted": "#a7b8ca",
        "accent": "#f4cf76",
        "secondary": "#8ce0f5",
        "positive": "#69d4a5",
        "negative": "#ff8c9c",
        "nebula": "#305294",
        "snow": True,
        "lights": True,
    },
    "original": {
        "label": "Original QCL",
        "bg": "#090d15",
        "surface": "#141d2c",
        "surface2": "#1b2940",
        "text": "#f3f6fc",
        "muted": "#a1b2cb",
        "accent": "#f4cf76",
        "secondary": "#64d8ff",
        "positive": "#63deb0",
        "negative": "#ff8597",
        "nebula": "#293e84",
        "snow": False,
        "lights": False,
    },
    "halloween": {
        "label": "Halloween",
        "bg": "#100a18",
        "surface": "#21152d",
        "surface2": "#302040",
        "text": "#fff2e8",
        "muted": "#b8a9c9",
        "accent": "#ffb36b",
        "secondary": "#bb9aff",
        "positive": "#83d7a7",
        "negative": "#ff8597",
        "nebula": "#63339b",
        "snow": False,
        "lights": False,
    },
    "finals": {
        "label": "Championship Finals",
        "bg": "#100e08",
        "surface": "#211d13",
        "surface2": "#302918",
        "text": "#fff7df",
        "muted": "#c2b698",
        "accent": "#ffd878",
        "secondary": "#eee3bd",
        "positive": "#76dca8",
        "negative": "#ff8e98",
        "nebula": "#695123",
        "snow": False,
        "lights": False,
    },
}

COLOR_FIELDS = {
    "bg", "surface", "surface2", "text", "muted",
    "accent", "secondary", "positive", "negative", "nebula",
}

FALLBACK = {
    "preset": "christmas",
    "allow_viewer_override": True,
    "effects": True,
    "custom_colors": {},
}


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def rgba(color, alpha):
    color = color.lstrip("#")
    return "rgba({},{},{},{})".format(
        int(color[0:2], 16),
        int(color[2:4], 16),
        int(color[4:6], 16),
        alpha,
    )


def read_config():
    config = dict(FALLBACK)
    try:
        raw = json.loads((ROOT / "qcl_theme.json").read_text("utf-8"))
        if not isinstance(raw, dict):
            return config
        if raw.get("preset") in PRESETS:
            config["preset"] = raw["preset"]
        for field in ("allow_viewer_override", "effects"):
            if type(raw.get(field)) is bool:
                config[field] = raw[field]
        custom = raw.get("custom_colors", {})
        if isinstance(custom, dict):
            config["custom_colors"] = {
                key: value
                for key, value in custom.items()
                if key in COLOR_FIELDS
                and isinstance(value, str)
                and re.fullmatch(r"#[0-9a-fA-F]{6}", value)
            }
    except (OSError, ValueError, TypeError):
        pass
    return config


def theme():
    config = read_config()
    preset = config["preset"]
    if config["allow_viewer_override"]:
        choice = st.session_state.get("qcl_visual_theme")
        if choice in PRESETS:
            preset = choice
    result = dict(PRESETS[preset])
    # Custom colors apply to the configured default, not unrelated presets.
    if preset == config["preset"]:
        result.update(config["custom_colors"])
    result["preset"] = preset
    result["effects"] = (
        config["effects"]
        and not st.session_state.get("qcl_visual_low_effects", False)
    )
    return result


def install():
    """Call after the app's legacy CSS and before early route dispatch."""
    config = read_config()

    with st.sidebar.expander("Appearance", expanded=False):
        if config["allow_viewer_override"]:
            if st.session_state.get("qcl_visual_theme") not in PRESETS:
                st.session_state["qcl_visual_theme"] = config["preset"]
            st.selectbox(
                "Theme",
                list(PRESETS),
                format_func=lambda key: PRESETS[key]["label"],
                key="qcl_visual_theme",
            )
        else:
            st.caption(PRESETS[config["preset"]]["label"])
        st.checkbox(
            "Low effects",
            key="qcl_visual_low_effects",
            help="Reduces decorative detail. Galaxy movement starts only when requested.",
        )
        st.caption("Your appearance selection applies only to this session.")

    t = theme()
    lights = ""
    if t["lights"]:
        lights = """
        .qcl-season-lights {
            position:fixed;left:0;right:0;top:0;height:13px;
            z-index:999;pointer-events:none;
            background:
                radial-gradient(circle at 12px 6px,#ffdb8b 0 2px,
                    rgba(255,219,139,.25) 3px,transparent 8px)
                    0 0 / 54px 13px repeat-x,
                radial-gradient(circle at 12px 6px,#8ce0f5 0 2px,
                    rgba(140,224,245,.2) 3px,transparent 8px)
                    27px 0 / 54px 13px repeat-x;
        }
        """

    snow = ""
    if t["snow"] and t["effects"]:
        snow = """
        .qcl-season-atmosphere::after {
            content:"";position:absolute;inset:-180px 0 0;
            opacity:.32;
            background:
                radial-gradient(circle,#fff 0 1px,transparent 2px)
                    8px 12px / 137px 173px,
                radial-gradient(circle,#b7e9ff 0 1px,transparent 2px)
                    60px 50px / 211px 229px;
            animation:qcl-season-snow 28s linear infinite;
        }
        @keyframes qcl-season-snow {
            to {transform:translate3d(30px,173px,0)}
        }
        """

    css = """
    <style>
    :root {
        --qcl-bg:__BG__;--qcl-surface:__SURFACE__;
        --qcl-surface-2:__SURFACE2__;--qcl-ink:__TEXT__;
        --qcl-muted:__MUTED__;--qcl-accent:__ACCENT__;
        --qcl-accent-soft:__ACCENT__;--qcl-positive:__POSITIVE__;
        --qcl-negative:__NEGATIVE__;
    }
    .stApp {
        background:
            radial-gradient(ellipse at 78% 8%,__NEBULA__,transparent 52%),
            radial-gradient(ellipse at 12% 75%,__SECONDARY_GLOW__,transparent 48%),
            __BG__ !important;
        color:__TEXT__ !important;
    }
    [data-testid="stSidebar"] {
        background:__BG__ !important;
    }
    .qcl-season-atmosphere {
        position:fixed;inset:0;pointer-events:none;z-index:0;
        overflow:hidden;
    }
    .qcl-season-atmosphere::before {
        content:"";position:absolute;inset:0;opacity:.35;
        background:
            radial-gradient(circle,#b8cfff 0 1px,transparent 1.5px)
                17px 21px / 193px 181px,
            radial-gradient(circle,#fff0c4 0 1px,transparent 1.5px)
                43px 81px / 307px 263px;
    }
    [data-testid="stPlotlyChart"] {
        background:
            radial-gradient(ellipse at 0% 0%,__SECONDARY_GLOW__,transparent 60%),
            linear-gradient(145deg,__SURFACE2__,__SURFACE__) !important;
        border:1px solid __BORDER__ !important;
        border-radius:22px !important;
        box-shadow:0 16px 50px rgba(0,0,0,.25) !important;
    }
    .qv-face {
        color:__TEXT__ !important;
        background:
            radial-gradient(ellipse at 5% 0%,__SECONDARY_GLOW__,transparent 60%),
            linear-gradient(145deg,__SURFACE2__,__SURFACE__) !important;
        border-color:__BORDER__ !important;
    }
    .qv-art {object-fit:contain !important;flex-shrink:0}
    .qv-meta,.qv-note,.qv-hint {color:__MUTED__ !important}
    .qv-stat-value {color:__TEXT__ !important}
    .qv-links a {color:__SECONDARY__ !important}
    .qv-card {filter:drop-shadow(0 12px 24px rgba(0,0,0,.15))}
    .qv-card > summary:focus-visible {outline-color:__SECONDARY__}
    __LIGHTS__
    __SNOW__
    @media(prefers-reduced-motion:reduce) {
        .qcl-season-atmosphere::after,
        .stApp::before,.stApp::after,.block-container,
        [data-testid="stMetric"],.award-card,.metric-box,
        .galaxy-percentile-track span,.qcl-tool-card::before {
            animation:none !important;
        }
        .qv-inner {transition:none !important}
    }
    </style>
    """
    values = {
        **{key.upper(): value for key, value in t.items()
           if key in COLOR_FIELDS},
        "NEBULA": rgba(t["nebula"], .30),
        "SECONDARY_GLOW": rgba(t["secondary"], .065),
        "BORDER": rgba(t["secondary"], .18),
        "LIGHTS": lights,
        "SNOW": snow,
    }
    for key, value in values.items():
        css = css.replace("__" + key + "__", str(value))

    st.markdown(
        css
        + '<div class="qcl-season-atmosphere" aria-hidden="true"></div>'
        + '<div class="qcl-season-lights" aria-hidden="true"></div>',
        unsafe_allow_html=True,
    )


def galaxy(source, t):
    """Convert the existing player-star payload into a true 3D scene."""
    result = go.Figure()
    count = 800 if t["effects"] else 140
    rng = random.Random(2701)

    # Distant, deterministic stars. No user data is serialized into scripts.
    xs, ys, zs, sizes = [], [], [], []
    for _ in range(count):
        theta = rng.uniform(0, math.tau)
        z = rng.uniform(-1, 1)
        radius = rng.uniform(11, 24)
        ring = math.sqrt(max(0, 1 - z * z))
        xs.append(radius * ring * math.cos(theta))
        ys.append(radius * ring * math.sin(theta))
        zs.append(radius * z)
        sizes.append(rng.choice([1, 1, 1, 2]))
    result.add_trace(go.Scatter3d(
        x=xs, y=ys, z=zs, mode="markers",
        marker=dict(size=sizes, color="#bdccef", opacity=.60),
        hoverinfo="skip", showlegend=False,
        name="Distant stars",
    ))

    if t["effects"]:
        # Low-opacity volumetric dust around spiral arms.
        dx, dy, dz = [], [], []
        for i in range(480):
            radius = rng.uniform(.7, 7.8)
            angle = (i % 4) * math.pi / 2 + radius * .96
            angle += rng.gauss(0, .13)
            dx.append(radius * math.cos(angle))
            dy.append(radius * math.sin(angle))
            dz.append(rng.gauss(0, .28))
        result.add_trace(go.Scatter3d(
            x=dx, y=dy, z=dz, mode="markers",
            marker=dict(size=9, color=t["nebula"], opacity=.045),
            hoverinfo="skip", showlegend=False,
            name="Galactic dust",
        ))

    player_count = 0
    for trace in source.data:
        if trace.type not in {"scatter", "scattergl"}:
            continue
        if trace.customdata is None or trace.x is None or trace.y is None:
            continue
        custom = list(trace.customdata)
        xs, ys, zs, marker_sizes = [], [], [], []
        source_sizes = trace.marker.size
        for index, (x, y) in enumerate(zip(trace.x, trace.y)):
            try:
                x = float(x) / 1.35
                y = float(y) / .78
            except (TypeError, ValueError):
                continue
            identity = str(custom[index][0])
            seed = int(hashlib.sha256(identity.encode()).hexdigest()[:12], 16)
            local = random.Random(seed)
            xs.append(x)
            ys.append(y)
            zs.append(local.uniform(-.55, .55))
            try:
                size = float(source_sizes[index])
            except (TypeError, IndexError, KeyError):
                size = 16
            marker_sizes.append(max(4, min(11, size * .29)))

        if len(xs) != len(custom):
            # Keep hover data aligned; malformed traces are left out.
            continue
        player_count += len(xs)
        color = trace.marker.color
        if not isinstance(color, str):
            color = t["secondary"]

        if t["effects"]:
            result.add_trace(go.Scatter3d(
                x=xs, y=ys, z=zs, mode="markers",
                marker=dict(
                    size=[size * 1.9 for size in marker_sizes],
                    color=color, opacity=.07,
                ),
                hoverinfo="skip", showlegend=False,
            ))

        result.add_trace(go.Scatter3d(
            x=xs, y=ys, z=zs, customdata=custom,
            mode="markers", name=trace.name,
            marker=dict(
                size=marker_sizes, color=color, opacity=.96,
                line=dict(color="rgba(255,255,255,.7)", width=.5),
            ),
            hovertemplate=(
                "<b>%{customdata[0]}</b><br>%{customdata[1]}"
                "<br>GP %{customdata[2]} · PTS %{customdata[3]}"
                "<br>PIE %{customdata[4]} · TS% %{customdata[5]}"
                "<br>Hustle %{customdata[6]}"
                "<extra>%{fullData.name}</extra>"
            ),
        ))

    for size, opacity, color in (
        (48, .035, t["secondary"]),
        (25, .08, t["accent"]),
        (9, .85, "#fff0c8"),
    ):
        result.add_trace(go.Scatter3d(
            x=[0], y=[0], z=[0], mode="markers",
            marker=dict(size=size, color=color, opacity=opacity),
            hoverinfo="skip", showlegend=False,
        ))

    eye = dict(x=1.35, y=1.35, z=.92)
    axis = dict(
        visible=False, showbackground=False, showgrid=False,
        zeroline=False, range=[-13, 13],
    )
    result.update_layout(
        title=source.layout.title.to_plotly_json(),
        height=700,
        scene=dict(
            xaxis=axis, yaxis=axis, zaxis=axis,
            aspectmode="cube",
            bgcolor=t["bg"],
            dragmode="orbit",
            camera=dict(eye=eye, up=dict(x=0, y=0, z=1)),
        ),
        margin=dict(l=0, r=0, t=60, b=100),
        legend=dict(orientation="h"),
        uirevision="qcl-galaxy-3d-v1",
    )

    # Camera-only animation; player positions and values stay unchanged.
    # Nothing auto-starts. Users explicitly request motion.
    if t["effects"]:
        frames = []
        for index in range(72):
            angle = math.tau * index / 72
            frames.append(go.Frame(
                name=f"orbit-{index}",
                layout=go.Layout(scene=dict(camera=dict(
                    eye=dict(
                        x=1.9 * math.cos(angle),
                        y=1.9 * math.sin(angle),
                        z=.92,
                    ),
                    up=dict(x=0, y=0, z=1),
                ))),
            ))
        result.frames = frames

    buttons = []
    if t["effects"]:
        buttons.extend([
            dict(
                label="Orbit", method="animate",
                args=[None, dict(
                    frame=dict(duration=120, redraw=False),
                    transition=dict(duration=120),
                    fromcurrent=True,
                    mode="immediate",
                )],
            ),
            dict(
                label="Pause", method="animate",
                args=[[None], dict(
                    mode="immediate",
                    frame=dict(duration=0, redraw=False),
                    transition=dict(duration=0),
                )],
            ),
        ])
    buttons.append(dict(
        label="Reset view", method="relayout",
        args=[{"scene.camera": {
            "eye": eye, "up": dict(x=0, y=0, z=1),
        }}],
    ))
    result.update_layout(updatemenus=[dict(
        type="buttons", direction="right", showactive=False,
        x=0, y=1.08, xanchor="left",
        bgcolor=t["surface2"], bordercolor=rgba(t["secondary"], .25),
        font=dict(color=t["text"]), buttons=buttons,
    )])
    return result


def chart(figure, *args, **kwargs):
    """Drop-in replacement for the existing shared chart entry point."""
    t = theme()
    source = go.Figure(figure)
    title = str(source.layout.title.text or "")
    is_galaxy = "Player Galaxy" in title
    strip = (source.layout.height or 450) <= 160

    if is_galaxy:
        fig = galaxy(source, t)
    else:
        # Retain the existing project's presentation transformations.
        fig = original_graphs._comparison(source)
        fig = original_graphs._distribution(fig)
        fig = original_graphs._spotlight(fig)

    fig.update_layout(
        template="plotly_dark",
        autosize=True,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(
            family="Inter, system-ui, sans-serif",
            size=12, color=t["text"],
        ),
        colorway=[
            t["accent"], t["secondary"], t["positive"],
            "#b7a1ff", t["negative"], "#ffb879",
        ],
        hoverlabel=dict(
            bgcolor=t["surface2"],
            bordercolor=t["secondary"],
            font=dict(color=t["text"], size=13),
            namelength=-1,
        ),
        title=dict(font=dict(color=t["text"], size=18)),
        legend=dict(
            font=dict(color=t["muted"], size=11),
            bgcolor="rgba(0,0,0,0)",
        ),
    )
    fig.layout.width = None

    if not is_galaxy:
        if not strip:
            fig.update_layout(
                height=max(400, int(fig.layout.height or 460)),
                margin=dict(l=18, r=20, t=65 if title else 25, b=85),
                legend=dict(
                    orientation="h", x=0, y=-.18,
                    xanchor="left", yanchor="top",
                ),
            )
        fig.update_xaxes(
            automargin=True,
            gridcolor=rgba(t["secondary"], .075),
            tickfont=dict(color=t["muted"]),
            title_font=dict(color=t["muted"]),
        )
        fig.update_yaxes(
            automargin=True,
            gridcolor=rgba(t["secondary"], .075),
            zerolinecolor=rgba(t["secondary"], .18),
            tickfont=dict(color=t["muted"]),
            title_font=dict(color=t["muted"]),
        )

    if fig.layout.uirevision is None:
        identity = str(kwargs.get("key") or title or "qcl-chart")
        fig.layout.uirevision = hashlib.sha256(identity.encode()).hexdigest()[:16]

    config = {
        "displaylogo": False,
        "responsive": True,
        "displayModeBar": False if strip else "hover",
        "scrollZoom": False,
        "toImageButtonOptions": {
            "format": "png", "filename": "qcl-analytics", "scale": 2,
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

    result = st.plotly_chart(fig, *args, config=config, **kwargs)
    if is_galaxy:
        st.caption(
            "Drag to orbit · pinch or use the toolbar to zoom · hover for stats. "
            "Position visualizes the selected ranking, not another basketball statistic. "
            "Camera movement is optional; enable Low effects to remove the orbit animation."
        )
    return result


def render():
    """Read-only tournament route. Existing JSON remains authoritative."""
    # Reuse the existing loader; do not touch result editing/publishing.
    from qcl_tournament import _load_tournament

    st.title("🏆 Tournament Central")
    try:
        data, teams, series, resolve = _load_tournament()
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).exception("Tournament load failed")
        st.error("Tournament data is unavailable. Check the server logs.")
        return

    t = theme()
    st.subheader(str(data.get("name", "QCL Tournament")))
    st.caption(
        f"{data.get('game_edition', 'QCL')} · "
        f"Season {data.get('season_number', '—')} · "
        f"Best-of-{data.get('best_of', 3)}"
    )

    def label(team_id):
        if team_id is None:
            return "Opponent pending"
        team = teams[team_id]
        seed = team.get("seed")
        return (
            (f"#{seed} " if seed is not None else "")
            + str(team["name"])
        )

    completed = [
        item for item in series.values()
        if item.get("status") == "completed"
    ]
    eliminated = {
        resolve(slot)
        for item in completed
        for slot in item["slots"]
        if resolve(slot) != item["winner_id"]
    }
    columns = st.columns(3)
    columns[0].metric("Teams", len(teams))
    columns[1].metric("In contention", len(teams) - len(eliminated))
    columns[2].metric("Completed series", len(completed))

    rounds = [
        ("opening", "Opening Round"),
        ("quarterfinal", "Quarterfinals"),
        ("semifinal", "Semifinals"),
        ("final", "Championship"),
    ]
    mode = st.radio(
        "Bracket view", ["Full bracket", "By round"],
        horizontal=True, key="qcl_tournament_view",
    )

    byes = set(data.get("opening_round_byes") or [])
    positions = {}
    ordered = {
        round_id: [
            item for item in series.values()
            if item.get("round") == round_id
        ]
        for round_id, _ in rounds
    }

    # Align early rounds with their destinations and center later rounds
    # on their feeder matches. JSON order breaks ties deterministically.
    for column_index, (round_id, _) in enumerate(rounds):
        items = ordered[round_id]
        for index, item in enumerate(items):
            source_positions = [
                positions[slot["winner_of"]][1]
                for slot in item["slots"]
                if "winner_of" in slot and slot["winner_of"] in positions
            ]
            y = (
                sum(source_positions) / len(source_positions)
                if source_positions
                else 90 + index * (600 / max(1, len(items)))
            )
            positions[item["id"]] = (column_index * 300 + 12, y)

    def slot_text(slot):
        team_id = resolve(slot)
        if team_id is not None:
            return label(team_id)
        return "Winner of " + str(slot.get("winner_of", "pending series"))

    def match_markup(item, positioned=False):
        sid = item["id"]
        done = item.get("status") == "completed"
        scores = item.get("wins")
        status = "Final" if done else (
            "In progress" if item.get("status") == "in_progress" else "Pending"
        )
        style = ""
        if positioned:
            x, y = positions[sid]
            style = f' style="left:{x:.1f}px;top:{y:.1f}px"'
        rows = []
        for index, slot in enumerate(item["slots"]):
            tid = resolve(slot)
            winner = done and tid == item.get("winner_id")
            loser = done and not winner
            cls = " winner" if winner else " eliminated" if loser else ""
            score = scores[index] if isinstance(scores, list) else "—"
            bye = (
                '<small>Opening-round bye</small>'
                if slot.get("team_id") in byes
                and item.get("round") == "quarterfinal" else ""
            )
            rows.append(
                f'<div class="team{cls}"><div>'
                f'<span>{esc(slot_text(slot))}</span>{bye}'
                f'</div><b>{esc(score)}</b></div>'
            )
        return (
            f'<article class="match{" positioned" if positioned else ""}"{style}>'
            f'<header><b>{esc(sid)}</b><span>{status}</span></header>'
            + "".join(rows) + "</article>"
        )

    css = """
    *{box-sizing:border-box}
    html,body{margin:0;background:transparent;color:__TEXT__;
        font-family:Inter,system-ui,sans-serif}
    .stage{position:relative;overflow:auto;border-radius:20px;
        border:1px solid __BORDER__;
        background:
            radial-gradient(ellipse at 15% 0%,__GLOW__,transparent 65%),
            __BG__}
    .bracket{position:relative;width:1210px;height:800px}
    .heading{position:absolute;top:22px;color:__ACCENT__;
        font-size:12px;font-weight:850;letter-spacing:.10em;text-transform:uppercase}
    svg{position:absolute;inset:0;pointer-events:none}
    .match{width:276px;border:1px solid __BORDER__;border-radius:14px;
        overflow:hidden;background:__SURFACE__;
        box-shadow:0 12px 28px rgba(0,0,0,.25)}
    .positioned{position:absolute}
    .match header{display:flex;justify-content:space-between;
        padding:9px 12px;background:__SURFACE2__;font-size:10px;
        color:__MUTED__;text-transform:uppercase;letter-spacing:.08em}
    .team{display:flex;justify-content:space-between;align-items:center;
        gap:10px;min-height:42px;padding:9px 12px;font-size:13px;
        border-top:1px solid rgba(255,255,255,.05)}
    .team span{overflow-wrap:anywhere}
    .team b{flex-shrink:0;font-size:17px}
    .team small{display:block;font-size:9px;margin-top:3px;color:__MUTED__}
    .winner{color:__ACCENT__;background:__WINNER__}
    .eliminated{color:__MUTED__}
    .round-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));
        gap:15px;padding:12px}
    .round-list .match{width:100%}
    @media(max-width:500px){
        .round-list{grid-template-columns:1fr}
        .stage{border-radius:12px}
    }
    @media(prefers-reduced-motion:reduce){*{animation:none!important}}
    """
    replacements = {
        "TEXT": t["text"], "ACCENT": t["accent"],
        "MUTED": t["muted"], "SURFACE": t["surface"],
        "SURFACE2": t["surface2"], "BG": t["bg"],
        "BORDER": rgba(t["secondary"], .22),
        "GLOW": rgba(t["nebula"], .25),
        "WINNER": rgba(t["accent"], .07),
    }
    for key, value in replacements.items():
        css = css.replace("__" + key + "__", value)

    if mode == "Full bracket":
        headings = "".join(
            f'<div class="heading" style="left:{index * 300 + 20}px">'
            f'{esc(name)}</div>'
            for index, (_, name) in enumerate(rounds)
        )
        paths = []
        for item in series.values():
            tx, ty = positions[item["id"]]
            for slot_index, slot in enumerate(item["slots"]):
                source = slot.get("winner_of")
                if source not in positions:
                    continue
                sx, sy = positions[source]
                sx += 276
                sy += 64
                end_y = ty + 52 + slot_index * 24
                middle = (sx + tx) / 2
                color = (
                    t["accent"]
                    if series[source].get("status") == "completed"
                    else rgba(t["secondary"], .22)
                )
                paths.append(
                    f'<path d="M {sx} {sy} H {middle} V {end_y} H {tx}" '
                    f'fill="none" stroke="{color}" stroke-width="2"/>'
                )

        body = (
            '<div class="stage"><div class="bracket">'
            + headings
            + '<svg width="1210" height="800" aria-hidden="true">'
            + "".join(paths) + "</svg>"
            + "".join(
                match_markup(item, True)
                for round_id, _ in rounds for item in ordered[round_id]
            )
            + "</div></div>"
        )
        st.caption("Scroll horizontally for later rounds. Use By round on a phone.")
        height = 825
    else:
        selected_round = st.selectbox(
            "Round", [key for key, _ in rounds],
            format_func=lambda key: dict(rounds)[key],
            key="qcl_tournament_round",
        )
        matches = ordered[selected_round]
        body = (
            '<div class="stage"><div class="round-list">'
            + "".join(match_markup(item) for item in matches)
            + "</div></div>"
        )
        height = min(1000, max(210, len(matches) * 160 + 30))

    components.html(
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<style>{css}</style></head><body>{body}</body></html>',
        height=height, scrolling=True,
    )

    st.subheader("Match details")
    selected = st.selectbox(
        "Select a series",
        list(series),
        format_func=lambda sid: (
            f"{sid} · {slot_text(series[sid]['slots'][0])}"
            f" vs. {slot_text(series[sid]['slots'][1])}"
        ),
        key="qcl_tournament_match",
    )
    item = series[selected]
    if item.get("status") == "completed":
        st.success(f"{label(item['winner_id'])} advances.")
        if item.get("round") == "final":
            st.success(f"Champion: {label(item['winner_id'])}")
        if item.get("wins") is not None:
            st.write(
                f"{slot_text(item['slots'][0])}: {item['wins'][0]} · "
                f"{slot_text(item['slots'][1])}: {item['wins'][1]}"
            )
    else:
        st.info(
            "Series in progress."
            if item.get("status") == "in_progress"
            else "Result not recorded."
        )

    st.caption(
        "Scores follow the two displayed participants. "
        "A bye is an advancement, not a played-game win."
    )
    st.caption(
        "Schedule display is not connected in this visual upgrade. "
        "Tournament results do not modify player statistics."
    )

    with st.expander("Team status"):
        champion = next((
            match.get("winner_id")
            for match in series.values()
            if match.get("round") == "final"
            and match.get("status") == "completed"
        ), None)
        rows = []
        for tid, team in sorted(
            teams.items(), key=lambda pair: pair[1].get("seed", 999)
        ):
            rows.append({
                "Seed": team.get("seed"),
                "Team": team["name"],
                "Status": (
                    "Champion" if tid == champion else
                    "Eliminated" if tid in eliminated else
                    "In contention"
                ),
            })
        st.dataframe(rows, use_container_width=True, hide_index=True)
