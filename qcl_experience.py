"""
QCL rotating Galaxy upgrade.

Requires qcl_experience_base.py: a copy of the original qcl_experience.py.

Preserves:
    - Appearance settings and themes
    - Existing non-Galaxy chart transformations
    - Read-only tournament renderer

Adds:
    - Automatic Galaxy rotation
    - Manual orbit and Pause / Resume
    - Scroll / pinch zoom and dedicated zoom buttons
    - Searchable player selection
    - Persistent player statistics
    - Expanded read-only player spotlight

No player statistics or tournament results are modified.
"""

import hashlib
import html
import json
import math
import random
import re

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

import streamlit as st
import streamlit.components.v1 as components

import qcl_experience_base as base


# Preserve the public entry points used by the existing application.
ROOT = base.ROOT
PRESETS = base.PRESETS
COLOR_FIELDS = base.COLOR_FIELDS
FALLBACK = base.FALLBACK

esc = base.esc
rgba = base.rgba
read_config = base.read_config
theme = base.theme
install = base.install
render = base.render


def _plain(value):
    """Strip presentation markup; browser output uses textContent."""
    text = str(value if value is not None else "")
    text = re.sub(r"<br\s*/?>", " · ", text, flags=re.IGNORECASE)
    return html.unescape(re.sub(r"<[^>]*>", "", text)).strip()


def _display(value):
    """Keep source values and formatting without guessing their units."""
    if value is None:
        return "—"

    try:
        if not isinstance(value, (str, bytes)):
            if not math.isfinite(float(value)):
                return "—"
    except (TypeError, ValueError, OverflowError):
        pass

    return _plain(value) or "—"


def _safe_json(text):
    """Protect JSON embedded in an HTML script element."""
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _players(source, t):
    """
    Read the existing Galaxy payload.

    Expected customdata order, matching the original module:
        name, context, GP, PTS, PIE, TS%, hustle
    """
    records = []

    for trace in source.data:
        if trace.type not in {"scatter", "scattergl"}:
            continue

        if (
            trace.customdata is None
            or trace.x is None
            or trace.y is None
        ):
            continue

        rows = list(trace.customdata)
        sizes = trace.marker.size
        trace_color = trace.marker.color

        # Only use simple, validated colors in the isolated UI.
        if (
            not isinstance(trace_color, str)
            or not re.fullmatch(
                r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?",
                trace_color,
            )
        ):
            trace_color = t["secondary"]

        for index, (raw_x, raw_y) in enumerate(zip(trace.x, trace.y)):
            if index >= len(rows):
                continue

            row = rows[index]
            if isinstance(row, (str, bytes)):
                continue

            try:
                row = list(row)
                x = float(raw_x) / 1.35
                y = float(raw_y) / .78
            except (TypeError, ValueError, OverflowError):
                continue

            if (
                len(row) < 7
                or not math.isfinite(x)
                or not math.isfinite(y)
            ):
                continue

            name = _plain(row[0]) or "Unnamed player"
            context = _plain(row[1])
            group = _plain(trace.name)

            identity = name + "|" + context
            seed = int(
                hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12],
                16,
            )
            local = random.Random(seed)

            try:
                if sizes is None:
                    size = 16.0
                else:
                    try:
                        candidate = sizes[index]
                    except (TypeError, IndexError, KeyError):
                        candidate = sizes
                    size = float(candidate)

                if not math.isfinite(size):
                    size = 16.0
            except (TypeError, ValueError, OverflowError):
                size = 16.0

            records.append({
                "id": len(records),
                "name": name,
                "context": context,
                "group": group,
                "gp": _display(row[2]),
                "pts": _display(row[3]),
                "pie": _display(row[4]),
                "ts": _display(row[5]),
                "hustle": _display(row[6]),
                "x": x,
                "y": y,
                "z": local.uniform(-.55, .55),
                "size": max(7, min(13, size * .34)),
                "color": trace_color,
            })

    return records


def galaxy(source, t):
    """Build a true 3D Galaxy with selectable player stars."""
    records = _players(source, t)
    fig = go.Figure()
    rng = random.Random(2701)

    extent = max(
        [
            abs(player[axis])
            for player in records
            for axis in ("x", "y")
        ] or [6]
    )
    span = max(3, extent * 1.18)

    # Decorative stars.
    star_x, star_y, star_z, star_sizes = [], [], [], []

    for _ in range(440 if t["effects"] else 70):
        theta = rng.uniform(0, math.tau)
        height = rng.uniform(-1, 1)
        radius = rng.uniform(span * .85, span * 1.7)
        ring = math.sqrt(max(0, 1 - height * height))

        star_x.append(radius * ring * math.cos(theta))
        star_y.append(radius * ring * math.sin(theta))
        star_z.append(radius * height)
        star_sizes.append(rng.choice([1, 1, 1, 2]))

    fig.add_trace(go.Scatter3d(
        x=star_x,
        y=star_y,
        z=star_z,
        mode="markers",
        marker=dict(
            size=star_sizes,
            color=t["muted"],
            opacity=.35,
        ),
        hoverinfo="skip",
        showlegend=False,
        name="Distant stars",
    ))

    # Spiral nebula dust.
    if t["effects"]:
        dust_x, dust_y, dust_z = [], [], []

        for index in range(300):
            radius = rng.uniform(.15, .88) * span
            angle = (
                (index % 4) * math.pi / 2
                + radius / span * 6
                + rng.gauss(0, .14)
            )

            dust_x.append(radius * math.cos(angle))
            dust_y.append(radius * math.sin(angle))
            dust_z.append(rng.gauss(0, span * .035))

        fig.add_trace(go.Scatter3d(
            x=dust_x,
            y=dust_y,
            z=dust_z,
            mode="markers",
            marker=dict(
                size=9,
                color=t["nebula"],
                opacity=.06,
            ),
            hoverinfo="skip",
            showlegend=False,
            name="Nebula",
        ))

    # Central glow.
    for size, opacity, color in (
        (42, .045, t["secondary"]),
        (23, .10, t["accent"]),
        (7, .85, "#fff0c8"),
    ):
        fig.add_trace(go.Scatter3d(
            x=[0],
            y=[0],
            z=[0],
            mode="markers",
            marker=dict(size=size, color=color, opacity=opacity),
            hoverinfo="skip",
            showlegend=False,
            name="Galactic core",
        ))

    player_trace = len(fig.data)

    fig.add_trace(go.Scatter3d(
        x=[p["x"] for p in records],
        y=[p["y"] for p in records],
        z=[p["z"] for p in records],
        customdata=[p["id"] for p in records],
        text=[html.escape(p["name"]) for p in records],
        mode="markers",
        marker=dict(
            size=[p["size"] for p in records],
            color=[p["color"] for p in records],
            opacity=.97,
            line=dict(
                color="rgba(255,255,255,.75)",
                width=.7,
            ),
        ),
        hovertemplate=(
            "<b>%{text}</b>"
            "<br>Click to pin player stats"
            "<extra></extra>"
        ),
        showlegend=False,
        name="Players",
    ))

    selection_trace = len(fig.data)

    fig.add_trace(go.Scatter3d(
        x=[],
        y=[],
        z=[],
        text=[],
        mode="markers+text",
        textposition="top center",
        textfont=dict(color=t["text"], size=13),
        marker=dict(
            size=21,
            color=t["accent"],
            opacity=.8,
            symbol="circle-open",
            line=dict(color=t["accent"], width=3),
        ),
        hoverinfo="skip",
        showlegend=False,
        name="Selected player",
    ))

    axis = dict(
        visible=False,
        showbackground=False,
        showgrid=False,
        zeroline=False,
        range=[-span, span],
    )

    fig.update_layout(
        autosize=True,
        paper_bgcolor=t["bg"],
        plot_bgcolor=t["bg"],
        margin=dict(l=0, r=0, t=0, b=0),
        showlegend=False,
        font=dict(
            family="Inter, system-ui, sans-serif",
            color=t["text"],
        ),
        hoverlabel=dict(
            bgcolor=t["surface2"],
            bordercolor=t["secondary"],
            font=dict(color=t["text"], size=13),
        ),
        scene=dict(
            xaxis=dict(axis),
            yaxis=dict(axis),
            zaxis=dict(axis),
            aspectmode="cube",
            bgcolor=t["bg"],
            dragmode="orbit",
            camera=dict(
                eye=dict(x=1.35, y=1.35, z=.92),
                center=dict(x=0, y=0, z=0),
                up=dict(x=0, y=0, z=1),
            ),
        ),
        uirevision="qcl-rotating-galaxy-v3",
        meta=dict(
            players=records,
            player_trace=player_trace,
            selection_trace=selection_trace,
            effects=bool(t["effects"]),
            title=_plain(source.layout.title.text) or "Player Galaxy",
        ),
    )
    return fig


GALAXY_DOCUMENT = r"""
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root {
    --bg:__BG__;
    --surface:__SURFACE__;
    --surface2:__SURFACE2__;
    --ink:__TEXT__;
    --muted:__MUTED__;
    --accent:__ACCENT__;
    --secondary:__SECONDARY__;
    --line:__BORDER__;
}
* { box-sizing:border-box }
html,body {
    margin:0;
    color:var(--ink);
    background:transparent;
    font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;
}
button,input,select { font:inherit }
button {
    min-height:42px;
    padding:9px 13px;
    color:var(--ink);
    background:var(--surface2);
    border:1px solid var(--line);
    border-radius:11px;
    cursor:pointer;
}
button:hover { border-color:var(--secondary) }
button:disabled { opacity:.45;cursor:not-allowed }
button:focus-visible,input:focus-visible,select:focus-visible {
    outline:2px solid var(--secondary);
    outline-offset:3px;
}
button.primary {
    background:var(--accent);
    color:var(--bg);
    border-color:var(--accent);
    font-weight:800;
}
[hidden] { display:none!important }
.shell {
    overflow:hidden;
    border:1px solid var(--line);
    border-radius:22px;
    background:var(--bg);
}
.header {
    display:flex;
    align-items:center;
    justify-content:space-between;
    gap:16px;
    padding:20px;
    background:linear-gradient(135deg,var(--surface2),var(--surface));
    border-bottom:1px solid var(--line);
}
.kicker {
    margin:0 0 7px;
    color:var(--accent);
    font-size:10px;
    font-weight:800;
    letter-spacing:.15em;
    text-transform:uppercase;
}
h1,h2,h3,p { margin-top:0 }
h1 { margin-bottom:5px;font-size:24px;letter-spacing:-.04em }
h2 { margin-bottom:8px;font-size:25px;overflow-wrap:anywhere }
h3 { font-size:16px }
.muted { color:var(--muted);font-size:12px;line-height:1.65 }
.header .muted { margin-bottom:0 }
.badge {
    display:inline-block;
    padding:6px 10px;
    border:1px solid var(--line);
    border-radius:999px;
    color:var(--secondary);
    font-size:11px;
    overflow-wrap:anywhere;
}
.workspace {
    display:grid;
    grid-template-columns:minmax(0,1fr) 310px;
}
.scene { min-width:0 }
.controls {
    display:flex;
    flex-wrap:wrap;
    align-items:center;
    gap:7px;
    padding:12px;
}
.controls button { font-size:12px }
#motion {
    padding:0 15px 8px;
    margin:0;
    font-size:11px;
    color:var(--secondary);
}
#plot { width:100%;height:480px }
.help { padding:0 16px 16px;margin:0 }
.sidebar {
    padding:20px;
    border-left:1px solid var(--line);
    background:var(--surface);
    min-width:0;
}
label {
    display:block;
    font-size:11px;
    color:var(--muted);
    margin-bottom:7px;
}
input,select {
    width:100%;
    min-height:43px;
    padding:10px;
    color:var(--ink);
    background:var(--bg);
    border:1px solid var(--line);
    border-radius:10px;
}
select { margin-top:8px }
#matches { margin:8px 0 18px;font-size:11px;color:var(--muted) }
.empty {
    padding:20px 14px;
    border:1px dashed var(--line);
    border-radius:14px;
}
.empty p { margin-bottom:0 }
.identity {
    padding-top:17px;
    border-top:1px solid var(--line);
}
.avatar {
    display:grid;
    place-items:center;
    width:54px;
    height:60px;
    margin-bottom:12px;
    border:1px solid var(--line);
    border-radius:15px;
    color:var(--accent);
    background:var(--surface2);
    font-size:22px;
    font-weight:850;
}
.context { white-space:pre-line;overflow-wrap:anywhere }
.metrics {
    display:grid;
    grid-template-columns:repeat(2,minmax(0,1fr));
    gap:9px;
    margin:15px 0;
}
.metric {
    min-width:0;
    padding:12px;
    border:1px solid var(--line);
    border-radius:12px;
    background:var(--bg);
}
.metric dt {
    color:var(--muted);
    font-size:10px;
    letter-spacing:.08em;
    margin-bottom:7px;
}
.metric dd {
    margin:0;
    font-size:23px;
    font-weight:800;
    letter-spacing:-.04em;
    overflow-wrap:anywhere;
}
.actions { display:grid;gap:8px }
.footer {
    padding:12px 17px;
    border-top:1px solid var(--line);
    color:var(--muted);
    font-size:11px;
    line-height:1.65;
}
#dialog {
    position:fixed;
    inset:0;
    z-index:50;
    display:flex;
    justify-content:center;
    align-items:center;
    padding:16px;
    background:rgba(0,0,0,.78);
}
.profile {
    width:100%;
    max-width:850px;
    max-height:calc(100vh - 32px);
    overflow:auto;
    border:1px solid var(--line);
    border-radius:22px;
    background:var(--surface);
    box-shadow:0 30px 90px rgba(0,0,0,.5);
}
.profile-nav {
    display:flex;
    align-items:center;
    justify-content:space-between;
    gap:14px;
    padding:14px 20px;
    border-bottom:1px solid var(--line);
}
.profile-nav .kicker { margin:0 }
.hero {
    display:flex;
    align-items:center;
    gap:22px;
    padding:28px;
    background:
        radial-gradient(ellipse at 100% 0%,__GLOW__,transparent 65%),
        var(--surface2);
}
.hero .avatar {
    flex-shrink:0;
    width:105px;
    height:125px;
    margin:0;
    font-size:38px;
    background:var(--bg);
    border-radius:20px;
}
.hero h2 { font-size:35px;letter-spacing:-.04em }
.hero p { margin-bottom:8px }
.profile-body { padding:24px }
.profile .metrics {
    grid-template-columns:repeat(4,minmax(0,1fr));
    margin-top:0;
}
.tabs {
    display:flex;
    gap:8px;
    padding:8px 0 17px;
    margin-bottom:20px;
    border-bottom:1px solid var(--line);
}
.tabs button[aria-selected="true"] {
    color:var(--bg);
    background:var(--accent);
    border-color:var(--accent);
    font-weight:800;
}
.story {
    padding-left:15px;
    border-left:3px solid var(--accent);
}
.story p { color:var(--muted);font-size:14px;line-height:1.8 }
.details { margin:0 }
.detail {
    display:flex;
    justify-content:space-between;
    gap:20px;
    padding:13px 0;
    border-bottom:1px solid var(--line);
}
.detail dt { color:var(--muted);font-size:13px }
.detail dd {
    margin:0;
    text-align:right;
    font-size:15px;
    font-weight:750;
    overflow-wrap:anywhere;
}
#error {
    margin:12px;
    padding:15px;
    border:1px solid var(--line);
    border-radius:12px;
}
@media(max-width:740px) {
    .workspace { grid-template-columns:1fr }
    .header { padding:16px }
    h1 { font-size:21px }
    .sidebar {
        border-left:0;
        border-top:1px solid var(--line);
        padding:17px;
    }
    #plot { height:340px }
    .hero { gap:15px;padding:20px }
    .hero .avatar { width:70px;height:85px;font-size:28px }
    .hero h2 { font-size:26px }
    .profile-body { padding:18px }
    .profile .metrics { grid-template-columns:repeat(2,minmax(0,1fr)) }
}
@media(prefers-reduced-motion:reduce) {
    * { scroll-behavior:auto!important }
}
</style>
</head>
<body>
<main class="shell" id="main">
    <header class="header">
        <div>
            <p class="kicker">QCL · Player discovery</p>
            <h1 id="title">Player Galaxy</h1>
            <p class="muted">Explore the stars. Pin a player. Keep the stats in view.</p>
        </div>
        <span class="badge" id="player-count"></span>
    </header>

    <div class="workspace">
        <section class="scene" aria-label="Interactive player Galaxy">
            <div class="controls">
                <button id="rotate" type="button">Pause</button>
                <button id="orbit" type="button" aria-pressed="true">Orbit</button>
                <button id="pan" type="button" aria-pressed="false">Pan</button>
                <button id="zoom-in" type="button">Zoom in</button>
                <button id="zoom-out" type="button">Zoom out</button>
                <button id="reset" type="button">Reset view</button>
            </div>
            <p id="motion" role="status" aria-live="polite"></p>
            <div id="error" class="muted" hidden></div>
            <div id="plot"></div>
            <p class="help muted">
                Drag to orbit · scroll or pinch to zoom · click a player to pin stats.
                Dragging or zooming pauses rotation; choose Resume to rotate again.
            </p>
        </section>

        <aside class="sidebar" aria-label="Player selection and pinned statistics">
            <label for="search">Find a player</label>
            <input
                id="search"
                type="search"
                placeholder="Search name, context, or group"
                autocomplete="off"
            >
            <label for="picker" style="margin-top:12px">Select player</label>
            <select id="picker"></select>
            <p id="matches" role="status"></p>

            <div id="empty" class="empty">
                <h3>Choose your star</h3>
                <p class="muted">
                    Click a player in the Galaxy or select a name above.
                    Their stats stay here while the Galaxy rotates.
                </p>
            </div>

            <section id="selected" hidden aria-label="Pinned player">
                <div class="identity">
                    <div class="avatar" id="initials" aria-hidden="true"></div>
                    <p class="kicker">Pinned player</p>
                    <h2 id="name"></h2>
                    <p class="muted context" id="context"></p>
                    <span class="badge" id="group"></span>
                </div>
                <dl class="metrics" id="mini-stats"></dl>
                <div class="actions">
                    <button id="open" class="primary" type="button">
                        Open player spotlight
                    </button>
                    <button id="clear" type="button">Clear selection</button>
                </div>
            </section>
        </aside>
    </div>

    <footer class="footer">
        Positions visualize the source chart's selected ranking—not a new
        basketball statistic. Values use the existing Galaxy payload.
        This is a read-only view.
    </footer>
</main>

<div id="dialog" hidden>
    <section
        class="profile"
        role="dialog"
        aria-modal="true"
        aria-labelledby="profile-name"
    >
        <div class="profile-nav">
            <p class="kicker">QCL · Player spotlight</p>
            <button id="close" type="button">Back to Galaxy</button>
        </div>
        <div class="hero">
            <div class="avatar" id="profile-initials" aria-hidden="true"></div>
            <div style="min-width:0">
                <p class="kicker">Player dossier</p>
                <h2 id="profile-name"></h2>
                <p class="muted context" id="profile-context"></p>
                <span class="badge" id="profile-group"></span>
            </div>
        </div>
        <div class="profile-body">
            <dl class="metrics" id="profile-metrics"></dl>

            <div class="tabs" role="tablist" aria-label="Player spotlight sections">
                <button
                    id="overview-tab"
                    type="button"
                    role="tab"
                    aria-selected="true"
                    aria-controls="overview-panel"
                >Overview</button>
                <button
                    id="stats-tab"
                    type="button"
                    role="tab"
                    aria-selected="false"
                    aria-controls="stats-panel"
                    tabindex="-1"
                >Stats</button>
            </div>

            <section
                id="overview-panel"
                role="tabpanel"
                aria-labelledby="overview-tab"
            >
                <div class="story">
                    <h3>Player snapshot</h3>
                    <p id="snapshot"></p>
                </div>
                <p class="muted">
                    This spotlight uses the statistics already supplied by the
                    Galaxy. It does not invent awards, scouting grades, or
                    additional profile information.
                </p>
            </section>

            <section
                id="stats-panel"
                role="tabpanel"
                aria-labelledby="stats-tab"
                hidden
            >
                <dl class="details" id="all-stats"></dl>
                <p class="muted" style="margin-top:16px">
                    Source formatting is preserved. PTS and percentage fields
                    are not recalculated or assigned new units.
                </p>
            </section>
        </div>
    </section>
</div>

<script id="figure-data" type="application/json">__FIGURE__</script>
<script>__PLOTLY__</script>
<script>
(() => {
    "use strict";

    const $ = id => document.getElementById(id);
    const figure = JSON.parse($("figure-data").textContent);
    const meta = figure.layout.meta;
    const players = meta.players;
    const plot = $("plot");
    const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");

    const initialCamera = JSON.parse(
        JSON.stringify(figure.layout.scene.camera)
    );

    let camera = JSON.parse(JSON.stringify(initialCamera));
    let selected = null;
    let rotating = Boolean(meta.effects) && !motionQuery.matches;
    let updating = false;
    let disposed = false;
    let lastFrame = 0;
    let previousFrame = 0;
    let returnFocus = null;
    let interactionStart = null;
    let interactionWasRotating = false;
    let interactionMoved = false;
    let resumeAfterClick = false;

    const fields = [
        ["GP", "gp"],
        ["PTS", "pts"],
        ["PIE", "pie"],
        ["TS%", "ts"],
        ["HUSTLE", "hustle"]
    ];

    function text(id, value) {
        $(id).textContent = value == null ? "" : String(value);
    }

    function initials(name) {
        return name.trim().split(/\s+/).slice(0, 2)
            .map(word => Array.from(word)[0] || "")
            .join("").toUpperCase();
    }

    function motionAllowed() {
        return Boolean(meta.effects) && !motionQuery.matches;
    }

    function updateMotion() {
        $("rotate").disabled = !motionAllowed();
        $("rotate").textContent = rotating ? "Pause" : "Resume";
        $("rotate").setAttribute("aria-pressed", String(rotating));

        text(
            "motion",
            !meta.effects
                ? "Low effects: automatic rotation is off. Manual orbit is available."
                : motionQuery.matches
                    ? "Reduced motion: automatic rotation is off. Manual orbit is available."
                    : rotating
                        ? "Rotating Galaxy · player stats remain pinned"
                        : "Rotation paused · choose Resume to continue"
        );
    }

    function pause() {
        rotating = false;
        resumeAfterClick = false;
        updateMotion();
    }

    function mergeCamera(next) {
        if (!next) return;
        for (const key of ["eye", "center", "up"]) {
            if (next[key]) {
                camera[key] = {...camera[key], ...next[key]};
            }
        }
        if (next.projection) {
            camera.projection = {...next.projection};
        }
    }

    async function setCamera(next) {
        if (updating || disposed) return;
        updating = true;
        camera = JSON.parse(JSON.stringify(next));

        try {
            await Plotly.relayout(plot, {"scene.camera": camera});
        } finally {
            updating = false;
        }
    }

    function metrics(target, player, entries) {
        const container = $(target);
        container.replaceChildren();

        for (const [label, key] of entries) {
            const cell = document.createElement("div");
            cell.className = "metric";

            const dt = document.createElement("dt");
            dt.textContent = label;

            const dd = document.createElement("dd");
            dd.textContent = player[key];

            cell.append(dt, dd);
            container.append(cell);
        }
    }

    function filterPlayers() {
        const query = $("search").value.trim().toLowerCase();
        const matched = players.filter(player => (
            player.name + " " + player.context + " " + player.group
        ).toLowerCase().includes(query));

        const picker = $("picker");
        picker.replaceChildren();

        const prompt = document.createElement("option");
        prompt.value = "";
        prompt.textContent = matched.length
            ? "Choose a player…"
            : "No matching players";
        picker.append(prompt);

        const sorted = [...matched].sort((a, b) =>
            a.name.localeCompare(b.name)
        );

        for (const player of sorted) {
            const option = document.createElement("option");
            option.value = String(player.id);
            option.textContent = player.name + (
                player.context ? " · " + player.context : ""
            );
            picker.append(option);
        }

        if (
            selected !== null
            && matched.some(player => player.id === selected)
        ) {
            picker.value = String(selected);
        }

        text("matches", `${matched.length} of ${players.length} players`);
    }

    function selectPlayer(id) {
        const player = players.find(item => item.id === id);
        if (!player) return;

        selected = id;
        $("empty").hidden = true;
        $("selected").hidden = false;

        text("initials", initials(player.name));
        text("name", player.name);
        text("context", player.context || "No additional context supplied");
        text("group", player.group || "Galaxy player");

        metrics("mini-stats", player, fields);

        // Selection does not change the camera or interrupt rotation.
        Plotly.restyle(plot, {
            x: [[player.x]],
            y: [[player.y]],
            z: [[player.z]],
            text: [[
                player.name.replace(/[&<>"']/g, character => ({
                    "&": "&amp;",
                    "<": "&lt;",
                    ">": "&gt;",
                    '"': "&quot;",
                    "'": "&#39;"
                })[character])
            ]]
        }, [meta.selection_trace]);

        filterPlayers();
    }

    function clearSelection() {
        selected = null;
        $("empty").hidden = false;
        $("selected").hidden = true;

        Plotly.restyle(plot, {
            x: [[]],
            y: [[]],
            z: [[]],
            text: [[]]
        }, [meta.selection_trace]);

        filterPlayers();
    }

    function showTab(tab) {
        const overview = tab === "overview";

        $("overview-tab").setAttribute("aria-selected", String(overview));
        $("stats-tab").setAttribute("aria-selected", String(!overview));

        $("overview-tab").tabIndex = overview ? 0 : -1;
        $("stats-tab").tabIndex = overview ? -1 : 0;

        $("overview-panel").hidden = !overview;
        $("stats-panel").hidden = overview;
    }

    function openProfile() {
        const player = players.find(item => item.id === selected);
        if (!player) return;

        // The same plot remains mounted behind the spotlight.
        // Resume is explicit after reading the profile.
        pause();
        returnFocus = document.activeElement;

        text("profile-initials", initials(player.name));
        text("profile-name", player.name);
        text(
            "profile-context",
            player.context || "No additional context supplied"
        );
        text("profile-group", player.group || "Galaxy player");

        metrics("profile-metrics", player, fields.slice(0, 4));

        text(
            "snapshot",
            `${player.name} — GP: ${player.gp}; PTS: ${player.pts}; ` +
            `PIE: ${player.pie}; TS%: ${player.ts}; Hustle: ${player.hustle}.`
        );

        const details = $("all-stats");
        details.replaceChildren();

        for (const [label, key] of fields) {
            const row = document.createElement("div");
            row.className = "detail";

            const dt = document.createElement("dt");
            dt.textContent = label;

            const dd = document.createElement("dd");
            dd.textContent = player[key];

            row.append(dt, dd);
            details.append(row);
        }

        showTab("overview");
        $("dialog").hidden = false;
        $("main").inert = true;
        $("close").focus();
    }

    function closeProfile() {
        $("dialog").hidden = true;
        $("main").inert = false;
        if (returnFocus && returnFocus.isConnected) returnFocus.focus();
    }

    function zoom(factor) {
        pause();

        const next = JSON.parse(JSON.stringify(camera));
        const eye = next.eye;
        const length = Math.hypot(eye.x, eye.y, eye.z);

        if (length < .001) return;

        const newLength = Math.max(.35, Math.min(8, length * factor));
        const ratio = newLength / length;

        next.eye = {
            x: eye.x * ratio,
            y: eye.y * ratio,
            z: eye.z * ratio
        };

        void setCamera(next);
    }

    function dragMode(mode) {
        pause();
        $("orbit").setAttribute("aria-pressed", String(mode === "orbit"));
        $("pan").setAttribute("aria-pressed", String(mode === "pan"));
        void Plotly.relayout(plot, {"scene.dragmode": mode});
    }

    function animate(timestamp) {
        if (disposed) return;

        const delta = previousFrame
            ? Math.min(timestamp - previousFrame, 100)
            : 0;

        previousFrame = timestamp;

        // Limit camera updates to approximately 15 FPS.
        if (
            rotating
            && !document.hidden
            && !updating
            && timestamp - lastFrame >= 66
        ) {
            const elapsed = Math.min(timestamp - lastFrame, 100);
            lastFrame = timestamp;

            const next = JSON.parse(JSON.stringify(camera));
            const angle = .11 * ((elapsed || delta) / 1000);
            const cosine = Math.cos(angle);
            const sine = Math.sin(angle);
            const eye = next.eye;

            // Rotate around the vertical axis without changing zoom,
            // center, elevation, or the player's selected position.
            next.eye = {
                x: eye.x * cosine - eye.y * sine,
                y: eye.x * sine + eye.y * cosine,
                z: eye.z
            };

            void setCamera(next);
        }

        requestAnimationFrame(animate);
    }

    $("search").addEventListener("input", filterPlayers);

    $("picker").addEventListener("change", event => {
        if (event.target.value !== "") {
            selectPlayer(Number(event.target.value));
        }
    });

    $("rotate").addEventListener("click", () => {
        if (!motionAllowed()) return;
        rotating = !rotating;
        lastFrame = performance.now();
        updateMotion();
    });

    $("orbit").addEventListener("click", () => dragMode("orbit"));
    $("pan").addEventListener("click", () => dragMode("pan"));

    $("zoom-in").addEventListener("click", () => zoom(.8));
    $("zoom-out").addEventListener("click", () => zoom(1.25));

    $("reset").addEventListener("click", () => {
        pause();
        $("orbit").setAttribute("aria-pressed", "true");
        $("pan").setAttribute("aria-pressed", "false");
        void Plotly.relayout(plot, {"scene.dragmode": "orbit"});
        void setCamera(initialCamera);
    });

    $("open").addEventListener("click", openProfile);
    $("clear").addEventListener("click", clearSelection);
    $("close").addEventListener("click", closeProfile);

    $("overview-tab").addEventListener("click", () => showTab("overview"));
    $("stats-tab").addEventListener("click", () => showTab("stats"));

    for (const id of ["overview-tab", "stats-tab"]) {
        $(id).addEventListener("keydown", event => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
                return;
            }

            event.preventDefault();

            const overview = event.key === "Home"
                || (
                    event.key !== "End"
                    && id === "stats-tab"
                );

            showTab(overview ? "overview" : "stats");
            $(overview ? "overview-tab" : "stats-tab").focus();
        });
    }

    $("dialog").addEventListener("click", event => {
        if (event.target === $("dialog")) closeProfile();
    });

    document.addEventListener("keydown", event => {
        if ($("dialog").hidden) return;

        if (event.key === "Escape") {
            event.preventDefault();
            closeProfile();
            return;
        }

        if (event.key === "Tab") {
            const focusable = Array.from(
                $("dialog").querySelectorAll(
                    'button:not([disabled]):not([tabindex="-1"])'
                )
            ).filter(element => element.getClientRects().length);

            const first = focusable[0];
            const last = focusable[focusable.length - 1];

            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        }
    });

    if (motionQuery.addEventListener) {
        motionQuery.addEventListener("change", () => {
            pause();
            updateMotion();
        });
    }

    window.addEventListener("pagehide", () => {
        disposed = true;
        Plotly.purge(plot);
    });

    text("title", meta.title);
    text("player-count", `${players.length} players`);
    filterPlayers();
    updateMotion();

    Plotly.newPlot(plot, figure.data, figure.layout, {
        responsive:true,
        displaylogo:false,
        displayModeBar:false,
        scrollZoom:true
    }).then(() => {
        plot.on("plotly_relayout", event => {
            if (event["scene.camera"]) {
                mergeCamera(event["scene.camera"]);
            }

            // Capture granular camera updates as well.
            for (const vector of ["eye", "center", "up"]) {
                const objectKey = `scene.camera.${vector}`;

                if (event[objectKey]) {
                    camera[vector] = {
                        ...camera[vector],
                        ...event[objectKey]
                    };
                }

                for (const axis of ["x", "y", "z"]) {
                    const key = `${objectKey}.${axis}`;
                    if (event[key] !== undefined) {
                        camera[vector][axis] = event[key];
                    }
                }
            }
        });

        plot.on("plotly_click", event => {
            const point = (event.points || []).find(
                item => item.curveNumber === meta.player_trace
            );

            if (!point) return;
            selectPlayer(Number(point.customdata));
        });

        // Freeze the camera on pointer-down so clicking stars is reliable.
        // A click resumes prior rotation; an actual drag leaves it paused.
        plot.addEventListener("pointerdown", event => {
            if (interactionStart !== null) {
                interactionMoved = true;
                resumeAfterClick = false;
                pause();
                return;
            }

            interactionStart = {
                x:event.clientX,
                y:event.clientY,
                pointerId:event.pointerId
            };
            interactionWasRotating = rotating;
            interactionMoved = false;
            rotating = false;
        }, {capture:true});

        window.addEventListener("pointermove", event => {
            if (!interactionStart) return;

            const distance = Math.hypot(
                event.clientX - interactionStart.x,
                event.clientY - interactionStart.y
            );

            if (distance > 5) {
                interactionMoved = true;
                updateMotion();
            }
        }, {passive:true});

        window.addEventListener("pointerup", event => {
            if (!interactionStart) return;
            if (event.pointerId !== interactionStart.pointerId) return;

            resumeAfterClick = interactionWasRotating && !interactionMoved;
            interactionStart = null;

            if (resumeAfterClick && motionAllowed() && $("dialog").hidden) {
                rotating = true;
            }

            resumeAfterClick = false;
            updateMotion();
        });

        window.addEventListener("pointercancel", () => {
            interactionStart = null;
            pause();
        });

        plot.addEventListener("wheel", () => pause(), {
            capture:true,
            passive:true
        });

        plot.addEventListener("dblclick", () => pause(), {
            capture:true
        });

        if (window.ResizeObserver) {
            const observer = new ResizeObserver(() => {
                if (!disposed) Plotly.Plots.resize(plot);
            });
            observer.observe(plot);
        }

        requestAnimationFrame(animate);
    }).catch(error => {
        $("error").hidden = false;
        text(
            "error",
            "The 3D Galaxy could not start. Check that WebGL is enabled. " +
            "You can still select players and read their statistics."
        );

        console.error("QCL Galaxy failed:", error);
        pause();
    });
})();
</script>
</body>
</html>
"""


def _render_galaxy(source, t):
    fig = galaxy(source, t)

    if not fig.layout.meta["players"]:
        st.info("No player data is available for this Galaxy selection.")
        return None

    tokens = {
        "__BG__": t["bg"],
        "__SURFACE__": t["surface"],
        "__SURFACE2__": t["surface2"],
        "__TEXT__": t["text"],
        "__MUTED__": t["muted"],
        "__ACCENT__": t["accent"],
        "__SECONDARY__": t["secondary"],
        "__BORDER__": rgba(t["secondary"], .22),
        "__GLOW__": rgba(t["nebula"], .34),
        "__FIGURE__": _safe_json(fig.to_json()),
        # Bundle the Plotly JavaScript version installed with Python.
        # No external JavaScript CDN or asset URL is required.
        "__PLOTLY__": get_plotlyjs(),
    }

    # One replacement pass: data is never interpreted as template tokens.
    pattern = re.compile("|".join(re.escape(key) for key in tokens))
    document = pattern.sub(
        lambda match: tokens[match.group(0)],
        GALAXY_DOCUMENT,
    )

    # Newer Streamlit versions provide st.iframe.
    # Keep compatibility with installations using components.html.
    iframe = getattr(st, "iframe", None)

    if callable(iframe):
        iframe(document, height=1050)
    else:
        components.html(
            document,
            height=1050,
            scrolling=True,
        )

    st.caption(
        "The Galaxy rotates automatically unless Low effects or reduced "
        "motion is enabled. Dragging, zooming, or opening the spotlight "
        "pauses rotation. Choose Resume to continue. "
        "Player selection and camera state are kept while this view remains "
        "mounted; changing app filters or rerunning the page can reset them."
    )

    return None


def chart(figure, *args, **kwargs):
    """
    Existing shared chart entry point.

    Only Player Galaxy charts use the new interactive viewer.
    Everything else is delegated to the original implementation.

    Galaxy interactions stay inside the iframe and do not emit Streamlit
    selection events or use st.plotly_chart-specific return values.
    """
    source = go.Figure(figure)
    title = str(source.layout.title.text or "")

    if "Player Galaxy" not in title:
        return base.chart(figure, *args, **kwargs)

    return _render_galaxy(source, theme())