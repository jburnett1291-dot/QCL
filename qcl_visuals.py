"""
Shared QCL click-to-rotate cards.

All dynamic text is HTML-escaped.
The context argument is the calling app's globals dictionary.
It is not retained in module-level state.
"""

import base64
import html
import math
import re
import urllib.parse

import streamlit as st


CSS = """
<style>
.qv-card {
    --qv-accent:#f4cf76;
    position:relative;
    margin:10px 0 20px;
    width:100%;
    height:390px;
    perspective:1400px;
    border:0;
    background:transparent;
}
.qv-card > summary {
    display:block;
    list-style:none;
    position:relative;
    width:100%;
    height:100%;
    cursor:pointer;
    border-radius:22px;
    outline:none;
    -webkit-tap-highlight-color:transparent;
}
.qv-card > summary::-webkit-details-marker {display:none}
.qv-card > summary::marker {content:""}
.qv-card > summary:focus-visible {
    outline:3px solid #64d8ff;
    outline-offset:5px;
}
.qv-inner {
    display:block;
    position:relative;
    width:100%;
    height:100%;
    transform-style:preserve-3d;
    transition:transform .65s cubic-bezier(.22,.75,.15,1);
}
.qv-card[open] .qv-inner {transform:rotateY(180deg)}
.qv-face {
    box-sizing:border-box;
    display:flex;
    flex-direction:column;
    position:absolute;
    inset:0;
    padding:20px;
    overflow:auto;
    border:1px solid rgba(168,191,227,.18);
    border-radius:22px;
    backface-visibility:hidden;
    -webkit-backface-visibility:hidden;
    color:#f4f7ff;
    background:
        radial-gradient(ellipse at 10% 0%,rgba(100,216,255,.10),transparent 65%),
        linear-gradient(145deg,#182132,#0d131f);
    box-shadow:0 16px 40px rgba(0,0,0,.22);
    text-align:left;
}
.qv-face::before {
    content:"";
    position:absolute;
    top:0; left:20px; right:20px; height:2px;
    background:linear-gradient(90deg,var(--qv-accent),transparent);
}
.qv-front {visibility:visible}
.qv-back {transform:rotateY(180deg);visibility:hidden}
.qv-card[open] .qv-front {visibility:hidden}
.qv-card[open] .qv-back {visibility:visible}
.qv-top {
    display:flex;align-items:center;justify-content:space-between;
    gap:8px;margin-bottom:12px;
}
.qv-kicker {
    color:var(--qv-accent);
    font-size:10px;
    font-weight:850;
    letter-spacing:.14em;
    text-transform:uppercase;
}
.qv-rank {
    color:#a5b8d4;font-size:11px;font-weight:800;
}
.qv-art {
    display:block;
    width:100%;
    min-height:0;
    height:210px;
    object-fit:contain;
    border-radius:12px;
    background:rgba(2,6,14,.3);
}
.qv-placeholder {
    display:flex;align-items:center;justify-content:center;
    flex:1;min-height:80px;
    color:var(--qv-accent);
    font-size:64px;font-weight:900;letter-spacing:-.08em;
}
.qv-name {
    display:block;
    margin-top:12px;
    font-size:22px;font-weight:850;
    line-height:1.12;letter-spacing:-.045em;
    overflow-wrap:anywhere;
}
.qv-meta {
    display:block;margin-top:6px;
    font-size:11px;color:#91a5c2;line-height:1.45;
}
.qv-headline {
    display:flex;align-items:baseline;gap:8px;margin-top:12px;
}
.qv-value {font-size:29px;font-weight:900;letter-spacing:-.05em}
.qv-unit {font-size:10px;color:#91a5c2;letter-spacing:.08em;text-transform:uppercase}
.qv-hint {
    display:block;margin-top:auto;padding-top:12px;
    color:#8195b1;font-size:9px;font-weight:750;
    letter-spacing:.12em;text-transform:uppercase;
}
.qv-stats {
    display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
    gap:8px;margin-top:16px;
}
.qv-stat {
    display:flex;flex-direction:column;gap:5px;
    padding:11px;border:1px solid rgba(166,190,225,.09);
    border-radius:12px;background:rgba(255,255,255,.025);
    overflow-wrap:anywhere;
}
.qv-stat-label {
    font-size:9px;font-weight:800;letter-spacing:.08em;
    color:#8fa3bf;text-transform:uppercase;
}
.qv-stat-value {font-size:15px;font-weight:800;color:#edf4ff}
.qv-note {display:block;color:#a8bad3;font-size:12px;line-height:1.55;margin-top:12px}
.qv-links {display:flex;gap:12px;flex-wrap:wrap;margin-top:16px}
.qv-links a {font-size:12px;color:#64d8ff;text-decoration:none}
.qv-grid {
    display:grid;
    grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));
    gap:16px;
}
.qv-grid .qv-card {margin:0;height:400px}
.qv-compact {height:210px}
.qv-compact .qv-name {font-size:20px}
.qv-compact .qv-front .qv-meta {max-width:90%}
.qv-compact .qv-headline {margin-top:auto}
.qv-compact .qv-back .qv-name {font-size:16px;margin-top:0}
.qv-compact .qv-stats {margin-top:10px;gap:6px}
.qv-compact .qv-stat {padding:7px}
.qv-compact .qv-stat-value {font-size:13px}
.qv-compact .qv-stat-label {font-size:8px}
[data-testid="stPlotlyChart"] {
    border:1px solid rgba(168,191,227,.12);
    border-radius:22px;
    padding:14px 12px 2px;
    overflow:hidden;
    background:
        radial-gradient(ellipse at 5% 0%,rgba(100,216,255,.055),transparent 60%),
        linear-gradient(145deg,#141c2b,#0e1521);
    box-shadow:0 16px 45px rgba(0,0,0,.16);
}
@media(max-width:640px) {
    .qv-grid {grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
    .qv-grid .qv-card {height:365px}
    .qv-grid .qv-face {padding:12px}
    .qv-grid .qv-art {height:175px}
    .qv-grid .qv-name {font-size:17px}
    .qv-grid .qv-stats {gap:5px}
    .qv-grid .qv-stat {padding:7px}
    [data-testid="stPlotlyChart"] {padding:5px 2px 0;border-radius:16px}
}
@media(prefers-reduced-motion:reduce) {
    .qv-inner {transition:none}
}
</style>
"""


def install_styles():
    st.markdown(CSS, unsafe_allow_html=True)


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def safe_url(value, images=False):
    value = str(value or "").strip()
    if images and re.match(
        r"^data:image/(png|jpeg|jpg|webp|gif);base64,", value, re.I
    ):
        return value
    try:
        parsed = urllib.parse.urlparse(value)
        if parsed.scheme == "https" and parsed.netloc:
            return value
    except ValueError:
        pass
    return ""


def accent(value):
    value = str(value or "")
    return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else "#f4cf76"


def fmt(value):
    if value is None or str(value) in {"", "nan", "None", "<NA>"}:
        return "—"
    try:
        number = float(value)
        if not math.isfinite(number):
            return "—"
        return str(int(number)) if number.is_integer() else f"{number:.1f}"
    except (TypeError, ValueError):
        return str(value)


def call(ctx, name, *args, default=""):
    function = ctx.get(name)
    if not callable(function):
        return default
    try:
        return function(*args)
    except Exception:
        return default


def player_stats(ctx, name):
    board = ctx.get("p_stats")
    if board is None or getattr(board, "empty", True):
        return {}
    if "Player/Team" not in board.columns:
        return {}
    matches = board[board["Player/Team"].astype(str) == str(name)]
    return matches.iloc[0].to_dict() if not matches.empty else {}


def card_html(
    name,
    *,
    team="",
    tier="PLAYER",
    image="",
    color="#f4cf76",
    rank="",
    headline="",
    unit="",
    stats=None,
    note="",
    links=None,
    compact=False,
):
    image = safe_url(image, images=True)
    art = (
        f'<img class="qv-art" src="{esc(image)}" alt="{esc(name)}" loading="lazy">'
        if image else
        f'<span class="qv-placeholder" aria-hidden="true">{esc(str(name)[:2].upper())}</span>'
    )
    stat_html = "".join(
        '<span class="qv-stat">'
        f'<span class="qv-stat-label">{esc(label)}</span>'
        f'<span class="qv-stat-value">{esc(fmt(value))}</span>'
        '</span>'
        for label, value in (stats or [])
    )
    link_html = "".join(
        f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>'
        for label, raw_url in (links or [])
        if (url := safe_url(raw_url))
    )
    size_class = " qv-compact" if compact else ""
    rank_label = f"#{rank}" if rank else "QCL"
    head = (
        '<span class="qv-headline">'
        f'<span class="qv-value">{esc(headline)}</span>'
        f'<span class="qv-unit">{esc(unit)}</span></span>'
        if str(headline) else ""
    )

    # Both faces live inside the summary, which remains keyboard-activatable.
    # Native links retain their own activation behavior.
    return (
        f'<details class="qv-card{size_class}" style="--qv-accent:{accent(color)}">'
        f'<summary aria-label="{esc(name)} card — click to rotate">'
        '<span class="qv-inner">'
        '<span class="qv-face qv-front">'
        '<span class="qv-top">'
        f'<span class="qv-kicker">{esc(tier)}</span>'
        f'<span class="qv-rank">{esc(rank_label)}</span></span>'
        f'{"" if compact else art}'
        f'<span class="qv-name">{esc(name)}</span>'
        f'<span class="qv-meta">{esc(team)}</span>'
        f'{head}'
        '<span class="qv-hint">Click / tap to rotate ↗</span>'
        '</span>'
        '<span class="qv-face qv-back">'
        f'<span class="qv-kicker">{esc(tier)} / DETAILS</span>'
        f'<span class="qv-name">{esc(name)}</span>'
        f'<span class="qv-stats">{stat_html}</span>'
        f'<span class="qv-note">{esc(note)}</span>'
        f'<span class="qv-links">{link_html}</span>'
        '<span class="qv-hint">Click / tap to return ↶</span>'
        '</span></span></summary></details>'
    )


def player_card_html(ctx, player_name, stats=None, rank="", **extra):
    values = player_stats(ctx, player_name)
    if stats is not None:
        values.update(dict(stats))

    team = values.get("Team", values.get("Team Name", ""))
    rarity = call(
        ctx, "card_rarity", player_name,
        default=("Player", "#f4cf76"),
    )
    image = call(ctx, "player_card_uri", player_name)
    if not image:
        image = call(ctx, "find_player_headshot_uri", player_name)

    rows = [
        ("GP", values.get("GP")),
        ("PPG", values.get("PTS")),
        ("RPG", values.get("REB")),
        ("APG", values.get("AST")),
        ("SPG", values.get("STL")),
        ("BPG", values.get("BLK")),
        ("TS%", values.get("TS%")),
        ("PIE", values.get("PIE")),
        ("USG%", values.get("USG", values.get("USG%"))),
        ("Net rating", values.get("NetRtg")),
    ]
    note = extra.pop("note", "")
    accolades = call(ctx, "player_accolades", player_name, default=[])
    if accolades:
        note = " · ".join(filter(None, [note, *map(str, accolades)]))

    return card_html(
        player_name,
        team=team,
        tier=extra.pop("tier", rarity[0]),
        color=rarity[1],
        image=image,
        rank=rank,
        headline=extra.pop("headline", ""),
        unit=extra.pop("unit", ""),
        stats=extra.pop("rows", rows),
        note=note,
        **extra,
    )


def render_player(ctx, name, stats=None, rank="", **extra):
    st.markdown(
        player_card_html(ctx, name, stats, rank, **extra),
        unsafe_allow_html=True,
    )


def stat_row(
    ctx, rank, name, team, stat_val, percentile,
    color, stat_label, archetype="", secondary_stats=None,
):
    values = player_stats(ctx, name)
    rows = list(secondary_stats or [])
    existing = {label for label, _ in rows}
    for label in ["REB", "AST", "STL", "BLK", "NetRtg", "GP"]:
        if label in values and label not in existing:
            rows.append((label, values[label]))
        if len(rows) >= 6:
            break

    return card_html(
        name,
        team=f"{team} · {archetype}".strip(" ·"),
        rank=rank,
        tier=f"{max(0, min(100, round(float(percentile) * 100)))}th percentile",
        color=color,
        headline=stat_val,
        unit=stat_label,
        stats=rows,
        compact=True,
    )


def rotating_player(ctx, player, key="rc", team=None, height=440, speed_ms=4000):
    # Seasons are explicitly selected instead of automatically changing
    # while someone is reading the back of a card.
    seasons = call(ctx, "player_season_lines", player, default=[])
    if not seasons:
        render_player(ctx, player)
        return

    selected = st.selectbox(
        "Card stat scope",
        list(range(len(seasons))),
        format_func=lambda index: seasons[index]["label"],
        key=f"qv_scope_{key}_{player}",
    )
    line = seasons[selected]
    render_player(
        ctx,
        player,
        tier=line.get("label", "Player"),
        rows=[
            ("GP", line.get("gp")),
            ("PPG", line.get("pts")),
            ("RPG", line.get("reb")),
            ("APG", line.get("ast")),
            ("SPG", line.get("stl")),
            ("BPG", line.get("blk")),
            ("3PM", line.get("tpm")),
            ("PIE", line.get("pie")),
        ],
        note=f'{line.get("label", "")} · {line.get("team", team or "")}',
    )


def binder_html(card, api_base):
    image = urllib.parse.urljoin(
        str(api_base).rstrip("/") + "/",
        str(card.get("img") or ""),
    ) if card.get("img") else ""
    values = card.get("stats")
    values = values if isinstance(values, dict) else {}

    return card_html(
        card.get("name", "Unknown player"),
        tier=card.get("tier", "Common"),
        image=image,
        stats=[
            (label.upper(), values.get(label))
            for label in ["ppg", "rpg", "apg", "spg", "bpg", "fp", "gp"]
        ],
        note=f'{card.get("count", 1)} owned',
        color={
            "legendary": "#f4cf76",
            "epic": "#b7a1ff",
            "rare": "#64d8ff",
            "uncommon": "#63deb0",
        }.get(str(card.get("tier", "")).lower(), "#a5b8d4"),
    )


def collection(cards, api_base):
    st.markdown(
        '<div class="qv-grid">'
        + "".join(binder_html(card, api_base) for card in cards)
        + "</div>",
        unsafe_allow_html=True,
    )


def profiles(ctx, key="profiles"):
    st.subheader("Player Cards")
    records = call(ctx, "get_merged_players", default={})
    if not records:
        st.info("No player profiles are available yet.")
        return

    search = st.text_input("Search players", key=f"qv_search_{key}").casefold()
    rows = [
        row for row in records.values()
        if isinstance(row, dict)
        and (
            not search
            or search in " ".join(
                str(row.get(field, ""))
                for field in ["display_name", "gamertag", "team"]
            ).casefold()
        )
    ]
    cards = []
    for row in sorted(rows, key=lambda value: str(value.get("display_name", ""))):
        name = row.get("display_name") or row.get("gamertag") or "Player"
        links = []
        for field, base, label in [
            ("twitter", "https://x.com/", "X"),
            ("twitch", "https://twitch.tv/", "Twitch"),
            ("youtube", "https://youtube.com/@", "YouTube"),
        ]:
            handle = str(row.get(field) or "").strip().lstrip("@")
            if handle:
                links.append((
                    label,
                    base + urllib.parse.quote(handle, safe=""),
                ))

        cards.append(card_html(
            name,
            team=row.get("team", ""),
            tier="Player-set profile" if row.get("source") == "player" else "Coach-entered",
            headline=row.get("position", ""),
            unit="position",
            stats=[
                ("Gamertag", row.get("gamertag")),
                ("Discord", row.get("discord_tag")),
                ("PSN", row.get("psn")),
                ("Xbox", row.get("xbox")),
            ],
            links=links,
        ))

    st.caption(f"{len(cards)} players · click a card to rotate")
    st.markdown(
        '<div class="qv-grid">' + "".join(cards) + "</div>",
        unsafe_allow_html=True,
    )


def award(ctx, record):
    name = record.get("player", "Award winner")
    note_parts = [
        str(record.get("stats") or ""),
        str(record.get("blurb") or ""),
    ]
    note_parts += list(map(str, record.get("highlights") or []))

    st.markdown(
        card_html(
            name,
            team=record.get("team", ""),
            tier=record.get("award", "Award"),
            image=record.get("img", ""),
            stats=[
                (key, value)
                for key, value in player_stats(ctx, name).items()
                if key in {"GP", "PTS", "REB", "AST", "PIE", "TS%"}
            ],
            note=" · ".join(filter(None, note_parts)),
        ),
        unsafe_allow_html=True,
    )


def award_feature(ctx, records):
    selected = st.selectbox(
        "Featured award card",
        list(range(len(records))),
        format_func=lambda index: (
            f'{records[index].get("award", "Award")} · '
            f'{records[index].get("player", "Player")}'
        ),
        key="qv_featured_award",
    )
    award(ctx, records[selected])


def award_row(ctx, title, sorted_df, stat_col, label=None):
    st.markdown(f"#### {title}")
    if sorted_df.empty:
        st.info("Not enough qualifying players yet.")
        return

    columns = st.columns(3)
    for index, (_, row) in enumerate(sorted_df.head(3).iterrows()):
        with columns[index]:
            name = row["Player/Team"]
            render_player(
                ctx, name, row, rank=index + 1,
                tier=title,
                headline=fmt(row.get(stat_col)),
                unit=label or stat_col,
            )
            watching = name in st.session_state.get("watchlist", [])
            if st.button(
                "★ Watching" if watching else "☆ Watch",
                key=f"qv_watch_{title}_{index}",
                use_container_width=True,
            ):
                ctx["toggle_watch"](name)
                ctx["_rerun"]()


def pulled_cards(ctx, pulled):
    st.success("Pack saved to your shared collection.")
    cards = []
    for card in pulled:
        if not isinstance(card, dict):
            continue
        name = card.get("name") or "Unknown player"
        cards.append(player_card_html(
            ctx,
            name,
            tier=card.get("tier", "Common"),
            note="Pack result · saved to your collection",
        ))
    st.markdown(
        '<div class="qv-grid">' + "".join(cards) + "</div>",
        unsafe_allow_html=True,
    )


def uploaded_card(upload):
    mime = upload.type or "image/png"
    if mime not in {"image/png", "image/jpeg", "image/webp"}:
        mime = "image/png"
    image = (
        f"data:{mime};base64,"
        + base64.b64encode(upload.getvalue()).decode("ascii")
    )
    st.markdown(
        card_html(
            upload.name,
            tier="Session preview",
            image=image,
            note="Uploaded preview only. This does not mint or save a card.",
        ),
        unsafe_allow_html=True,
    )
