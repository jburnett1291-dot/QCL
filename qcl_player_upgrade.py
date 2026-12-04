"""
QCL player experience and stat-engine upgrade.

Uses the Hub's already-loaded game rows.
Does not change the spreadsheet, authentication, draft, or QTCG economy.
"""

import html
import math

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components


ACCENT = "#e6bf55"
CYAN = "#38bdf8"
GREEN = "#58d39a"
RED = "#ef7277"

BOX = [
    "PTS", "REB", "AST", "STL", "BLK", "TO", "FOULS",
    "FGM", "FGA", "3PM", "3PA", "FTM", "FTA",
    "OREB", "DREB",
]

HIGH_STATS = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]

MILESTONES = [
    ("20+ PTS", "PTS", 20),
    ("30+ PTS", "PTS", 30),
    ("40+ PTS", "PTS", 40),
    ("50+ PTS", "PTS", 50),
    ("10+ REB", "REB", 10),
    ("15+ REB", "REB", 15),
    ("20+ REB", "REB", 20),
    ("10+ AST", "AST", 10),
    ("15+ AST", "AST", 15),
    ("20+ AST", "AST", 20),
    ("5+ STL", "STL", 5),
    ("5+ BLK", "BLK", 5),
    ("5+ 3PM", "3PM", 5),
    ("10+ 3PM", "3PM", 10),
]

RANK_STATS = [
    "PTS", "REB", "AST", "STL", "BLK", "3PM",
    "PIE", "GmSc", "FG%", "3P%", "FT%", "TS%", "eFG%",
]

LABELS = {
    "PTS": "PPG",
    "REB": "RPG",
    "AST": "APG",
    "STL": "SPG",
    "BLK": "BPG",
    "3PM": "3PM/G",
    "PIE": "QCL Impact",
    "GmSc": "Game Score",
    "FG%": "FG%",
    "3P%": "3P%",
    "FT%": "FT%",
    "TS%": "TS%",
    "eFG%": "eFG%",
}

# Rank eligibility is separate from the displayed statistic.
# Values remain visible even when a player is unranked.
SHOT_MINIMUMS = {
    "FG%": ("Total_FGA", 20),
    "3P%": ("Total_3PA", 10),
    "FT%": ("Total_FTA", 10),
    "TS%": ("Total_FGA", 20),
    "eFG%": ("Total_FGA", 20),
}


def _ratio(numerator, denominator, scale=1.0):
    """Zero opportunities means unavailable, not zero-percent efficiency."""
    den = denominator.replace(0, np.nan)
    return numerator.div(den) * scale


def _players(frame):
    return frame[
        frame["Type"].astype(str).str.casefold().eq("player")
    ].copy()


def _number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _fmt(value, decimals=1, suffix=""):
    number = _number(value)
    if number is None:
        return "—"
    return f"{number:,.{decimals}f}{suffix}"


def _esc(value):
    return html.escape(str(value), quote=True)


def _prepare(frame):
    d = frame.copy()

    for column in BOX:
        if column not in d:
            d[column] = 0.0
        d[column] = pd.to_numeric(d[column], errors="coerce")

    for column in ("Win", "Position_Num"):
        if column not in d:
            d[column] = np.nan
        d[column] = pd.to_numeric(d[column], errors="coerce")

    # Individual scoring-load proxy, not team possessions.
    d["Load"] = d["FGA"] + 0.44 * d["FTA"] + d["TO"]

    # Preserve the existing QCL custom impact formula.
    d["PIE_Raw"] = (
        d["PTS"] + d["REB"] + d["AST"] + d["STL"] + d["BLK"]
        - 0.5 * d["FGA"] - d["TO"]
    )

    split_known = (
        d["OREB"].notna()
        & d["DREB"].notna()
        & (d["OREB"] + d["DREB"]).eq(d["REB"])
    )
    rebound_term = (
        0.7 * d["OREB"] + 0.3 * d["DREB"]
    ).where(split_known, 0.42 * d["REB"])

    d["Game_Score"] = (
        d["PTS"]
        + 0.4 * d["FGM"]
        - 0.7 * d["FGA"]
        - 0.4 * (d["FTA"] - d["FTM"])
        + rebound_term
        + d["STL"]
        + 0.7 * d["AST"]
        + 0.7 * d["BLK"]
        - 0.4 * d["FOULS"]
        - d["TO"]
    )
    d["Game_Score_Approx"] = ~split_known

    return d


def _clubs(career_players):
    """Keep existing club names; isolate edition/season qualification."""
    keys = ["Player/Team"]
    keys += [
        c for c in ("Game Edition", "Season")
        if c in career_players
    ]

    totals = career_players.groupby(keys)[BOX].sum(min_count=1)
    result = {}

    for index, row in totals.iterrows():
        name = index[0] if isinstance(index, tuple) else index
        earned = result.setdefault(name, set())

        if min(row["REB"], row["STL"], row["AST"]) >= 40:
            earned.add("40/40/40 Club")
        elif min(row["REB"], row["STL"], row["AST"]) >= 30:
            earned.add("30/30/30 Club")

        if row["PTS"] >= 300 and row["3PM"] >= 100:
            earned.add("300 Pts / 100 3s")
        if row["PTS"] >= 100 and row["REB"] >= 100:
            earned.add("100 Pts / 100 Reb")

    return {name: sorted(values) for name, values in result.items()}


def compute_stats(scope_df, full_df, min_gp_filter=0):
    """
    Compatible return shape for the existing Hub.

    Legacy ORtg/DRtg/NetRtg column names remain for downstream pages,
    but player values are explicitly proxies/context, not official
    individual possession-accounting ratings.
    """
    source = _prepare(scope_df)
    p = _players(source)
    t = source[
        source["Type"].astype(str).str.casefold().eq("team")
    ].copy()
    career = _players(_prepare(full_df))

    if p.empty or t.empty:
        return None

    # Do not silently count ambiguous duplicate appearances.
    if p.duplicated(["Player/Team", "GKey"]).any():
        raise ValueError(
            "Duplicate player-game appearances remain after loading. "
            "Resolve those rows before calculating averages or milestones."
        )

    if t.duplicated(["GKey", "Team Name"]).any():
        raise ValueError(
            "Multiple team summaries remain for the same team-game."
        )

    order = [
        c for c in ("Game Edition", "Season", "Game_ID")
        if c in p
    ]
    if order:
        p = p.sort_values(order, kind="stable")

    # Estimate team possessions. Deduct OREB only where the recorded
    # rebound split reconciles; all-zero split placeholders are not
    # treated as reliable when total rebounds are positive.
    split_known = (
        t["OREB"].notna()
        & t["DREB"].notna()
        & (t["OREB"] + t["DREB"]).eq(t["REB"])
    )

    t["Poss_Raw"] = (
        t["FGA"] + 0.44 * t["FTA"] + t["TO"]
        - t["OREB"].where(split_known, 0)
    ).clip(lower=0)

    t["Possession_Method"] = np.where(
        split_known,
        "FGA + 0.44 FTA - OREB + TO",
        "FGA + 0.44 FTA + TO; OREB unavailable",
    )

    # Build opponents inside the selected scope, not from career SOS.
    opponent_cols = ["GKey", "Team Name", "PTS", "Poss_Raw"]
    opponent = t[opponent_cols].rename(columns={
        "Team Name": "Opp_Name",
        "PTS": "Opp_PTS",
        "Poss_Raw": "Opp_Poss",
    })

    counts = t.groupby("GKey")["Team Name"].nunique()
    pairable = t["GKey"].map(counts).eq(2)

    pairs = t.loc[pairable, opponent_cols].merge(
        opponent, on="GKey", how="inner"
    )
    pairs = pairs[pairs["Team Name"] != pairs["Opp_Name"]]

    # Remove stale matchup columns supplied by the loader.
    stale = [
        "Opp_Name", "Opp_PTS", "Opp_Poss", "Point_Diff",
        "Opp_PPP", "SOS_Game", "Game_Poss",
    ]
    t = t.drop(columns=stale, errors="ignore").merge(
        pairs[[
            "GKey", "Team Name", "Opp_Name", "Opp_PTS", "Opp_Poss"
        ]],
        on=["GKey", "Team Name"],
        how="left",
        validate="one_to_one",
    )

    t["Game_Poss"] = (t["Poss_Raw"] + t["Opp_Poss"]) / 2
    t["Point_Diff"] = t["PTS"] - t["Opp_PTS"]
    t["Opp_PPP"] = _ratio(t["Opp_PTS"], t["Game_Poss"])

    win_rate = t.groupby("Team Name")["Win"].mean()
    t["SOS_Game"] = t["Opp_Name"].map(win_rate)

    matchup = t[[
        "GKey", "Team Name", "Opp_Name", "Opp_PTS",
        "Point_Diff", "Opp_PPP", "SOS_Game", "Game_Poss",
    ]]

    p = p.drop(columns=stale, errors="ignore").merge(
        matchup,
        on=["GKey", "Team Name"],
        how="left",
        validate="many_to_one",
    )

    # Usage is a scoring-load share among logged teammates.
    p["Team_Load"] = p.groupby(
        ["GKey", "Team Name"]
    )["Load"].transform("sum")
    p["Poss_Raw"] = p["Load"]
    p["USG_Game"] = _ratio(p["Load"], p["Team_Load"], 100)
    p["ORtg_Game"] = _ratio(p["PTS"], p["Load"], 100)

    group = p.groupby("Player/Team", sort=False)
    totals = group[BOX].sum(min_count=1)
    gp = group["GKey"].nunique()

    board = totals.div(gp, axis=0)
    board["GP"] = gp
    board["Team"] = group["Team Name"].last()
    board["Wins"] = group["Win"].sum(min_count=1)
    board["Known_Results"] = group["Win"].count()
    board["Win%"] = _ratio(
        board["Wins"], board["Known_Results"]
    )

    board["PIE"] = group["PIE_Raw"].mean()
    board["GmSc"] = group["Game_Score"].mean()
    board["Game_Score_Approx"] = group["Game_Score_Approx"].any()
    board["POS"] = group["Position_Num"].mean()

    # Ratio of aggregate counts, never average of percentages.
    board["FG%"] = _ratio(totals["FGM"], totals["FGA"], 100)
    board["3P%"] = _ratio(totals["3PM"], totals["3PA"], 100)
    board["FT%"] = _ratio(totals["FTM"], totals["FTA"], 100)
    board["eFG%"] = _ratio(
        totals["FGM"] + 0.5 * totals["3PM"],
        totals["FGA"], 100,
    )
    board["TS%"] = _ratio(
        totals["PTS"],
        2 * (totals["FGA"] + 0.44 * totals["FTA"]),
        100,
    )
    board["USG"] = _ratio(
        group["Load"].sum(min_count=1),
        group["Team_Load"].sum(min_count=1),
        100,
    )
    board["ORtg"] = _ratio(
        totals["PTS"], group["Load"].sum(min_count=1), 100
    )
    board["DEF"] = board["STL"] + board["BLK"]

    for stat in BOX:
        board[f"Total_{stat}"] = totals[stat]

    for stat in HIGH_STATS:
        board[f"High_{stat}"] = group[stat].max()
        board[f"AT_High_{stat}"] = (
            career.groupby("Player/Team")[stat].max()
        )

    for label, stat, threshold in MILESTONES:
        board[f"Milestone_{label}"] = (
            p[stat].ge(threshold).groupby(p["Player/Team"]).sum()
        )

    double_categories = p[["PTS", "REB", "AST", "STL", "BLK"]]
    tens = double_categories.ge(10).sum(axis=1)

    board["Milestone_Double-double"] = (
        tens.ge(2).groupby(p["Player/Team"]).sum()
    )
    board["Milestone_Triple-double"] = (
        tens.ge(3).groupby(p["Player/Team"]).sum()
    )
    board["Milestone_Five-by-five"] = (
        double_categories.ge(5).all(axis=1)
        .groupby(p["Player/Team"]).sum()
    )

    # Preserve existing downstream proxy columns without calling them
    # newly measured events.
    for stat in ("Tipped_Passes", "Shots_Affected", "FB_Points"):
        board[stat] = group[stat].mean() if stat in p else np.nan

    club_map = _clubs(career)
    board["Clubs"] = [
        club_map.get(name, []) for name in board.index
    ]

    # Team summaries.
    tg = t.groupby("Team Name", sort=False)
    team = pd.DataFrame(index=tg.size().index)
    team["GP"] = tg["GKey"].nunique()
    team["Wins"] = tg["Win"].sum(min_count=1)
    team["Known_Results"] = tg["Win"].count()
    team["Win%"] = _ratio(team["Wins"], team["Known_Results"])

    for output, stat in {
        "PPG": "PTS", "RPG": "REB", "APG": "AST",
        "SPG": "STL", "BPG": "BLK", "TOPG": "TO",
        "FGM": "FGM", "FGA": "FGA", "TPM": "3PM",
        "Poss": "Poss_Raw",
    }.items():
        team[output] = tg[stat].mean()

    team["OppPPG"] = tg["Opp_PTS"].mean()
    team["Diff"] = tg["Point_Diff"].mean()
    team["SOS"] = tg["SOS_Game"].mean()
    team["DEF"] = team["SPG"] + team["BPG"]

    team_totals = tg[["FGM", "FGA", "3PM"]].sum(min_count=1)
    team["eFG%"] = _ratio(
        team_totals["FGM"] + 0.5 * team_totals["3PM"],
        team_totals["FGA"],
        100,
    )

    # Offensive and defensive ratings use the same matched-game
    # possession denominator and the same set of games.
    matched = t[
        t["Opp_PTS"].notna() & t["Game_Poss"].gt(0)
    ]
    mg = matched.groupby("Team Name")
    poss_sum = mg["Game_Poss"].sum(min_count=1)

    team["ORtg"] = _ratio(
        mg["PTS"].sum(min_count=1), poss_sum, 100
    )
    team["DRtg"] = _ratio(
        mg["Opp_PTS"].sum(min_count=1), poss_sum, 100
    )
    team["NetRtg"] = team["ORtg"] - team["DRtg"]
    team["Opp_PPP"] = team["DRtg"] / 100
    team["Pace"] = tg["Game_Poss"].mean()

    # Preserve simulation compatibility; this is model stabilization,
    # not an additional measured statistic.
    team["PTS_SD"] = (
        tg["PTS"].std().fillna(7.0).clip(3.5, 14.0)
    )

    # Player DRtg is team context across games actually played.
    # No arbitrary individual stocks adjustment.
    p["_Defense_Context"] = p["Team Name"].map(team["DRtg"])
    board["DRtg"] = p.groupby(
        "Player/Team"
    )["_Defense_Context"].mean()
    board["Team_DRtg"] = board["DRtg"]
    board["NetRtg"] = board["ORtg"] - board["DRtg"]

    # Competition ranking: 1, 2, 2, 4. Never round before ranking.
    board["League_Rank"] = board["PIE"].rank(
        ascending=False, method="min"
    ).astype("Int64")

    for stat in RANK_STATS:
        eligible = board["GP"].ge(max(1, min_gp_filter))
        if stat in SHOT_MINIMUMS:
            attempts, minimum = SHOT_MINIMUMS[stat]
            eligible &= board[attempts].ge(minimum)

        values = board[stat].where(eligible)
        board[f"Rank_{stat}"] = values.rank(
            ascending=False, method="min"
        ).astype("Int64")
        board[f"RankN_{stat}"] = int(values.notna().sum())

    board = board.reset_index().sort_values(
        ["PIE", "PTS", "Player/Team"],
        ascending=[False, False, True],
        kind="stable",
    ).reset_index(drop=True)

    return {
        "p_df": p,
        "t_df": t,
        "p_stats": board,
        "t_stats": team.reset_index(),
        "p_view": board[board["GP"] >= min_gp_filter].copy(),
    }


def plotly_chart(figure, *args, **kwargs):
    """
    Shared presentation wrapper.

    Does not monkey-patch Streamlit.
    Does not overwrite semantic trace colors or specialized axis ranges.
    """
    fig = go.Figure(figure)

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(
            family="Inter, system-ui, sans-serif",
            color="#e7edf7",
            size=12,
        ),
        colorway=[
            ACCENT, CYAN, GREEN, "#a78bfa",
            "#fb7185", "#fb923c", "#2dd4bf",
        ],
        hoverlabel=dict(
            bgcolor="#172033",
            bordercolor="#34445e",
            font=dict(color="#f8fafc", size=13),
        ),
        legend=dict(
            bgcolor="rgba(0,0,0,0)",
            itemclick="toggle",
            itemdoubleclick="toggleothers",
        ),
        uirevision=str(kwargs.get("key", "qcl-chart")),
    )

    # Unified hover is useful for trends, not unrelated scatter points.
    types = {trace.type for trace in fig.data}
    if types and types.issubset({"bar", "scatter"}):
        has_lines = any(
            "lines" in (getattr(trace, "mode", "") or "")
            for trace in fig.data
        )
        fig.update_layout(
            hovermode="x unified" if has_lines else "closest"
        )

    fig.update_xaxes(
        gridcolor="rgba(148,163,184,.09)",
        zerolinecolor="rgba(148,163,184,.18)",
        linecolor="rgba(148,163,184,.16)",
        automargin=True,
    )
    fig.update_yaxes(
        gridcolor="rgba(148,163,184,.09)",
        zerolinecolor="rgba(148,163,184,.18)",
        linecolor="rgba(148,163,184,.16)",
        automargin=True,
    )

    config = {
        "displaylogo": False,
        "responsive": True,
        "scrollZoom": False,
        "displayModeBar": True,
        "toImageButtonOptions": {
            "format": "png",
            "filename": "qcl-chart",
            "scale": 2,
        },
    }
    config.update(kwargs.pop("config", {}) or {})
    kwargs.setdefault("use_container_width", True)
    kwargs.setdefault("theme", None)

    return st.plotly_chart(fig, *args, config=config, **kwargs)


def _rank_text(row, stat):
    rank = row.get(f"Rank_{stat}")
    if pd.isna(rank):
        return "Unranked · below eligibility"
    return f"#{int(rank)} of {int(row.get(f'RankN_{stat}', 0))}"


def _card_markup(row, photo=""):
    name = str(row["Player/Team"])
    initials = "".join(
        part[0] for part in name.split()[:2] if part
    ).upper() or "Q"

    avatar = (
        f"<img src='{_esc(photo)}' alt='{_esc(name)}' "
        "onerror=\"this.style.display='none'\">"
        if photo else ""
    )

    metrics = ""
    for stat in ["PTS", "REB", "AST", "STL", "BLK", "3PM"]:
        metrics += (
            "<div class='metric'>"
            f"<span>{LABELS[stat]}</span>"
            f"<strong>{_fmt(row.get(stat))}</strong>"
            f"<small>{_esc(_rank_text(row, stat))}</small>"
            "</div>"
        )

    shooting = ""
    for stat in ["FG%", "3P%", "FT%", "TS%", "eFG%"]:
        shooting += (
            "<div class='shoot'>"
            f"<span>{stat}</span>"
            f"<b>{_fmt(row.get(stat), suffix='%')}</b>"
            f"<small>{_esc(_rank_text(row, stat))}</small>"
            "</div>"
        )

    highs = ""
    for stat in HIGH_STATS:
        highs += (
            "<div class='high'>"
            f"<span>{stat}</span>"
            f"<b>{_fmt(row.get('High_' + stat), 0)}</b>"
            f"<small>Career {_fmt(row.get('AT_High_' + stat), 0)}</small>"
            "</div>"
        )

    badges = ""
    milestone_columns = [
        column for column in row.index
        if column.startswith("Milestone_")
    ]
    for column in milestone_columns:
        count = int(row[column]) if pd.notna(row[column]) else 0
        if count:
            badges += (
                "<div class='badge'>"
                f"<span>{_esc(column.removeprefix('Milestone_'))}</span>"
                f"<b>{count}×</b></div>"
            )

    if not badges:
        badges = "<p class='muted'>No listed milestones yet.</p>"

    return f"""
    <article class="card">
      <div class="inner">
        <section class="face front" aria-label="Player averages">
          <div class="topline">
            <span>QCL / PLAYER FILE</span>
            <span>{_fmt(row.get('GP'), 0)} GP</span>
          </div>
          <div class="identity">
            <div class="portrait">
              <span>{_esc(initials)}</span>{avatar}
            </div>
            <div>
              <h2>{_esc(name)}</h2>
              <p class="muted">{_esc(row.get('Team', '—'))}</p>
              <div class="impact">
                {_fmt(row.get('PIE'))}
                <span>QCL IMPACT</span>
              </div>
            </div>
          </div>
          <div class="metrics">{metrics}</div>
          <div class="shooting">{shooting}</div>
          <p class="footnote">
            Ranks use the selected scope and eligibility rules.
          </p>
          <button class="flip" aria-expanded="false">
            Flip · highs & milestones ↗
          </button>
        </section>
        <section class="face back" aria-label="Highs and milestones"
                 inert aria-hidden="true">
          <div class="topline">
            <span>PERSONAL RECORDS</span><span>SELECTED SCOPE</span>
          </div>
          <h2>{_esc(name)}</h2>
          <p class="muted">Scope highs · career reference underneath</p>
          <div class="highs">{highs}</div>
          <h3>Milestone tracker</h3>
          <div class="badges">{badges}</div>
          <p class="footnote">
            Counts are qualifying games, not season totals.
            Higher thresholds also count toward lower thresholds.
          </p>
          <button class="flip" aria-expanded="true">
            ↙ Back to averages
          </button>
        </section>
      </div>
    </article>
    """


def render_cards(rows, headshot=None, art=None):
    """Self-contained HTML/CSS/JS component; no CDN or React build needed."""
    markup = []
    for _, row in rows.iterrows():
        name = row["Player/Team"]
        photo = ""
        if headshot:
            photo = headshot(name) or ""
        if not photo and art:
            photo = art(name) or ""
        markup.append(_card_markup(row, photo))

    document = """
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}
body{margin:0;padding:8px;background:transparent;color:#edf2fb;
 font-family:Inter,system-ui,-apple-system,sans-serif}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));
 gap:20px;max-width:1400px;margin:auto}
.card{height:710px;perspective:1500px;min-width:0}
.inner{height:100%;position:relative;transform-style:preserve-3d;
 transition:transform .65s cubic-bezier(.2,.8,.2,1)}
.card.turned .inner{transform:rotateY(180deg)}
.face{position:absolute;inset:0;backface-visibility:hidden;
 border:1px solid #344158;border-radius:24px;padding:24px;
 display:flex;flex-direction:column;overflow:auto;
 background:radial-gradient(circle at 100% 0,rgba(56,189,248,.13),transparent 45%),
 linear-gradient(145deg,#172032,#0d1421);box-shadow:0 16px 35px #0004}
.back{transform:rotateY(180deg);
 background:radial-gradient(circle at 0 0,rgba(230,191,85,.13),transparent 45%),
 linear-gradient(145deg,#192031,#0d1421)}
.topline{display:flex;justify-content:space-between;gap:8px;
 color:#9aaac1;font-size:10px;font-weight:800;letter-spacing:.12em}
.identity{display:flex;align-items:center;gap:18px;margin:28px 0}
.portrait{position:relative;flex-shrink:0;width:100px;height:120px;
 overflow:hidden;border-radius:18px;background:linear-gradient(145deg,#344a6d,#1b263c);
 display:grid;place-items:center;border:1px solid #52617a}
.portrait>span{font-weight:900;font-size:32px;color:#b7c8e4}
.portrait img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
h2{margin:8px 0;font-size:clamp(19px,3vw,28px);line-height:1.1;
 letter-spacing:-.04em;overflow-wrap:anywhere}
h3{font-size:14px;margin-top:24px}
.muted{color:#9aaac1;font-size:12px}
.impact{font-size:25px;font-weight:900;color:#e6bf55}
.impact span{display:block;font-size:9px;letter-spacing:.12em}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.metric{padding:13px 9px;border-radius:14px;background:#ffffff07;border:1px solid #ffffff09}
.metric>span,.shoot>span{display:block;font-size:10px;color:#a9b5c8}
.metric strong{display:block;font-size:27px;margin:5px 0;letter-spacing:-.04em}
small{display:block;font-size:9px;color:#9aadc8;line-height:1.5}
.shooting{margin-top:22px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}
.shoot b{display:block;font-size:16px;margin:4px 0}
.footnote{font-size:10px;color:#8293ab;line-height:1.6;margin-top:22px}
.flip{margin-top:auto;width:100%;padding:13px;border:1px solid #e6bf5566;
 border-radius:12px;background:#e6bf5510;color:#f6d98c;cursor:pointer;font-weight:800}
.flip:hover{background:#e6bf5525}
.flip:focus-visible{outline:3px solid #38bdf8;outline-offset:3px}
.highs{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}
.high{background:#ffffff07;border-radius:12px;padding:12px}
.high>span{color:#a9b5c8;font-size:10px}
.high b{display:block;font-size:27px;margin:5px 0;color:#f6d98c}
.badges{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.badge{display:flex;justify-content:space-between;gap:8px;align-items:center;
 padding:10px;border:1px solid #ffffff12;border-radius:10px;
 font-size:11px;background:#ffffff05}
.badge b{color:#38bdf8}
@media(max-width:400px){
 .face{padding:18px}
 .identity{gap:12px}
 .portrait{width:78px;height:100px}
 .metric strong{font-size:24px}
}
@media(prefers-reduced-motion:reduce){.inner{transition:none}}
</style>
</head>
<body>
<main class="grid">__CARDS__</main>
<script>
document.querySelectorAll(".card").forEach(card => {
  card.querySelectorAll(".flip").forEach(button => {
    button.addEventListener("click", () => {
      const turned = card.classList.toggle("turned");
      const front = card.querySelector(".front");
      const back = card.querySelector(".back");
      front.inert = turned;
      back.inert = !turned;
      front.setAttribute("aria-hidden", String(turned));
      back.setAttribute("aria-hidden", String(!turned));
      const visible = turned ? back : front;
      visible.querySelector(".flip").focus({preventScroll:true});
    });
  });
});
</script>
</body>
</html>
""".replace("__CARDS__", "".join(markup))

    # Internal scrolling accommodates narrow-screen single-column layouts.
    components.html(document, height=750, scrolling=True)


def _definitions(min_gp):
    st.caption(
        f"Rank eligibility: at least {max(1, min_gp)} GP. "
        "FG%, TS%, eFG%: 20 FGA; 3P%: 10 3PA; FT%: 10 FTA. "
        "Ties share competition rank. Search and team filters do not "
        "recalculate league ranks."
    )
    with st.expander("Metric and milestone rules"):
        st.markdown(
            "- **QCL Impact / legacy PIE:** your existing custom impact "
            "score, not official NBA PIE.\n"
            "- **Player ORtg:** points per 100 estimated scoring-load "
            "opportunities; not official individual offensive rating.\n"
            "- **Player DRtg:** team defensive context across appearances, "
            "not measured individual defense.\n"
            "- **Game Score:** approximate when rebound splits are unavailable.\n"
            "- **Team ratings:** aggregate matched-game points divided by "
            "a shared estimate of possessions.\n"
            "- **Usage:** share of logged teammates’ scoring load, "
            "not minutes-adjusted official USG%.\n"
            "- **Milestones:** inclusive thresholds. A triple-double also "
            "counts as a double-double. Standard categories are points, "
            "rebounds, assists, steals, and blocks.\n"
            "- **Career highs:** use the career frame supplied by the Hub, "
            "which follows its edition selection.\n"
            "- **Missing opportunities:** efficiency displays as unavailable "
            "when its denominator is zero."
        )


def render_player_section(
    p_stats, p_df, scope_label, min_gp=0,
    headshot=None, art=None,
):
    st.subheader("Player Spotlight")
    st.caption(scope_label)

    names = sorted(p_stats["Player/Team"].dropna().tolist())
    if not names:
        st.info("No players in this scope.")
        return

    player = st.selectbox("Player", names, key="upgrade_player")
    row = p_stats[p_stats["Player/Team"] == player].iloc[0]
    logs = p_df[p_df["Player/Team"] == player].copy()

    order = [
        c for c in ("Game Edition", "Season", "Game_ID")
        if c in logs
    ]
    logs = logs.sort_values(order, kind="stable").reset_index(drop=True)
    logs["Appearance"] = np.arange(1, len(logs) + 1)

    render_cards(pd.DataFrame([row]), headshot, art)
    _definitions(min_gp)

    trend_tab, highs_tab, milestones_tab, log_tab = st.tabs([
        "Form & trends", "Highs & games", "Milestones", "Game log"
    ])

    with trend_tab:
        a, b = st.columns(2)
        metric = a.selectbox(
            "Trend statistic",
            ["PTS", "REB", "AST", "STL", "BLK", "3PM",
             "PIE_Raw", "Game_Score", "USG_Game"],
            key="upgrade_trend_metric",
        )
        window = b.selectbox(
            "Rolling window", [3, 5, 10], key="upgrade_window"
        )

        logs["Rolling"] = logs[metric].rolling(
            window, min_periods=1
        ).mean()
        logs["Result"] = logs["Win"].map({1: "W", 0: "L"}).fillna("?")
        logs["Opponent"] = logs["Opp_Name"].fillna("Unknown")
        logs["Game label"] = (
            logs.get(
                "Game Edition", pd.Series("", index=logs.index)
            ).astype(str)
            + " · S" + logs["Season"].astype(int).astype(str)
            + " · G" + logs["Game_ID"].astype(int).astype(str)
        )

        custom = logs[["Game label", "Opponent", "Result"]].to_numpy()

        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=logs["Appearance"],
            y=logs[metric],
            name=metric.replace("_", " "),
            customdata=custom,
            marker_color=[
                GREEN if result == "W" else RED if result == "L"
                else "#64748b"
                for result in logs["Result"]
            ],
            opacity=0.8,
            hovertemplate=(
                "%{customdata[0]}<br>vs %{customdata[1]}"
                " · %{customdata[2]}<br>Value %{y:.1f}<extra></extra>"
            ),
        ))
        fig.add_trace(go.Scatter(
            x=logs["Appearance"],
            y=logs["Rolling"],
            mode="lines+markers",
            name=f"{window}-game rolling average",
            line=dict(color=ACCENT, width=3),
            marker=dict(size=6),
            hovertemplate="Rolling average %{y:.2f}<extra></extra>",
        ))
        fig.add_hline(
            y=float(logs[metric].mean()),
            line_dash="dot",
            line_color="#94a3b8",
        )
        fig.update_layout(
            height=430,
            margin=dict(l=15, r=15, t=25, b=15),
            xaxis_title="Appearance order",
            yaxis_title=metric.replace("_", " "),
            legend=dict(orientation="h", y=1.12),
        )
        plotly_chart(fig, key=f"player-trend-{player}-{metric}")
        st.caption(
            "Hover for matchup details. Drag to zoom; double-click to reset. "
            "Appearance order is based on edition, season, and Game_ID, "
            "not a recorded date."
        )

    with highs_tab:
        stat = st.selectbox(
            "High category", HIGH_STATS, key="upgrade_high_stat"
        )
        best = logs[stat].max()
        events = logs[logs[stat] == best].copy()
        st.metric(f"Scope high · {stat}", _fmt(best, 0))
        st.caption(f"{len(events)} tied-high game(s).")
        columns = [
            c for c in (
                "Game Edition", "Season", "Game_ID",
                "Team Name", "Opp_Name", stat, "Win"
            ) if c in events
        ]
        st.dataframe(
            events[columns], hide_index=True, use_container_width=True
        )

    with milestones_tab:
        rows = []
        for column in row.index:
            if column.startswith("Milestone_"):
                rows.append({
                    "Milestone": column.removeprefix("Milestone_"),
                    "Games": int(row[column]),
                })
        milestones = pd.DataFrame(rows)
        fig = px.bar(
            milestones,
            x="Games",
            y="Milestone",
            orientation="h",
            color="Games",
            color_continuous_scale=["#23415f", CYAN],
        )
        fig.update_layout(
            height=600,
            coloraxis_showscale=False,
            yaxis=dict(autorange="reversed"),
            margin=dict(l=10, r=15, t=15, b=15),
        )
        plotly_chart(fig, key=f"milestones-{player}")

    with log_tab:
        columns = [
            c for c in [
                "Game Edition", "Season", "Game_ID", "Team Name",
                "Opp_Name", "Win", "PTS", "REB", "AST", "STL", "BLK",
                "TO", "FGM", "FGA", "3PM", "3PA", "FTM", "FTA",
                "PIE_Raw", "Game_Score",
            ] if c in logs
        ]
        view = logs[columns].copy()
        view["Win"] = view["Win"].map({1: "W", 0: "L"}).fillna("?")
        st.dataframe(
            view.round(2), hide_index=True, use_container_width=True
        )
        st.download_button(
            "Download player game log",
            view.to_csv(index=False).encode("utf-8"),
            file_name="qcl_player_game_log.csv",
            mime="text/csv",
            key="upgrade_log_download",
        )


def render_player_database(
    p_view, scope_label, min_gp=0, headshot=None, art=None,
):
    st.subheader("Player Universe")
    st.caption(scope_label)
    _definitions(min_gp)

    a, b, c = st.columns([2, 2, 1])
    search = a.text_input("Search player", key="upgrade_db_search")
    teams = b.multiselect(
        "Teams", sorted(p_view["Team"].dropna().unique()),
        key="upgrade_db_teams",
    )
    metric = c.selectbox(
        "Sort", ["PTS", "REB", "AST", "PIE", "GmSc", "TS%", "GP"],
        key="upgrade_db_sort",
    )

    view = p_view.copy()
    if search:
        view = view[
            view["Player/Team"].str.contains(
                search, case=False, regex=False, na=False
            )
        ]
    if teams:
        view = view[view["Team"].isin(teams)]

    view = view.sort_values(
        [metric, "Player/Team"], ascending=[False, True],
        kind="stable", na_position="last",
    ).reset_index(drop=True)

    if view.empty:
        st.info("No players match these filters.")
        return

    x = st.selectbox(
        "Landscape X-axis", ["TS%", "USG", "FG%", "GP"],
        key="upgrade_landscape_x",
    )
    scatter = view.copy()
    scatter["_Bubble"] = scatter["PTS"].clip(lower=0).fillna(0) + 1
    fig = px.scatter(
        scatter,
        x=x,
        y="PIE",
        size="_Bubble",
        color="Team",
        hover_name="Player/Team",
        hover_data={
            "_Bubble": False,
            "GP": True,
            "PTS": ":.2f",
            "REB": ":.2f",
            "AST": ":.2f",
            "PIE": ":.2f",
        },
        size_max=32,
        labels={"PIE": "QCL Impact"},
    )
    fig.update_layout(
        height=470,
        margin=dict(l=15, r=15, t=25, b=15),
        legend=dict(orientation="h", y=-0.2),
    )
    plotly_chart(fig, key="upgrade-player-landscape")

    pages = max(1, math.ceil(len(view) / 6))
    page = st.selectbox(
        "Card page", list(range(1, pages + 1)), key="upgrade_card_page"
    )
    start = (page - 1) * 6
    st.caption(
        f"{len(view)} players · page {page} of {pages}. "
        "Scroll inside the card gallery on smaller screens."
    )
    render_cards(view.iloc[start:start + 6], headshot, art)

    columns = [
        "Player/Team", "Team", "GP", "PTS", "REB", "AST",
        "STL", "BLK", "TO", "FG%", "3P%", "FT%", "TS%",
        "eFG%", "USG", "GmSc", "PIE",
    ]
    with st.expander("Sortable statistics table"):
        st.dataframe(
            view[columns].round(2),
            hide_index=True,
            use_container_width=True,
        )

    st.download_button(
        "Download filtered player statistics",
        view.drop(columns=["Clubs"], errors="ignore")
        .to_csv(index=False).encode("utf-8"),
        file_name="qcl_player_statistics.csv",
        mime="text/csv",
        key="upgrade_database_download",
    )
