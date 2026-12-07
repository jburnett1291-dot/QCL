"""QCL Tournament Central + One-Click Game Classification Overrule Desk."""

import base64
import json
import logging
import os
from pathlib import Path

import pandas as pd
import requests
import streamlit as st


ROUND_NAMES = (
    ("opening", "Opening Round"),
    ("quarterfinal", "Quarterfinals"),
    ("semifinal", "Semifinals"),
    ("final", "Championship"),
)

BASE_DIR = Path(__file__).resolve().parent
TOURNAMENT_PATH = BASE_DIR / "qcl_tournament.json"
OVERRIDES_PATH = BASE_DIR / "game_overrides.json"


def _sync_file_to_github(rel_path: str, content_str: str, message: str):
    """Best-effort sync to GitHub so Streamlit Cloud persists one-click updates."""
    try:
        token = st.secrets.get("GITHUB_TOKEN", "") if hasattr(st, "secrets") else ""
        repo = st.secrets.get("GITHUB_REPO", "jburnett1291-dot/SPAM_HUB") if hasattr(st, "secrets") else "jburnett1291-dot/SPAM_HUB"
        branch = st.secrets.get("GITHUB_BRANCH", "main") if hasattr(st, "secrets") else "main"
        if not token:
            return
        url = f"https://api.github.com/repos/{repo}/contents/{rel_path}"
        headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
        get_r = requests.get(url, headers=headers, params={"ref": branch}, timeout=8)
        sha = get_r.json().get("sha") if get_r.status_code == 200 else None
        payload = {
            "message": message,
            "content": base64.b64encode(content_str.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        requests.put(url, headers=headers, json=payload, timeout=10)
    except Exception:
        pass


def _load_overrides() -> dict:
    if OVERRIDES_PATH.exists():
        try:
            data = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data.get("overrides", {})
        except Exception:
            pass
    return {}


def _save_overrides(overrides: dict):
    payload = json.dumps({"overrides": overrides}, indent=2)
    OVERRIDES_PATH.write_text(payload, encoding="utf-8")
    _sync_file_to_github("game_overrides.json", payload, "Update QCL game classification overrides")


def _save_tournament(data: dict):
    payload = json.dumps(data, indent=2)
    TOURNAMENT_PATH.write_text(payload, encoding="utf-8")
    _sync_file_to_github("qcl_tournament.json", payload, "Update QCL tournament bracket state")


def _load_tournament():
    data = json.loads(TOURNAMENT_PATH.read_text(encoding="utf-8"))

    if not isinstance(data, dict):
        raise ValueError("Tournament must be a JSON object.")

    teams = data.get("teams")
    series = data.get("series")

    if not isinstance(teams, list) or not isinstance(series, list):
        raise ValueError("Tournament teams and series must be lists.")

    teams_by_id = {team["id"]: team for team in teams}
    series_by_id = {item["id"]: item for item in series}

    def resolve(slot):
        if "team_id" in slot:
            team_id = slot["team_id"]
            if team_id not in teams_by_id:
                raise ValueError("Unknown team.")
            return team_id

        source = series_by_id[slot["winner_of"]]
        if source.get("status") == "completed":
            return source.get("winner_id")
        return None

    for item in series:
        slots = item["slots"]
        if len(slots) != 2:
            raise ValueError("Each series must have two slots.")

        participants = [resolve(slot) for slot in slots]
        winner_id = item.get("winner_id")
        completed = item.get("status") == "completed"

        if completed:
            if None in participants or participants[0] == participants[1]:
                raise ValueError("Completed series has invalid participants.")
            if winner_id not in participants:
                raise ValueError("Winner is not a series participant.")
        elif winner_id is not None:
            raise ValueError("Uncompleted series cannot have a winner.")

    return data, teams_by_id, series_by_id, resolve


def render():
    st.title("🏆 Tournament Central")
    st.caption("Series results, Championship bracket status, and one-click game classification overruling.")

    try:
        data, teams, series_by_id, resolve = _load_tournament()
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).exception("Tournament data unavailable")
        st.error("Tournament data is unavailable. Check the server logs.")
        return

    st.subheader(data.get("name", "QCL Tournament"))
    st.caption(
        f"{data.get('game_edition', 'QCL')} · "
        f"Season {data.get('season_number', '—')} · "
        f"Best-of-{data.get('best_of', 3)} series · All games count toward season player/team stats"
    )

    def team_label(team_id):
        if not team_id or team_id not in teams:
            return "TBD"
        team = teams[team_id]
        seed = team.get("seed")
        prefix = f"#{seed} " if seed is not None else ""
        return prefix + str(team["name"])

    # Highlight Championship Matchup Banner
    f1 = series_by_id.get("F1")
    if f1:
        f_p = [resolve(s) for s in f1["slots"]]
        t1_lbl = team_label(f_p[0])
        t2_lbl = team_label(f_p[1])
        if f1.get("status") == "completed" and f1.get("winner_id"):
            st.success(f"🏆 **QCL CHAMPION:** {team_label(f1['winner_id'])} ({t1_lbl} vs. {t2_lbl})")
        else:
            st.info(f"🔥 **CHAMPIONSHIP FINALS:** **{t1_lbl}** vs. **{t2_lbl}** — *Awaiting Finals Tip-Off (No Winner Yet)*")

    # Render Bracket Rounds in 4 Clean Columns
    cols = st.columns(len(ROUND_NAMES))
    for col, (round_key, round_title) in zip(cols, ROUND_NAMES):
        with col:
            st.markdown(f"#### {round_title}")
            r_series = [s for s in data.get("series", []) if s.get("round") == round_key]
            for s in r_series:
                p_ids = [resolve(sl) for sl in s["slots"]]
                t_a = team_label(p_ids[0])
                t_b = team_label(p_ids[1])
                wins = s.get("wins") or [0, 0]
                status = s.get("status", "pending")
                win_id = s.get("winner_id")
                badge = "✅ FINAL" if status == "completed" else "⏳ UPCOMING"
                st.markdown(
                    f"""
                    <div style="background:#0f172a;border:1px solid {'#facc15' if round_key == 'final' else '#1e293b'};
                                border-radius:10px;padding:10px 12px;margin-bottom:10px;">
                        <div style="font-size:11px;color:#94a3b8;display:flex;justify-content:space-between;">
                            <span><strong>{s['id']}</strong></span>
                            <span>{badge}</span>
                        </div>
                        <div style="margin-top:6px;font-size:14px;color:{'#facc15' if win_id and win_id == p_ids[0] else '#f8fafc'};">
                            <strong>{t_a}</strong> <span style="float:right;">{wins[0]}</span>
                        </div>
                        <div style="margin-top:4px;font-size:14px;color:{'#facc15' if win_id and win_id == p_ids[1] else '#f8fafc'};">
                            <strong>{t_b}</strong> <span style="float:right;">{wins[1]}</span>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    st.divider()

    # One-Click Game Classification Overrule & Series Control Desk
    with st.expander("⚡ One-Click Game Overrule & Bracket Control Desk (Commissioner)", expanded=True):
        st.caption(
            "All logged games count toward season player & team stats. Use the one-click toggles below to classify "
            "whether a game counts as **Tournament Advancement** or **Regular Season**, or advance a bracket series."
        )

        tab_games, tab_series = st.tabs(["🎯 One-Click Game Overrule (Reg Season vs. Tournament)", "🏆 One-Click Series Advancement"])

        with tab_games:
            overrides = _load_overrides()
            # Pull logged games from loaded app state if available
            import __main__
            src_df = None
            for attr in ("all_editions_df", "full_df", "df"):
                cand = getattr(__main__, attr, None)
                if isinstance(cand, pd.DataFrame) and not cand.empty:
                    src_df = cand
                    break

            if src_df is None or src_df.empty:
                st.info("No sheet games loaded yet. Refresh data or open Stats Overview first.")
            else:
                t_rows = src_df[src_df["Type"].astype(str).str.lower() == "team"].copy()
                if "Game Edition" in t_rows.columns and t_rows["Game Edition"].astype(str).str.upper().str.contains("2K27", na=False).any():
                    t_rows = t_rows[t_rows["Game Edition"].astype(str).str.upper().str.contains("2K27", na=False)]

                if t_rows.empty:
                    st.info("No 2K27 team game rows found.")
                else:
                    grouped = []
                    for (ed, sn, gid), grp in t_rows.groupby(["Game Edition", "Season", "Game_ID"], sort=False):
                        if len(grp) < 2:
                            continue
                        r1, r2 = grp.iloc[0], grp.iloc[1]
                        gid_int = int(gid)
                        ov_key = f"{ed}|{sn}|{gid_int}"
                        cur_type = overrides.get(ov_key) or str(r1.get("Game_Type", "Regular Season"))
                        grouped.append({
                            "ov_key": ov_key,
                            "gid": gid_int,
                            "ed": str(ed),
                            "sn": str(sn),
                            "matchup": f"{r1['Team Name']} ({int(r1.get('PTS', 0))}) vs. {r2['Team Name']} ({int(r2.get('PTS', 0))})",
                            "cur_type": cur_type,
                            "is_overridden": ov_key in overrides,
                        })

                    grouped.sort(key=lambda x: x["gid"], reverse=True)
                    for g in grouped:
                        c1, c2, c3, c4 = st.columns([3.2, 1.3, 1.3, 1.3])
                        tag_icon = "🏆" if g["cur_type"] in ("Tournament", "Playoffs") else "📅"
                        ov_badge = " *(Overruled)*" if g["is_overridden"] else ""
                        c1.markdown(f"**Game #{g['gid']}** · {g['matchup']}  \n{tag_icon} `{g['cur_type']}`{ov_badge}")
                        if c2.button("🏆 Tournament", key=f"ov_t_{g['ov_key']}", use_container_width=True):
                            overrides[g["ov_key"]] = "Tournament"
                            _save_overrides(overrides)
                            st.cache_data.clear()
                            st.rerun()
                        if c3.button("📅 Reg Season", key=f"ov_r_{g['ov_key']}", use_container_width=True):
                            overrides[g["ov_key"]] = "Regular Season"
                            _save_overrides(overrides)
                            st.cache_data.clear()
                            st.rerun()
                        if c4.button("↩️ Reset", key=f"ov_x_{g['ov_key']}", use_container_width=True, disabled=not g["is_overridden"]):
                            overrides.pop(g["ov_key"], None)
                            _save_overrides(overrides)
                            st.cache_data.clear()
                            st.rerun()

        with tab_series:
            for s in data.get("series", []):
                p_ids = [resolve(sl) for sl in s["slots"]]
                if None in p_ids:
                    continue
                t_a, t_b = team_label(p_ids[0]), team_label(p_ids[1])
                bo = int(s.get("best_of", data.get("best_of", 3)))
                target = bo // 2 + 1
                sc1, sc2, sc3, sc4 = st.columns([2.8, 1.4, 1.4, 1.2])
                sc1.markdown(f"**{s['id']} ({s['round'].title()})**: {t_a} vs. {t_b}")
                if sc2.button(f"✅ Advance {t_a}", key=f"adv_a_{s['id']}", use_container_width=True):
                    s["status"] = "completed"
                    s["winner_id"] = p_ids[0]
                    s["wins"] = [target, 0]
                    _save_tournament(data)
                    st.rerun()
                if sc3.button(f"✅ Advance {t_b}", key=f"adv_b_{s['id']}", use_container_width=True):
                    s["status"] = "completed"
                    s["winner_id"] = p_ids[1]
                    s["wins"] = [0, target]
                    _save_tournament(data)
                    st.rerun()
                if sc4.button("⏳ Pending", key=f"pend_{s['id']}", use_container_width=True):
                    s["status"] = "pending"
                    s["winner_id"] = None
                    s["wins"] = None
                    _save_tournament(data)
                    st.rerun()
