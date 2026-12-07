"""Simple 5-action QCL Admin Center for the QCL Streamlit Hub.

Preserves all security guarantees from qcl_admin_console.py:
- Discord owner allowlist and PIN gate
- Secret-file and path validation
- Single atomic, non-force GitHub commit per save
- Stale-branch detection with proper snapshot cache invalidation
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import re
import warnings
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

import pandas as pd

import qcl_admin_console as engine
import qcl_image_providers as img_providers
import qcl_visuals as visuals

DEFAULT_REPO = "jburnett1291-dot/QCL"
IMAGE_EXTENSIONS = engine.IMAGE_EXTENSIONS
EST_TZ = ZoneInfo("America/New_York")
MAX_IMAGE_PIXELS = 25_000_000

AWARDS = [
    "Player Card",
    "Performer of the Night",
    "Player of the Game",
    "Player of the Week",
    "MVP",
    "Finals MVP",
    "OPOY",
    "DPOY",
    "BPOY",
    "BMOTY",
    "Sixth Man",
    "Most Improved Player",
    "All-League",
    "Top 10",
]

FIVE_ACTIONS = [
    ("bracket", "🏆 Bracket & Finals", "1-click advance teams or crown Champion"),
    ("tag_games", "🎯 Tag Games", "Toggle games between Tournament & Reg Season"),
    ("schedule", "📅 Schedule", "Add, edit, or match games"),
    ("cards", "🎨 Player Pictures", "Generate or attach card art"),
    ("news", "📰 News", "Post or pin league updates"),
    ("seasons", "🏆 Seasons", "Archive or start a season"),
    ("backups", "↩️ Backups & Restore", "Undo or restore snapshots"),
]


def _rerun(st):
    engine._rerun(st)


def _now_est() -> dt.datetime:
    return dt.datetime.now(EST_TZ)


def _slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")


def _compact_slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _short_key(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:14]


def _json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _select(st, label: str, options: list[str], key: str, preferred: str | None = None, **kwargs):
    if not options:
        return st.selectbox(label, options=[], key=key, **kwargs)
    default_val = preferred if (preferred in options) else options[0]
    _ss = getattr(st, "session_state", None)
    if _ss is not None and not callable(_ss):
        try:
            if key in _ss and _ss[key] in options:
                default_val = _ss[key]
        except Exception:
            pass
    idx = options.index(default_val)
    return st.selectbox(label, options=options, index=idx, key=key, **kwargs)

def _gate(st, user, config) -> bool:
    uid = str((user or {}).get("id") or "")
    if not engine.is_owner_id(uid, config("QCL_ADMIN_OWNER_DISCORD_IDS")):
        st.error("Access denied. Only approved league owners can open the Admin Center.")
        return False

    expected = str(config("QCL_ADMIN_PIN") or "")
    if not re.fullmatch(r"\d{6,12}", expected):
        st.error("Configure a 6–12 digit QCL_ADMIN_PIN in Streamlit secrets.")
        return False

    state = st.session_state
    unlocked = (
        state.get("qcl_admin_user_id") == uid
        and float(state.get("qcl_admin_expires_at", 0) or 0) > engine.time_now()
    )
    if not unlocked:
        engine._clear_admin_work(state)
        st.caption("Owner Discord login verified. Enter your PIN to unlock for 30 minutes.")
        if float(state.get("qcl_admin_locked_until", 0) or 0) > engine.time_now():
            st.error("Too many incorrect PIN attempts. Please wait and try again.")
            return False

        with st.form("qcl_easy_admin_unlock", clear_on_submit=True):
            provided = st.text_input("Admin PIN", type="password", max_chars=12)
            submitted = st.form_submit_button("Unlock Admin Center", type="primary")
        if submitted:
            ok, msg = engine.record_pin_attempt(state, uid, provided, expected)
            if ok:
                _rerun(st)
            state["qcl_admin_pin_message"] = msg
        if state.get("qcl_admin_pin_message"):
            st.error(state["qcl_admin_pin_message"])
        return False

    try:
        user_dict = user if isinstance(user, dict) else {"id": str(user or "")}
        engine._assert_authorized(st, user_dict, config)
    except engine.AdminConsoleError as exc:
        st.error(str(exc))
        return False
    return True


def _read_json_file(http, token, repo, snapshot, path, default):
    if path not in snapshot["files"]:
        return json.loads(json.dumps(default))
    raw = engine._read_file(http, token, repo, snapshot, path)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise engine.AdminConsoleError(f"{path} is not valid UTF-8 JSON.") from None
    return parsed


def _load_feed(stats_loader) -> pd.DataFrame:
    if not callable(stats_loader):
        return pd.DataFrame()
    result = stats_loader()
    if not isinstance(result, dict):
        return pd.DataFrame()
    frame = result.get("df")
    return frame.copy() if isinstance(frame, pd.DataFrame) else pd.DataFrame()


def _players_df(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or not {"Type", "Player/Team", "Team Name"}.issubset(frame.columns):
        return pd.DataFrame(columns=["Player/Team", "Team Name"])
    players = frame[
        frame["Type"].astype(str).str.strip().str.casefold().eq("player")
    ].copy()
    players = players.dropna(subset=["Player/Team", "Team Name"])
    players["Player/Team"] = players["Player/Team"].astype(str).str.strip()
    players["Team Name"] = players["Team Name"].astype(str).str.strip()
    return players[
        players["Player/Team"].ne("")
        & players["Team Name"].ne("")
        & players["Team Name"].ne("0")
    ]


def _known_teams(frame: pd.DataFrame, schedule: dict) -> list[str]:
    teams = set()
    if not frame.empty and "Team Name" in frame.columns:
        for val in frame["Team Name"].dropna():
            name = str(val).strip()
            if name and name != "0":
                teams.add(name)
    for game in schedule.get("games") or []:
        if isinstance(game, dict):
            for field in ("team_a", "team_b"):
                name = str(game.get(field) or "").strip()
                if name:
                    teams.add(name)
    return sorted(teams, key=str.casefold)


def _publish(
    st,
    user,
    config,
    http,
    token,
    repo,
    branch,
    snapshot,
    changes,
    message,
    root_key,
    success_message,
):
    """Publish one atomic commit and invalidate the parent snapshot cache."""
    if hasattr(engine, "_assert_authorized"):
        try:
            user_dict = user if isinstance(user, dict) else {"id": str(user or "")}
            engine._assert_authorized(st, user_dict, config)
        except AttributeError:
            if not getattr(user, "get", None) and isinstance(user, str):
                engine._assert_authorized(st, {"id": user, "username": user}, config or {})
            else:
                raise
    if not isinstance(snapshot, dict) or not snapshot.get("head"):
        raise engine.AdminConsoleError("Branch snapshot not loaded. Click Reload branch snapshot and try again.")
    with st.spinner("Saving to QCL…"):
        result = engine.publish_files(
            http=http,
            token=token,
            repo=repo,
            branch=branch,
            manifest=changes,
            message=message[:100],
            require_private=False,
            expected_head=snapshot["head"],
            use_pr=False,
        )
    st.session_state[f"{root_key}_notice"] = {
        "message": success_message,
        "url": result["url"],
    }
    # Always invalidate root_key_snapshot so subsequent saves never read stale HEAD.
    st.session_state.pop(f"{root_key}_snapshot", None)
    st.cache_data.clear()
    _rerun(st)


# ---------------------------------------------------------------------------
# 1. SCHEDULE: Add, edit, and match games (EST)
# ---------------------------------------------------------------------------


def _next_qcl_game_id(games: list[dict], edition: str, season: int) -> str:
    prefix = f"QCL-{edition.upper()}-S{season}-"
    highest = 0
    for game in games:
        gid = str(game.get("qcl_game_id") or "")
        if gid.startswith(prefix):
            tail = gid[len(prefix) :]
            if tail.isdigit():
                highest = max(highest, int(tail))
    return f"{prefix}{highest + 1:04d}"


def _extract_sheet_games(frame: pd.DataFrame) -> list[dict]:
    """Summarize unique Sheet games from load_data() rows."""
    if frame.empty or "Game_ID" not in frame.columns:
        return []
    work = frame.copy()
    work["Game_ID"] = work["Game_ID"].astype(str).str.strip()
    work = work[work["Game_ID"].ne("") & work["Game_ID"].ne("nan")]
    if work.empty:
        return []

    games = []
    for gid, grp in work.groupby("Game_ID", sort=False):
        teams = [
            str(t).strip()
            for t in grp["Team Name"].dropna().unique()
            if str(t).strip() and str(t).strip() != "0"
        ]
        edition = (
            str(grp["Game Edition"].dropna().iloc[0]).strip()
            if "Game Edition" in grp.columns and not grp["Game Edition"].dropna().empty
            else ""
        )
        season_val = None
        if "Season" in grp.columns:
            nums = pd.to_numeric(grp["Season"], errors="coerce").dropna()
            if not nums.empty:
                season_val = int(nums.iloc[0])

        scores: dict[str, int] = {}
        if {"Type", "Team Name", "PTS"}.issubset(grp.columns):
            team_rows = grp[
                grp["Type"].astype(str).str.strip().str.casefold().eq("team")
            ]
            for _, row in team_rows.iterrows():
                tname = str(row["Team Name"]).strip()
                pts = pd.to_numeric(row["PTS"], errors="coerce")
                if tname and pd.notna(pts):
                    scores[tname] = int(pts)

        date_str = ""
        for col in ("Date", "Game Date", "Timestamp"):
            if col in grp.columns and not grp[col].dropna().empty:
                date_str = str(grp[col].dropna().iloc[0]).strip()
                break

        games.append(
            {
                "sheet_game_id": gid,
                "teams": teams[:2],
                "edition": edition,
                "season": season_val,
                "date": date_str,
                "scores": scores,
            }
        )
    return games


def _suggest_sheet_match(sched_game: dict, sheet_games: list[dict], used_ids: set[str]):
    """Suggest a match only when teams + season + edition (and date if present) align."""
    sa = str(sched_game.get("team_a") or "").casefold()
    sb = str(sched_game.get("team_b") or "").casefold()
    if not sa or not sb:
        return None
    want_teams = {sa, sb}
    want_season = sched_game.get("season")
    want_edition = str(sched_game.get("edition") or "").casefold()
    sched_date = str(sched_game.get("scheduled_at_et") or "")[:10]

    candidates = []
    for sg in sheet_games:
        sid = sg["sheet_game_id"]
        if sid in used_ids:
            continue
        sg_teams = {t.casefold() for t in sg.get("teams") or []}
        if sg_teams != want_teams:
            continue
        if want_season is not None and sg.get("season") not in (None, want_season):
            continue
        if want_edition and sg.get("edition") and sg["edition"].casefold() != want_edition:
            continue
        # Require date alignment when Sheet has a parseable date.
        sg_date = str(sg.get("date") or "")[:10]
        if sched_date and sg_date and len(sg_date) == 10 and sg_date != sched_date:
            continue
        candidates.append(sg)

    return candidates[0] if len(candidates) == 1 else None


def _render_schedule_section(
    st, user, config, http, token, repo, branch, snapshot, frame, season_cfg, root_key
):
    st.subheader("📅 Schedule")
    st.caption("Pick season → Add, edit, or match games → Preview → Save (all times EST).")

    schedule = _read_json_file(
        http,
        token,
        repo,
        snapshot,
        "qcl_schedule.json",
        {
            "schema_version": 1,
            "timezone": "America/New_York",
            "discord_channel_id": str(config("QCL_DISCORD_SCHEDULE_CHANNEL_ID") or ""),
            "games": [],
        },
    )
    games: list[dict] = list(schedule.get("games") or [])
    active = season_cfg.get("active") or {}
    default_edition = str(active.get("game_edition") or "2K27")
    default_season = int(active.get("season_number") or 1)
    teams = _known_teams(frame, schedule)

    mode = st.radio(
        "Schedule action",
        ["📄 Import .txt Slate + Auto-Match", "📸 Upload Game Screenshots", "➕ Add game", "✏️ Edit / Postpone / Cancel", "🏳️ Forced Forfeit (Any Game ID)", "🔗 Match Sheet results"],
        horizontal=True,
        key=f"{root_key}_sched_mode",
    )

    if mode == "📸 Upload Game Screenshots":
        import os as _os
        import pandas as _pd
        from qcl_boxscore_parser import build_game_dataframe, extract_boxscore_from_image, STAT_KEYS

        existing_ids = (
            _pd.to_numeric(frame["Game_ID"], errors="coerce").dropna()
            if (frame is not None and not frame.empty and "Game_ID" in frame.columns)
            else _pd.Series([114])
        )
        next_start_id = int(existing_ids.max()) + 1 if not existing_ids.empty else 115

        st.markdown("#### 📸 Multi-Screenshot Game Importer (Supports Multi-Game Series)")
        st.caption("Attach 1, 2, or more GAME STATS screenshots even if the schedule only lists 1 matchup.")
        c1, c2, c3, c4 = st.columns(4)
        bs_gid = int(c1.number_input("Starting Game_ID", min_value=1, value=next_start_id, step=1, key=f"{root_key}_bs_gid"))
        bs_sn = int(c2.number_input("Season", min_value=1, value=default_season, step=1, key=f"{root_key}_bs_sn"))
        bs_era = c3.text_input("Era", value=str(active.get("era") or "Qwiks Christmas Classic"), key=f"{root_key}_bs_era").strip()
        bs_ed = c4.text_input("Game Edition", value=default_edition, key=f"{root_key}_bs_ed").strip()

        shots = st.file_uploader(
            "Attach 1 or more NBA 2K GAME STATS screenshots",
            type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True,
            key=f"{root_key}_bs_multi_shots",
        )
        groq_key = str(config("GROQ_API_KEY") or _os.environ.get("GROQ_API_KEY") or "").strip()
        gem_key = str(config("GEMINI_API_KEY") or _os.environ.get("GEMINI_API_KEY") or "").strip()
        if shots:
            st.info(f"{len(shots)} screenshot(s) attached → Game_IDs {bs_gid} to {bs_gid + len(shots) - 1}.")
            if not groq_key and not gem_key:
                st.warning("Add `GROQ_API_KEY` to Streamlit Secrets to auto-extract screenshots.")
            elif st.button(f"Extract & Verify All {len(shots)} Game(s)", type="primary", use_container_width=True, key=f"{root_key}_bs_ocr_run"):
                from qcl_boxscore_parser import extract_boxscore_from_groq
                batch_dfs, batch_errs = [], []
                for offset, shot in enumerate(shots):
                    gid_now = bs_gid + offset
                    if groq_key:
                        parsed = extract_boxscore_from_groq(shot.getvalue(), shot.type or "image/jpeg", groq_key)
                    else:
                        parsed = extract_boxscore_from_image(shot.getvalue(), shot.type or "image/jpeg", gem_key)
                    gdf, gerrs = build_game_dataframe(
                        gid_now, parsed["team_a"], parsed["team_b"],
                        season=bs_sn, era=bs_era, game_edition=bs_ed,
                    )
                    batch_dfs.append(gdf)
                    batch_errs.extend([f"Game {gid_now} ({shot.name}): {e}" for e in gerrs])
                st.session_state[f"{root_key}_bs_batch_df"] = _pd.concat(batch_dfs, ignore_index=True)
                st.session_state[f"{root_key}_bs_batch_errs"] = batch_errs

        if f"{root_key}_bs_batch_df" in st.session_state:
            bdf = st.session_state[f"{root_key}_bs_batch_df"]
            berrs = st.session_state.get(f"{root_key}_bs_batch_errs", [])
            if berrs:
                for e in berrs:
                    st.error(e)
            else:
                st.success(f"100% Math Verified across {bdf['Game_ID'].nunique()} game(s) ({len(bdf)} rows)!")
            st.dataframe(bdf, use_container_width=True, hide_index=True)
            st.download_button(
                f"⬇️ Download All {bdf['Game_ID'].nunique()} Game(s) (29-Col CSV)",
                data=bdf.to_csv(index=False).encode("utf-8"),
                file_name=f"qcl_games_{bdf['Game_ID'].min()}_to_{bdf['Game_ID'].max()}.csv",
                mime="text/csv",
                use_container_width=True,
                key=f"{root_key}_bs_batch_dl",
            )
        return

    if mode == "📄 Import .txt Slate + Auto-Match":
        from qcl_txt_parser import parse_schedule_txt, canon_key
        st.markdown("#### ① Drop your `.txt` schedule or bracket & auto-sync Google Sheet scores")
        c1, c2, c3 = st.columns(3)
        txt_ed = c1.text_input("Game Edition", value=default_edition, key=f"{root_key}_txt_ed").strip()
        txt_sn = int(c2.number_input("Season #", min_value=1, value=default_season, step=1, key=f"{root_key}_txt_sn"))
        txt_wk = c3.text_input("Stage / Round Label", value="Group Slate", key=f"{root_key}_txt_wk").strip()

        up_txt = st.file_uploader("Upload schedule/bracket .txt", type=["txt"], key=f"{root_key}_txt_file")
        raw_txt = up_txt.getvalue().decode("utf-8", errors="replace") if up_txt else ""
        pasted_txt = st.text_area("Or paste .txt matchups directly", height=180, key=f"{root_key}_txt_area")
        txt_body = raw_txt.strip() or pasted_txt.strip()

        if txt_body:
            pairs = parse_schedule_txt(txt_body)
            sheet_games = _extract_sheet_games(frame)
            used_sheet_ids = {str(g.get("sheet_game_id")) for g in games if g.get("sheet_game_id")}
            now_iso = _now_est().isoformat()
            built = []
            for idx, (ta, tb) in enumerate(pairs, start=1):
                ka, kb = canon_key(ta), canon_key(tb)
                hits = [
                    sg for sg in sheet_games
                    if str(sg.get("sheet_game_id") or sg.get("game_id") or "") not in used_sheet_ids
                    and {canon_key(sg.get("team_a", "")), canon_key(sg.get("team_b", ""))} == {ka, kb}
                ]
                if hits:
                    series_list = []
                    for h in hits:
                        sid = str(h.get("sheet_game_id") or h.get("game_id") or "")
                        used_sheet_ids.add(sid)
                        flip = canon_key(h.get("team_a", "")) != ka
                        sa = h.get("score_b") if flip else h.get("score_a")
                        sb = h.get("score_a") if flip else h.get("score_b")
                        series_list.append({"sheet_game_id": sid, "score_a": sa, "score_b": sb})
                    latest = series_list[-1]
                    wins_a = sum(1 for g in series_list if int(g["score_a"] or 0) > int(g["score_b"] or 0))
                    wins_b = sum(1 for g in series_list if int(g["score_b"] or 0) > int(g["score_a"] or 0))
                    built.append({
                        "qcl_game_id": f"S{txt_sn}-{_slug(txt_wk)}-{idx:02d}",
                        "edition": txt_ed, "season": txt_sn, "week": txt_wk,
                        "team_a": ta, "team_b": tb, "scheduled_at_et": now_iso,
                        "status": "final",
                        "sheet_game_id": latest["sheet_game_id"],
                        "sheet_game_ids": [g["sheet_game_id"] for g in series_list],
                        "series_games": series_list,
                        "series_record": f"{wins_a}-{wins_b}" if len(series_list) > 1 else "",
                        "score_a": latest["score_a"], "score_b": latest["score_b"],
                    })
                else:
                    built.append({
                        "qcl_game_id": f"S{txt_sn}-{_slug(txt_wk)}-{idx:02d}",
                        "edition": txt_ed, "season": txt_sn, "week": txt_wk,
                        "team_a": ta, "team_b": tb, "scheduled_at_et": now_iso,
                        "status": "scheduled",
                    })
            finals_cnt = sum(1 for g in built if g["status"] == "final")
            st.success(f"Parsed {len(built)} unique matchups ({finals_cnt} already matched to Google Sheet scores, {len(built) - finals_cnt} pending).")
            st.dataframe(built, use_container_width=True, hide_index=True)

            replace_slate = st.checkbox("Replace existing games in this Stage/Round label", value=True, key=f"{root_key}_txt_rep")
            if st.button("Save Slate & Auto-Matched Scores", type="primary", use_container_width=True, key=f"{root_key}_txt_save"):
                base_games = [g for g in games if not (replace_slate and g.get("week") == txt_wk and int(g.get("season") or 0) == txt_sn)]
                updated_schedule = dict(schedule, games=base_games + built)
                _publish(
                    st, user, config, http, token, repo, branch, snapshot,
                    [{"path": "qcl_schedule.json", "action": "write", "content": _json_bytes(updated_schedule)}],
                    f"Import .txt slate [{txt_wk}] ({len(built)} games, {finals_cnt} scored)",
                    root_key,
                    f"Saved {len(built)} matchups for {txt_wk} ({finals_cnt} auto-scored from Google Sheets).",
                )
        return

    if mode == "➕ Add game":
        st.markdown("#### ① Pick season and teams")
        c1, c2, c3 = st.columns(3)
        edition = c1.text_input("Game Edition", value=default_edition, key=f"{root_key}_sch_ed").strip()
        season_num = int(
            c2.number_input("Season #", min_value=1, value=default_season, step=1, key=f"{root_key}_sch_sn")
        )
        week_label = c3.text_input("Week / Stage", value="Preseason", key=f"{root_key}_sch_wk").strip()

        t1, t2 = st.columns(2)
        team_choices = ["Choose a team…"] + teams + ["Custom team name…"]
        pick_a = _select(st, "Home / Team A", team_choices, f"{root_key}_sch_ta")
        team_a = (
            st.text_input("Enter Team A name", key=f"{root_key}_sch_ta_custom").strip()
            if pick_a == "Custom team name…"
            else ("" if pick_a == "Choose a team…" else pick_a)
        )
        pick_b = _select(st, "Away / Team B", team_choices, f"{root_key}_sch_tb")
        team_b = (
            st.text_input("Enter Team B name", key=f"{root_key}_sch_tb_custom").strip()
            if pick_b == "Custom team name…"
            else ("" if pick_b == "Choose a team…" else pick_b)
        )

        d1, d2 = st.columns(2)
        now_et = _now_est()
        game_date = d1.date_input("Game date (EST)", value=now_et.date(), key=f"{root_key}_sch_dt")
        game_time = d2.time_input("Tipoff time (EST)", value=dt.time(21, 0), key=f"{root_key}_sch_tm")
        discord_chan = st.text_input(
            "Discord lock channel ID (optional)",
            value=str(
                schedule.get("discord_channel_id")
                or config("QCL_DISCORD_SCHEDULE_CHANNEL_ID")
                or ""
            ),
            key=f"{root_key}_sch_dc",
        ).strip()

        # Validation & conflict warnings
        scheduled_dt = dt.datetime.combine(game_date, game_time, tzinfo=EST_TZ)
        iso_et = scheduled_dt.isoformat()
        if not team_a or not team_b:
            st.info("Pick both teams to preview and save.")
            return
        if team_a.casefold() == team_b.casefold():
            st.error("Team A and Team B cannot be the same team.")
            return

        duplicates = [
            g
            for g in games
            if g.get("status") != "canceled"
            and {str(g.get("team_a", "")).casefold(), str(g.get("team_b", "")).casefold()}
            == {team_a.casefold(), team_b.casefold()}
            and str(g.get("scheduled_at_et", ""))[:10] == str(game_date)
        ]
        conflicts = [
            g
            for g in games
            if g.get("status") != "canceled"
            and str(g.get("scheduled_at_et", "")) == iso_et
            and bool(
                {str(g.get("team_a", "")).casefold(), str(g.get("team_b", "")).casefold()}
                & {team_a.casefold(), team_b.casefold()}
            )
        ]
        if duplicates:
            st.warning(f"Duplicate warning: {team_a} vs. {team_b} already has a game on {game_date}.")
        if conflicts:
            st.warning(f"Conflict warning: One of these teams already plays at {scheduled_dt.strftime('%I:%M %p EST')}.")

        new_id = _next_qcl_game_id(games, edition, season_num)
        new_entry = {
            "qcl_game_id": new_id,
            "edition": edition,
            "season": season_num,
            "week": week_label or "Regular Season",
            "team_a": team_a,
            "team_b": team_b,
            "scheduled_at_et": iso_et,
            "status": "scheduled",
            "sheet_game_id": "",
            "score_a": None,
            "score_b": None,
            "discord_channel_id": discord_chan,
        }

        st.markdown("#### ② Preview")
        st.info(
            f"**{new_id}** · {team_a} vs. {team_b} · {week_label} · "
            f"{scheduled_dt.strftime('%b %d, %Y at %I:%M %p EST')}"
        )

        if st.button("Save game to Schedule", type="primary", use_container_width=True, key=f"{root_key}_sch_add_save"):
            updated_schedule = dict(schedule)
            updated_schedule["timezone"] = "America/New_York"
            if discord_chan:
                updated_schedule["discord_channel_id"] = discord_chan
            updated_schedule["games"] = games + [new_entry]
            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [{"path": "qcl_schedule.json", "action": "write", "content": _json_bytes(updated_schedule)}],
                f"Schedule game: {team_a} vs {team_b} ({new_id})",
                root_key,
                f"Added {team_a} vs. {team_b} ({new_id}) to the schedule.",
            )

    elif mode == "✏️ Edit / Postpone / Cancel":
        if not games:
            st.info("No scheduled games yet (Preseason). Use Add game to create the first matchup.")
            return

        idx = _select(
            st,
            "Choose a scheduled game",
            list(range(len(games))),
            f"{root_key}_sch_edit_idx",
            format_func=lambda i: (
                f"{games[i].get('qcl_game_id')} · {games[i].get('team_a')} vs. {games[i].get('team_b')} "
                f"({games[i].get('status', 'scheduled').upper()})"
            ),
        )
        target = dict(games[idx])
        parsed_dt = dt.datetime.fromisoformat(target["scheduled_at_et"]).astimezone(EST_TZ)

        c1, c2, c3 = st.columns(3)
        new_date = c1.date_input("Date (EST)", value=parsed_dt.date(), key=f"{root_key}_ed_dt_{idx}")
        new_time = c2.time_input("Time (EST)", value=parsed_dt.time(), key=f"{root_key}_ed_tm_{idx}")
        new_status = _select(
            st,
            "Status",
            ["scheduled", "postponed", "canceled", "forfeit", "final"],
            f"{root_key}_ed_st_{idx}",
            preferred=target.get("status", "scheduled"),
        )
        new_week = st.text_input("Week / Stage", value=str(target.get("week") or ""), key=f"{root_key}_ed_wk_{idx}").strip()

        if new_status == "forfeit":
            ff_teams = [str(target.get("team_a") or ""), str(target.get("team_b") or "")]
            ff_teams = [t for t in ff_teams if t]
            ff_winner = _select(
                st,
                "Forfeit Winner (awarded W)",
                ff_teams,
                f"{root_key}_ed_ffw_{idx}",
                preferred=str(target.get("forfeit_winner") or (ff_teams[0] if ff_teams else "")),
            )
            ff_loser = next((t for t in ff_teams if t != ff_winner), "")
            target["forfeit_winner"] = ff_winner
            target["forfeit_loser"] = ff_loser
            target["score_a"] = 20 if ff_winner == target.get("team_a") else 0
            target["score_b"] = 20 if ff_winner == target.get("team_b") else 0
            target["note"] = f"Forced forfeit — {ff_winner} awarded win"

        updated_dt = dt.datetime.combine(new_date, new_time, tzinfo=EST_TZ)
        target["scheduled_at_et"] = updated_dt.isoformat()
        target["status"] = new_status
        target["week"] = new_week

        st.markdown("#### Preview change")
        st.info(
            f"**{target['qcl_game_id']}** · {target['team_a']} vs. {target['team_b']} → "
            f"**{new_status.upper()}** · {updated_dt.strftime('%b %d, %Y %I:%M %p EST')} "
            f"(Sheet link preserved: `{target.get('sheet_game_id') or 'none'}`)"
        )

        if st.button("Save schedule update", type="primary", use_container_width=True, key=f"{root_key}_ed_save"):
            next_games = list(games)
            next_games[idx] = target
            updated_schedule = dict(schedule, games=next_games)
            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [{"path": "qcl_schedule.json", "action": "write", "content": _json_bytes(updated_schedule)}],
                f"Update schedule: {target['qcl_game_id']} ({new_status})",
                root_key,
                f"Updated {target['team_a']} vs. {target['team_b']} ({new_status}).",
            )

    elif mode == "🏳️ Forced Forfeit (Any Game ID)":
        st.markdown("#### 🏳️ Award Forced Forfeit Win (Any Game ID)")
        st.caption(
            "Works for any scheduled QCL Game ID, any Google Sheet Game ID, or any unplayed Game ID you enter manually. "
            "Game IDs remain visible to admins only."
        )
        sheet_games = _extract_sheet_games(frame)
        known_ids: dict[str, dict] = {}
        for g in games:
            qid = str(g.get("qcl_game_id") or "").strip()
            if qid:
                known_ids[qid] = {
                    "source": "schedule",
                    "team_a": str(g.get("team_a") or "").strip(),
                    "team_b": str(g.get("team_b") or "").strip(),
                    "edition": str(g.get("edition") or default_edition),
                    "season": int(g.get("season") or default_season),
                    "week": str(g.get("week") or "Regular Season"),
                }
        for sg in sheet_games:
            sid = str(sg.get("sheet_game_id") or "").strip()
            if sid and sid not in known_ids:
                st_teams = sg.get("teams") or []
                known_ids[sid] = {
                    "source": "sheet",
                    "team_a": st_teams[0] if len(st_teams) >= 1 else "",
                    "team_b": st_teams[1] if len(st_teams) >= 2 else "",
                    "edition": str(sg.get("edition") or default_edition),
                    "season": int(sg.get("season") or default_season),
                    "week": "Regular Season",
                }

        id_choices = ["Enter custom / new Game ID…"] + sorted(known_ids.keys(), key=lambda x: (len(x), x), reverse=True)
        picked_id = _select(
            st,
            "Select existing Game ID or enter any Game ID",
            id_choices,
            f"{root_key}_ff_pick_id",
            format_func=lambda k: (
                k
                if k == "Enter custom / new Game ID…"
                else f"{k} ({known_ids[k]['team_a'] or 'TBD'} vs. {known_ids[k]['team_b'] or 'TBD'})"
            ),
        )
        if picked_id == "Enter custom / new Game ID…":
            target_gid = st.text_input(
                "Game ID (e.g. 112, 8005, or QCL-2K27-S1-0008)",
                value=_next_qcl_game_id(games, default_edition, default_season),
                key=f"{root_key}_ff_custom_id",
            ).strip()
            pref_a, pref_b = "", ""
            ff_ed, ff_sn, ff_wk = default_edition, default_season, "Regular Season"
        else:
            target_gid = picked_id
            meta = known_ids[picked_id]
            pref_a, pref_b = meta["team_a"], meta["team_b"]
            ff_ed, ff_sn, ff_wk = meta["edition"], meta["season"], meta["week"]

        c_ed, c_sn, c_wk = st.columns(3)
        ff_ed = c_ed.text_input("Edition", value=ff_ed, key=f"{root_key}_ff_ed").strip() or default_edition
        ff_sn = int(c_sn.number_input("Season #", min_value=1, value=int(ff_sn), step=1, key=f"{root_key}_ff_sn"))
        ff_wk = c_wk.text_input("Week / Stage", value=ff_wk, key=f"{root_key}_ff_wk").strip() or "Regular Season"

        team_pool = sorted(set(teams + ([pref_a] if pref_a else []) + ([pref_b] if pref_b else [])))
        win_choices = ["Choose winning team…"] + team_pool + ["Custom team name…"]
        lose_choices = ["Choose forfeiting team…"] + team_pool + ["Custom team name…"]

        w_col, l_col = st.columns(2)
        pick_win = _select(
            w_col,
            "Winning Team (gets the W)",
            win_choices,
            f"{root_key}_ff_win_pick",
            preferred=pref_a if pref_a in win_choices else "Choose winning team…",
        )
        win_team = (
            w_col.text_input("Enter Winning Team name", key=f"{root_key}_ff_win_custom").strip()
            if pick_win == "Custom team name…"
            else ("" if pick_win == "Choose winning team…" else pick_win)
        )

        pick_lose = _select(
            l_col,
            "Forfeiting Team (gets the L)",
            lose_choices,
            f"{root_key}_ff_lose_pick",
            preferred=pref_b if pref_b in lose_choices else "Choose forfeiting team…",
        )
        lose_team = (
            l_col.text_input("Enter Forfeiting Team name", key=f"{root_key}_ff_lose_custom").strip()
            if pick_lose == "Custom team name…"
            else ("" if pick_lose == "Choose forfeiting team…" else pick_lose)
        )

        s1, s2, s3 = st.columns([1, 1, 2])
        win_pts = int(s1.number_input("Winner forfeit score", min_value=0, value=20, step=1, key=f"{root_key}_ff_wpts"))
        lose_pts = int(s2.number_input("Forfeit team score", min_value=0, value=0, step=1, key=f"{root_key}_ff_lpts"))
        ff_reason = s3.text_input("Admin note (optional)", value="No-show / forced forfeit", key=f"{root_key}_ff_note").strip()

        if not target_gid or not win_team or not lose_team:
            st.info("Enter a Game ID and select both the winning team and forfeiting team to preview.")
            return
        if win_team.casefold() == lose_team.casefold():
            st.error("Winning team and forfeiting team cannot be the same.")
            return

        st.markdown("#### Preview Forced Forfeit")
        st.warning(
            f"**Admin Game ID `{target_gid}`** · **{win_team}** ({win_pts}) def. **{lose_team}** ({lose_pts}) "
            f"by **FORFEIT** · {ff_ed} S{ff_sn} ({ff_wk})"
        )

        if st.button("Confirm & Save Forced Forfeit", type="primary", use_container_width=True, key=f"{root_key}_ff_save"):
            now_iso = _now_est().isoformat()
            next_games = [dict(g) for g in games]
            matched_idx = next(
                (
                    i
                    for i, g in enumerate(next_games)
                    if str(g.get("qcl_game_id") or "").strip() == target_gid
                    or str(g.get("sheet_game_id") or "").strip() == target_gid
                ),
                None,
            )
            ff_record = {
                "qcl_game_id": target_gid,
                "edition": ff_ed,
                "season": ff_sn,
                "week": ff_wk,
                "team_a": win_team,
                "team_b": lose_team,
                "scheduled_at_et": (
                    next_games[matched_idx].get("scheduled_at_et")
                    if matched_idx is not None and next_games[matched_idx].get("scheduled_at_et")
                    else now_iso
                ),
                "status": "forfeit",
                "forfeit_winner": win_team,
                "forfeit_loser": lose_team,
                "sheet_game_id": (
                    next_games[matched_idx].get("sheet_game_id")
                    if matched_idx is not None and next_games[matched_idx].get("sheet_game_id")
                    else (target_gid if target_gid.isdigit() else "")
                ),
                "score_a": win_pts,
                "score_b": lose_pts,
                "note": f"Forced forfeit ({ff_reason})" if ff_reason else "Forced forfeit",
            }
            if matched_idx is not None:
                next_games[matched_idx].update(ff_record)
            else:
                next_games.append(ff_record)

            updated_schedule = dict(schedule, games=next_games)
            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [{"path": "qcl_schedule.json", "action": "write", "content": _json_bytes(updated_schedule)}],
                f"Forced forfeit [{target_gid}]: {win_team} def. {lose_team}",
                root_key,
                f"Recorded forced forfeit for Game ID {target_gid}: {win_team} wins over {lose_team}.",
            )

    else:
        st.markdown("#### Match Google Sheet games to scheduled games")
        sheet_games = _extract_sheet_games(frame)
        if not games:
            st.info("No scheduled games exist yet. Add games first, then link their Sheet Game IDs here.")
            return
        if not sheet_games:
            st.info("No completed games found in the connected Google Sheet yet.")
            return

        by_sheet_id = {sg["sheet_game_id"]: sg for sg in sheet_games}
        already_linked = {
            str(g.get("sheet_game_id") or "").strip()
            for g in games
            if str(g.get("sheet_game_id") or "").strip()
        }

        updated_games = [dict(g) for g in games]
        assigned_in_pass: set[str] = set()

        for i, game in enumerate(updated_games):
            current_sid = str(game.get("sheet_game_id") or "").strip()
            # Auto-match exact ID if already stored
            if current_sid and current_sid in by_sheet_id and current_sid not in assigned_in_pass:
                assigned_in_pass.add(current_sid)
                sg = by_sheet_id[current_sid]
                status_label = f"Matched (`{current_sid}`)"
                default_choice = current_sid
            else:
                suggestion = _suggest_sheet_match(game, sheet_games, already_linked | assigned_in_pass)
                status_label = (
                    f"Suggested: `{suggestion['sheet_game_id']}` (needs review)"
                    if suggestion
                    else "Needs review"
                )
                default_choice = suggestion["sheet_game_id"] if suggestion else ""

            c1, c2, c3 = st.columns([2, 2, 1.4])
            c1.markdown(f"**{game['team_a']} vs. {game['team_b']}**\n\n`{game['qcl_game_id']}`")
            options = [""] + [
                sg["sheet_game_id"]
                for sg in sheet_games
                if sg["sheet_game_id"] == current_sid or sg["sheet_game_id"] not in assigned_in_pass
            ]
            chosen = _select(
                c2,
                "Sheet game",
                options,
                f"{root_key}_match_{i}",
                preferred=default_choice if default_choice in options else "",
                format_func=lambda sid: (
                    "Choose a game…"
                    if not sid
                    else f"Sheet game {sid} ({' vs. '.join(by_sheet_id[sid]['teams'])})"
                ),
            )
            c3.caption(status_label)
            if chosen:
                assigned_in_pass.add(chosen)
                sg = by_sheet_id[chosen]
                game["sheet_game_id"] = chosen
                game["score_a"] = sg["scores"].get(game["team_a"])
                game["score_b"] = sg["scores"].get(game["team_b"])
                if game["score_a"] is not None and game["score_b"] is not None:
                    game["status"] = "final"
            else:
                game["sheet_game_id"] = ""

        # Enforce 1-to-1 uniqueness check
        linked_list = [g["sheet_game_id"] for g in updated_games if g.get("sheet_game_id")]
        if len(linked_list) != len(set(linked_list)):
            st.error("Each Sheet game can only be attached to one scheduled game.")
            return

        st.markdown("#### Preview matched results")
        preview_rows = [
            {
                "QCL ID": g["qcl_game_id"],
                "Matchup": f"{g['team_a']} vs. {g['team_b']}",
                "Sheet ID": g.get("sheet_game_id") or "—",
                "Score": (
                    f"{g['score_a']}–{g['score_b']}"
                    if g.get("score_a") is not None and g.get("score_b") is not None
                    else "—"
                ),
                "Status": g.get("status", "scheduled").upper(),
            }
            for g in updated_games
        ]
        st.dataframe(preview_rows, hide_index=True, use_container_width=True)

        if st.button("Save matched games", type="primary", use_container_width=True, key=f"{root_key}_match_save"):
            updated_schedule = dict(schedule, games=updated_games)
            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [{"path": "qcl_schedule.json", "action": "write", "content": _json_bytes(updated_schedule)}],
                "Match scheduled games with Sheet results",
                root_key,
                "Saved schedule and Sheet result links.",
            )


# ---------------------------------------------------------------------------
# 2. PLAYER PICTURES: Generate or upload & preview inside real player card
# ---------------------------------------------------------------------------


def _player_card_stats(players: pd.DataFrame, player_name: str, team_name: str) -> list[tuple[str, object]]:
    rows = players[players["Player/Team"].eq(player_name)]
    if team_name:
        team_rows = rows[rows["Team Name"].eq(team_name)]
        if not team_rows.empty:
            rows = team_rows
    if rows.empty:
        return [("GP", 0)]
    metrics = []
    metrics.append(("GP", len(rows)))
    for col, label in [("PTS", "PPG"), ("REB", "RPG"), ("AST", "APG"), ("STL", "SPG"), ("BLK", "BPG")]:
        if col in rows.columns:
            vals = pd.to_numeric(rows[col], errors="coerce").dropna()
            if not vals.empty:
                metrics.append((label, round(float(vals.mean()), 1)))
    return metrics


def _render_cards_section(
    st, user, config, http, token, repo, branch, snapshot, players, root_key
):
    st.subheader("🎨 Player Pictures")
    st.caption(
        "Choose player → Describe or upload artwork → Preview inside the actual "
        "player card → Attach. Player names and stats always come from the card system."
    )

    if players.empty:
        st.info("No players found in the connected stats feed yet.")
        return

    meta = engine._metadata(http, token, repo, {"snapshot": snapshot, "staged": {}})
    all_teams = sorted(set(players["Team Name"].tolist()), key=str.casefold)
    team = _select(st, "① Filter by team (or all)", ["All teams"] + all_teams, f"{root_key}_card_team")
    pool = players if team == "All teams" else players[players["Team Name"].eq(team)]
    all_names = sorted(set(pool["Player/Team"].tolist()), key=str.casefold)

    query = st.text_input("Search player name", key=f"{root_key}_card_search").strip().casefold()
    filtered_names = [n for n in all_names if not query or query in n.casefold()]
    player = _select(st, "② Choose player", filtered_names, f"{root_key}_card_player")
    if not player:
        st.info("No matching players found.")
        return

    player_rows = pool[pool["Player/Team"].eq(player)]
    player_team = str(player_rows["Team Name"].iloc[0]) if not player_rows.empty else ""
    slug = _compact_slug(player)
    existing_stem = next(
        (k for k, v in meta.items() if isinstance(v, dict) and _compact_slug(v.get("player")) == slug),
        slug or "player",
    )
    existing_info = dict(meta.get(existing_stem) or {})
    existing_path = next(
        (
            p
            for p in sorted(snapshot["files"])
            if p.startswith("cards/")
            and len(PurePosixPath(p).parts) == 2
            and PurePosixPath(p).stem == existing_stem
            and PurePosixPath(p).suffix.lower() in IMAGE_EXTENSIONS
        ),
        "",
    )

    col_ctrl, col_prev = st.columns([1.25, 1])

    with col_ctrl:
        source_mode = st.radio(
            "③ Artwork source",
            ["✨ Generate artwork", "📤 Upload artwork"],
            horizontal=True,
            key=f"{root_key}_art_src_{slug}",
        )
        draft_key = f"{root_key}_generated_png_{slug}"
        provider_key = f"{root_key}_generated_by_{slug}"

        if source_mode == "✨ Generate artwork":
            available = img_providers.configured_providers(config)
            provider_choices = ["auto"] + available
            chosen_provider = _select(
                st,
                "Image provider (automatic credit failover)",
                provider_choices,
                f"{root_key}_img_prov_{slug}",
                format_func=lambda p: (
                    f"Auto ({' → '.join(x.title() for x in available) or 'No API key set'})"
                    if p == "auto"
                    else p.title()
                ),
            )
            style = _select(
                st,
                "Style",
                list(img_providers.STYLE_PRESETS.keys()),
                f"{root_key}_img_style_{slug}",
            )
            prompt_desc = st.text_area(
                "Describe the artwork",
                placeholder="e.g., Locked in on defense, neon court aura, intense focus",
                key=f"{root_key}_img_desc_{slug}",
            )
            ref_upload = st.file_uploader(
                "Optional player reference photo",
                type=["png", "jpg", "jpeg", "webp"],
                key=f"{root_key}_img_ref_{slug}",
            )
            if st.button("✨ Generate artwork", type="secondary", use_container_width=True, key=f"{root_key}_gen_btn_{slug}"):
                with st.spinner("Generating card artwork…"):
                    png_bytes, used_by, warns = img_providers.generate_player_artwork(
                        http,
                        config,
                        player_name=player,
                        team_name=player_team,
                        style_name=style,
                        description=prompt_desc,
                        reference_bytes=ref_upload.getvalue() if ref_upload else None,
                        preferred_provider=chosen_provider,
                    )
                st.session_state[draft_key] = png_bytes
                st.session_state[provider_key] = used_by
                for w in warns:
                    st.warning(w)
                st.success(f"Generated with {used_by}. Review the card preview before attaching.")
        else:
            uploaded = st.file_uploader(
                "Choose PNG, JPEG, or WebP artwork",
                type=["png", "jpg", "jpeg", "webp"],
                key=f"{root_key}_upl_art_{slug}",
            )
            if uploaded is not None:
                raw = uploaded.getvalue()
                engine._validate_content("cards/check.png", raw)
                st.session_state[draft_key] = raw
                st.session_state[provider_key] = "Uploaded file"

        award_label = _select(
            st,
            "Card badge",
            AWARDS,
            f"{root_key}_card_award_{slug}",
            preferred=str(existing_info.get("award") or "Player Card"),
        )

    candidate_bytes = st.session_state.get(draft_key)
    if candidate_bytes is None and existing_path:
        candidate_bytes = engine._read_file(http, token, repo, snapshot, existing_path)

    with col_prev:
        st.markdown("#### ④ Live card preview")
        visuals.install_styles()
        preview_uri = (
            "data:image/png;base64," + base64.b64encode(candidate_bytes).decode("ascii")
            if candidate_bytes
            else ""
        )
        card_markup = visuals.card_html(
            player,
            team=player_team,
            tier=award_label or "Player Card",
            image=preview_uri,
            stats=_player_card_stats(players, player, player_team),
            note=f"Source: {st.session_state.get(provider_key, 'Current card')}",
        )
        st.markdown(card_markup, unsafe_allow_html=True)

    has_new_image = st.session_state.get(draft_key) is not None
    if st.button(
        f"Attach picture to {player}",
        type="primary",
        disabled=not has_new_image,
        use_container_width=True,
        key=f"{root_key}_attach_btn_{slug}",
    ):
        new_bytes = st.session_state[draft_key]
        changes = []
        history = list(existing_info.get("previous_images") or [])

        # Preserve previous image in cards/archive/ so an admin can restore it.
        if existing_path:
            old_bytes = engine._read_file(http, token, repo, snapshot, existing_path)
            stamp = _now_est().strftime("%Y%m%d%H%M%S")
            old_ext = PurePosixPath(existing_path).suffix.lower() or ".png"
            backup_path = f"cards/archive/{existing_stem}_{stamp}{old_ext}"
            changes.append({"path": backup_path, "action": "write", "content": old_bytes})
            history.append(backup_path)
            if existing_path != f"cards/{existing_stem}.png":
                changes.append({"path": existing_path, "action": "delete"})

        target_path = f"cards/{existing_stem}.png"
        changes.append({"path": target_path, "action": "write", "content": new_bytes})

        updated_entry = dict(existing_info)
        updated_entry.update(
            {
                "player": player,
                "team": player_team,
                "award": award_label,
                "previous_images": history[-10:],
                "updated_at_et": _now_est().isoformat(),
            }
        )
        meta[existing_stem] = updated_entry
        changes.append({"path": "cards/meta.json", "action": "write", "content": _json_bytes(meta)})

        st.session_state.pop(draft_key, None)
        _publish(
            st,
            user,
            config,
            http,
            token,
            repo,
            branch,
            snapshot,
            changes,
            f"Update player card picture: {player}",
            root_key,
            f"Attached new card picture to {player} ({player_team}). Previous image backed up.",
        )


# ---------------------------------------------------------------------------
# 3. NEWS: Write, pin, expire, draft/publish
# ---------------------------------------------------------------------------


def _render_news_section(
    st, user, config, http, token, repo, branch, snapshot, players, root_key
):
    st.subheader("📰 News & Updates")
    st.caption("Write headline → Add update → Preview → Publish to League Home & News.")

    news_doc = _read_json_file(http, token, repo, snapshot, "qcl_news.json", {"posts": []})
    posts: list[dict] = list(news_doc.get("posts") or [])

    choices = ["➕ New post"] + [
        f"{'📌 ' if p.get('pinned') else ''}[{p.get('status', 'published').upper()}] {p.get('title', 'Untitled')}"
        for p in posts
    ]
    selected_label = _select(st, "Choose post", choices, f"{root_key}_news_pick")
    edit_index = choices.index(selected_label) - 1 if selected_label != "➕ New post" else -1
    existing = dict(posts[edit_index]) if edit_index >= 0 else {}

    headline = st.text_input("Headline", value=str(existing.get("title") or ""), key=f"{root_key}_nw_title_{edit_index}").strip()
    body = st.text_area("Message", value=str(existing.get("body") or ""), height=160, key=f"{root_key}_nw_body_{edit_index}").strip()

    c1, c2, c3 = st.columns(3)
    status = _select(
        c1,
        "Visibility",
        ["published", "draft"],
        f"{root_key}_nw_status_{edit_index}",
        preferred=str(existing.get("status") or "published"),
    )
    pinned = c2.checkbox("📌 Pin to top of Home", value=bool(existing.get("pinned")), key=f"{root_key}_nw_pin_{edit_index}")
    use_expiry = c3.checkbox("Set expiration date", value=bool(existing.get("expires_at")), key=f"{root_key}_nw_exp_on_{edit_index}")

    expires_iso = ""
    if use_expiry:
        default_exp = (
            dt.datetime.fromisoformat(existing["expires_at"]).astimezone(EST_TZ).date()
            if existing.get("expires_at")
            else (_now_est().date() + dt.timedelta(days=7))
        )
        exp_date = st.date_input("Expires after (EST)", value=default_exp, key=f"{root_key}_nw_exp_dt_{edit_index}")
        expires_iso = dt.datetime.combine(exp_date, dt.time(23, 59), tzinfo=EST_TZ).isoformat()

    qs_upload = st.file_uploader(
        "📰 Attach QsLetter Visual (PNG / JPG / WebP — auto-hosted to GitHub)",
        type=["png", "jpg", "jpeg", "webp"],
        key=f"{root_key}_nw_qs_file_{edit_index}",
    )
    with st.expander("Optional: manual image URL or team/player tag"):
        image_url = st.text_input("HTTPS image URL (optional)", value=str(existing.get("image_url") or ""), key=f"{root_key}_nw_img_{edit_index}").strip()
        tag_team = st.text_input("Linked team (optional)", value=str(existing.get("team") or ""), key=f"{root_key}_nw_tm_{edit_index}").strip()
        tag_player = st.text_input("Linked player (optional)", value=str(existing.get("player") or ""), key=f"{root_key}_nw_pl_{edit_index}").strip()

    if not headline or not body:
        st.info("Enter a headline and message to preview.")
        return

    post_id = str(existing.get("id") or f"news-{_now_est().strftime('%Y%m%d-%H%M%S')}-{_slug(headline)[:24]}")
    updated_post = {
        "id": post_id,
        "title": headline,
        "body": body,
        "date": str(existing.get("date") or _now_est().isoformat()),
        "updated_at": _now_est().isoformat(),
        "status": status,
        "pinned": bool(pinned),
        "expires_at": expires_iso,
        "image_url": image_url,
        "team": tag_team,
        "player": tag_player,
    }

    st.markdown("#### Preview")
    with st.container(border=True):
        prefix = "📌 PINNED · " if pinned else ""
        st.markdown(f"**{prefix}{headline}**")
        st.caption(f"Status: {status.upper()} · Posted EST")
        st.markdown(body)

    if st.button(
        "Publish news post" if status == "published" else "Save draft",
        type="primary",
        use_container_width=True,
        key=f"{root_key}_nw_save_{edit_index}",
    ):
        files_to_commit = []
        if qs_upload is not None:
            ext = qs_upload.name.rsplit(".", 1)[-1].lower()
            asset_path = f"assets/qsletter/{post_id}.{ext}"
            files_to_commit.append({"path": asset_path, "action": "write", "content": qs_upload.getvalue()})
            updated_post["image_url"] = f"https://raw.githubusercontent.com/{repo}/{branch}/{asset_path}"

        next_posts = list(posts)
        if edit_index >= 0:
            next_posts[edit_index] = updated_post
        else:
            next_posts.insert(0, updated_post)
        files_to_commit.append({"path": "qcl_news.json", "action": "write", "content": _json_bytes({"posts": next_posts})})
        _publish(
            st,
            user,
            config,
            http,
            token,
            repo,
            branch,
            snapshot,
            files_to_commit,
            f"Publish league news + QsLetter: {headline[:55]}",
            root_key,
            f"Saved “{headline}” ({status}).",
        )


# ---------------------------------------------------------------------------
# 4. SEASONS: Safe archive snapshot & separate new-season start
# ---------------------------------------------------------------------------


def _render_seasons_section(
    st, user, config, http, token, repo, branch, snapshot, frame, season_cfg, root_key
):
    st.subheader("🏆 Seasons")
    st.caption("Archive a completed season as a recoverable snapshot, or start a new season separately.")

    tab_arch, tab_new = st.tabs(["📦 Archive season safely", "🚀 Start new season"])
    active = dict(season_cfg.get("active") or {})
    edition = str(active.get("game_edition") or "2K27")
    season_num = int(active.get("season_number") or 1)
    season_label = str(active.get("season_label") or f"QCL Season {season_num}")

    with tab_arch:
        st.info(
            f"Active season: **{season_label}** ({edition} · Season {season_num}). "
            "Archiving saves a complete read-only snapshot under `archives/seasons/` without deleting active data."
        )

        # Filter current season rows from load_data()
        season_rows = frame.copy()
        if not season_rows.empty and "Season" in season_rows.columns:
            season_rows = season_rows[pd.to_numeric(season_rows["Season"], errors="coerce").eq(season_num)]
        if not season_rows.empty and "Game Edition" in season_rows.columns:
            season_rows = season_rows[season_rows["Game Edition"].astype(str).eq(edition)]

        schedule = _read_json_file(http, token, repo, snapshot, "qcl_schedule.json", {"games": []})
        season_games = [
            g for g in (schedule.get("games") or [])
            if int(g.get("season") or 0) == season_num and str(g.get("edition") or "") == edition
        ]
        news_doc = _read_json_file(http, token, repo, snapshot, "qcl_news.json", {"posts": []})
        meta = engine._metadata(http, token, repo, {"snapshot": snapshot, "staged": {}})

        st.markdown("#### Snapshot summary")
        m1, m2, m3 = st.columns(3)
        m1.metric("Stat rows", len(season_rows))
        m2.metric("Scheduled games", len(season_games))
        m3.metric("Card entries", len(meta))

        confirm_arch = st.checkbox(
            f"I reviewed this snapshot and want to archive {season_label} ({edition}).",
            key=f"{root_key}_arch_confirm",
        )
        if st.button(
            f"Archive {season_label}",
            type="primary",
            disabled=not confirm_arch,
            use_container_width=True,
            key=f"{root_key}_arch_btn",
        ):
            ed_slug = _slug(edition) or "2k27"
            s_slug = _slug(season_label) or f"season-{season_num}"
            csv_path = f"archives/seasons/{ed_slug}/{s_slug}.csv"
            bundle_path = f"archives/seasons/{ed_slug}/{s_slug}_snapshot.json"

            csv_bytes = season_rows.to_csv(index=False).encode("utf-8")
            bundle = {
                "archived_at_et": _now_est().isoformat(),
                "game_edition": edition,
                "season_number": season_num,
                "season_label": season_label,
                "schedule_games": season_games,
                "news_posts": news_doc.get("posts") or [],
                "cards_meta": meta,
                "season_config": active,
            }

            updated_cfg = json.loads(json.dumps(season_cfg))
            closed = list(updated_cfg.get("closed_seasons") or [])
            closed = [
                c for c in closed
                if not (c.get("game_edition") == edition and int(c.get("season_number") or 0) == season_num)
            ]
            closed.append(
                {
                    "game_edition": edition,
                    "season_number": season_num,
                    "season_label": season_label,
                    "csv_path": csv_path,
                    "snapshot_path": bundle_path,
                    "closed_at": _now_est().isoformat(),
                    "row_count": int(len(season_rows)),
                    "read_only": True,
                }
            )
            updated_cfg["closed_seasons"] = closed

            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [
                    {"path": csv_path, "action": "write", "content": csv_bytes},
                    {"path": bundle_path, "action": "write", "content": _json_bytes(bundle)},
                    {"path": "qcl_season_config.json", "action": "write", "content": _json_bytes(updated_cfg)},
                ],
                f"Archive season: {season_label} ({edition})",
                root_key,
                f"Archived {season_label} ({len(season_rows)} stat rows, {len(season_games)} games).",
            )

    with tab_new:
        st.caption("Starting a new season updates `qcl_season_config.json` without erasing archived seasons.")
        next_ed = st.text_input("New Game Edition", value=edition, key=f"{root_key}_ns_ed").strip()
        next_num = int(st.number_input("New Season #", min_value=1, value=season_num + 1, step=1, key=f"{root_key}_ns_num"))
        next_lbl = st.text_input("Season Label", value=f"QCL Season {next_num}", key=f"{root_key}_ns_lbl").strip()
        carry_teams = st.checkbox("Carry over existing teams & rosters", value=True, key=f"{root_key}_ns_carry")

        st.info(
            f"Preview: Set active season to **{next_lbl}** ({next_ed} · Season {next_num}) · "
            f"Rosters: {'Carried over' if carry_teams else 'Fresh start'}."
        )
        if st.button("Activate new season", type="primary", use_container_width=True, key=f"{root_key}_ns_btn"):
            updated_cfg = json.loads(json.dumps(season_cfg))
            updated_cfg["active"] = {
                **active,
                "game_edition": next_ed,
                "season_number": next_num,
                "season_label": next_lbl,
                "carry_over_rosters": bool(carry_teams),
            }
            _publish(
                st,
                user,
                config,
                http,
                token,
                repo,
                branch,
                snapshot,
                [{"path": "qcl_season_config.json", "action": "write", "content": _json_bytes(updated_cfg)}],
                f"Start new season: {next_lbl} ({next_ed})",
                root_key,
                f"Activated {next_lbl} ({next_ed}).",
            )


# ---------------------------------------------------------------------------
# 5. BACKUPS & RESTORE: Restore archived card artwork or data files
# ---------------------------------------------------------------------------


def _render_backups_section(
    st, user, config, http, token, repo, branch, snapshot, root_key
):
    st.subheader("↩️ Backups & Restore")
    st.caption("Restore a previous player card image or inspect archived season snapshots.")

    meta = engine._metadata(http, token, repo, {"snapshot": snapshot, "staged": {}})
    restorable = {
        stem: info
        for stem, info in meta.items()
        if isinstance(info, dict) and info.get("previous_images")
    }
    if not restorable:
        st.info("No previous card image backups exist yet. Replacing a card image automatically creates a backup.")
        return

    stem = _select(
        st,
        "Choose player card with backups",
        sorted(restorable.keys()),
        f"{root_key}_bk_stem",
        format_func=lambda s: f"{restorable[s].get('player', s)} ({len(restorable[s]['previous_images'])} backup(s))",
    )
    info = dict(restorable[stem])
    backups = [p for p in info.get("previous_images") or [] if p in snapshot["files"]]
    if not backups:
        st.info("Backup files were not found in this branch snapshot.")
        return

    chosen_backup = _select(st, "Choose backup version", list(reversed(backups)), f"{root_key}_bk_file")
    backup_bytes = engine._read_file(http, token, repo, snapshot, chosen_backup)
    st.image(backup_bytes, caption=f"Backup preview: {chosen_backup}", width=240)

    if st.button(f"Restore this image for {info.get('player', stem)}", type="primary", use_container_width=True, key=f"{root_key}_bk_restore"):
        target_path = f"cards/{stem}.png"
        info["updated_at_et"] = _now_est().isoformat()
        meta[stem] = info
        _publish(
            st,
            user,
            config,
            http,
            token,
            repo,
            branch,
            snapshot,
            [
                {"path": target_path, "action": "write", "content": backup_bytes},
                {"path": "cards/meta.json", "action": "write", "content": _json_bytes(meta)},
            ],
            f"Restore card artwork: {info.get('player', stem)}",
            root_key,
            f"Restored previous artwork for {info.get('player', stem)}.",
        )



def _render_bracket_section(st, user, config, http, token, repo, branch, snapshot, root_key):
    st.subheader("🏆 Bracket & Finals — 1-Click Control")
    st.caption("Tap a big button to advance a team or crown the QCL Champion. Saves straight to GitHub.")

    t_path = Path(__file__).resolve().with_name("qcl_tournament.json")
    t_data = _read_json_file(
        http, token, repo, snapshot, "qcl_tournament.json",
        json.loads(t_path.read_text(encoding="utf-8")) if t_path.exists() else {"teams": [], "series": []}
    )
    teams_by_id = {t["id"]: t for t in (t_data.get("teams") or []) if isinstance(t, dict) and "id" in t}
    series_list = t_data.get("series") or []
    series_by_id = {s["id"]: s for s in series_list if isinstance(s, dict) and "id" in s}

    def _resolve_slot(slot):
        if "team_id" in slot:
            return slot["team_id"]
        src_s = series_by_id.get(slot.get("winner_of"))
        if src_s and src_s.get("status") == "completed":
            return src_s.get("winner_id")
        return None

    def _tname(tid):
        if not tid or tid not in teams_by_id:
            return "TBD"
        tm = teams_by_id[tid]
        sd = tm.get("seed")
        return f"#{sd} {tm['name']}" if sd is not None else str(tm["name"])

    round_order = [
        ("final", "🔥 Championship Finals"),
        ("semifinal", "Semifinals"),
        ("quarterfinal", "Quarterfinals"),
        ("opening", "Opening Round"),
    ]

    for r_key, r_label in round_order:
        r_items = [s for s in series_list if s.get("round") == r_key]
        if not r_items:
            continue
        st.markdown(f"### {r_label}")
        for s in r_items:
            p_ids = [_resolve_slot(sl) for sl in (s.get("slots") or [])]
            if len(p_ids) < 2 or None in p_ids:
                continue
            t_a, t_b = _tname(p_ids[0]), _tname(p_ids[1])
            bo = int(s.get("best_of", t_data.get("best_of", 3)))
            target = bo // 2 + 1
            win_id = s.get("winner_id")
            status_txt = f"✅ Winner: **{_tname(win_id)}**" if s.get("status") == "completed" and win_id else "⏳ **In Progress / No Winner Yet**"

            with st.container(border=True):
                st.markdown(f"**{s['id']} · {t_a} vs. {t_b}** — {status_txt}")
                b1, b2, b3 = st.columns([2, 2, 1.3])
                verb = "🏆 Crown" if r_key == "final" else "✅ Advance"
                if b1.button(f"{verb} {t_a}", key=f"{root_key}_br_a_{s['id']}", type="primary" if r_key == "final" else "secondary", use_container_width=True):
                    s["status"] = "completed"
                    s["winner_id"] = p_ids[0]
                    s["wins"] = [target, 0]
                    t_path.write_text(json.dumps(t_data, indent=2) + "\n", encoding="utf-8")
                    _publish(
                        st, user, config, http, token, repo, branch, snapshot,
                        [{"path": "qcl_tournament.json", "action": "write", "content": _json_bytes(t_data)}],
                        f"Bracket update: {t_a} wins {s['id']}",
                        root_key,
                        f"Saved! {t_a} marked winner of {s['id']}.",
                    )
                if b2.button(f"{verb} {t_b}", key=f"{root_key}_br_b_{s['id']}", type="primary" if r_key == "final" else "secondary", use_container_width=True):
                    s["status"] = "completed"
                    s["winner_id"] = p_ids[1]
                    s["wins"] = [0, target]
                    t_path.write_text(json.dumps(t_data, indent=2) + "\n", encoding="utf-8")
                    _publish(
                        st, user, config, http, token, repo, branch, snapshot,
                        [{"path": "qcl_tournament.json", "action": "write", "content": _json_bytes(t_data)}],
                        f"Bracket update: {t_b} wins {s['id']}",
                        root_key,
                        f"Saved! {t_b} marked winner of {s['id']}.",
                    )
                if b3.button("⏳ Clear Winner", key=f"{root_key}_br_p_{s['id']}", use_container_width=True):
                    s["status"] = "pending"
                    s["winner_id"] = None
                    s["wins"] = None
                    t_path.write_text(json.dumps(t_data, indent=2) + "\n", encoding="utf-8")
                    _publish(
                        st, user, config, http, token, repo, branch, snapshot,
                        [{"path": "qcl_tournament.json", "action": "write", "content": _json_bytes(t_data)}],
                        f"Bracket update: {s['id']} set to pending",
                        root_key,
                        f"Saved! {s['id']} reset to pending (no winner).",
                    )


def _normalize_tags(raw_val, default_type="Regular Season") -> list[str]:
    valid = ("Regular Season", "Tournament", "Playoffs")
    if isinstance(raw_val, list):
        tags = [t for t in raw_val if t in valid]
        return tags if tags else [default_type if default_type in valid else "Regular Season"]
    if isinstance(raw_val, str) and raw_val.strip():
        parts = [p.strip() for p in raw_val.split(",") if p.strip() in valid]
        return parts if parts else [default_type if default_type in valid else "Regular Season"]
    return [default_type if default_type in valid else "Regular Season"]


def _render_tag_games_section(st, user, config, http, token, repo, branch, snapshot, frame, root_key):
    st.subheader("🎯 Tag Games — Regular Season, Tournament, and/or Playoffs")
    st.caption(
        "All games ALWAYS count toward total player & team stats. Toggle one or more tags ON/OFF per game "
        "(a game can count toward **Regular Season**, **Tournament**, **Playoffs**, or **any combination**)."
    )

    ov_path = Path(__file__).resolve().with_name("game_overrides.json")
    ov_doc = _read_json_file(
        http, token, repo, snapshot, "game_overrides.json",
        json.loads(ov_path.read_text(encoding="utf-8")) if ov_path.exists() else {"overrides": {}}
    )
    overrides = ov_doc.get("overrides") if isinstance(ov_doc, dict) else {}
    if not isinstance(overrides, dict):
        overrides = {}

    if frame.empty or "Type" not in frame.columns:
        st.info("No sheet games loaded yet. Click **Refresh Data** in the sidebar first.")
        return

    t_rows = frame[frame["Type"].astype(str).str.strip().str.lower() == "team"].copy()
    if "Game Edition" in t_rows.columns and t_rows["Game Edition"].astype(str).str.upper().str.contains("2K27", na=False).any():
        t_rows = t_rows[t_rows["Game Edition"].astype(str).str.upper().str.contains("2K27", na=False)]

    if t_rows.empty:
        st.info("No 2K27 games found in the sheet yet.")
        return

    games = []
    for (ed, sn, gid), grp in t_rows.groupby(["Game Edition", "Season", "Game_ID"], sort=False):
        if len(grp) < 2:
            continue
        r1, r2 = grp.iloc[0], grp.iloc[1]
        gid_int = int(gid)
        ov_key = f"{ed}|{sn}|{gid_int}"
        default_t = str(r1.get("Game_Type", "Regular Season")).split(",")[0].strip()
        tags = _normalize_tags(overrides.get(ov_key), default_t)
        games.append({
            "ov_key": ov_key,
            "gid": gid_int,
            "label": f"Game #{gid_int}: {r1['Team Name']} ({int(r1.get('PTS', 0))}) vs. {r2['Team Name']} ({int(r2.get('PTS', 0))})",
            "tags": tags,
            "is_overridden": ov_key in overrides,
        })

    games.sort(key=lambda x: x["gid"], reverse=True)
    for g in games:
        tags = g["tags"]
        badges = []
        if "Regular Season" in tags:
            badges.append("📅 Regular Season")
        if "Tournament" in tags:
            badges.append("🏆 Tournament")
        if "Playoffs" in tags:
            badges.append("👑 Playoffs")
        badge_str = " + ".join(badges)

        with st.container(border=True):
            c1, c2, c3, c4, c5 = st.columns([3.0, 1.35, 1.35, 1.3, 0.9])
            c1.markdown(f"**{g['label']}**  \nActive tags: **{badge_str}**")

            def _toggle_tag(target_tag):
                new_tags = list(tags)
                if target_tag in new_tags:
                    if len(new_tags) > 1:
                        new_tags.remove(target_tag)
                else:
                    new_tags.append(target_tag)
                overrides[g["ov_key"]] = new_tags
                new_doc = {"overrides": overrides}
                ov_path.write_text(json.dumps(new_doc, indent=2) + "\n", encoding="utf-8")
                st.cache_data.clear()
                _publish(
                    st, user, config, http, token, repo, branch, snapshot,
                    [{"path": "game_overrides.json", "action": "write", "content": _json_bytes(new_doc)}],
                    f"Update tags for Game #{g['gid']}: {', '.join(new_tags)}",
                    root_key,
                    f"Saved! Game #{g['gid']} tagged as: {' + '.join(new_tags)}.",
                )

            rs_on = "Regular Season" in tags
            tr_on = "Tournament" in tags
            po_on = "Playoffs" in tags

            if c2.button(f"{'✅' if rs_on else '➕'} Reg Season", key=f"{root_key}_tg_rs_{g['ov_key']}", type="primary" if rs_on else "secondary", use_container_width=True):
                _toggle_tag("Regular Season")
            if c3.button(f"{'✅' if tr_on else '➕'} Tournament", key=f"{root_key}_tg_tr_{g['ov_key']}", type="primary" if tr_on else "secondary", use_container_width=True):
                _toggle_tag("Tournament")
            if c4.button(f"{'✅' if po_on else '➕'} Playoffs", key=f"{root_key}_tg_po_{g['ov_key']}", type="primary" if po_on else "secondary", use_container_width=True):
                _toggle_tag("Playoffs")
            if c5.button("↩️", key=f"{root_key}_tg_x_{g['ov_key']}", help="Reset to Auto", use_container_width=True, disabled=not g["is_overridden"]):
                overrides.pop(g["ov_key"], None)
                new_doc = {"overrides": overrides}
                ov_path.write_text(json.dumps(new_doc, indent=2) + "\n", encoding="utf-8")
                st.cache_data.clear()
                _publish(
                    st, user, config, http, token, repo, branch, snapshot,
                    [{"path": "game_overrides.json", "action": "write", "content": _json_bytes(new_doc)}],
                    f"Reset Game #{g['gid']} tags",
                    root_key,
                    f"Reset Game #{g['gid']} tags to auto.",
                )


# ---------------------------------------------------------------------------
# LANDING ENTRYPOINT
# ---------------------------------------------------------------------------


def render_admin_console(st, user, config, http, stats_loader=None):
    st.title("🏀 QCL Admin Center")
    st.caption("Pick → Change → Preview → Save. No code or JSON editing required.")

    if not _gate(st, user, config):
        return

    top_l, top_r = st.columns([3, 1])
    with top_r:
        if st.button("🔒 Lock", key="qcl_easy_admin_lock", use_container_width=True):
            engine._clear_admin_work(st.session_state)
            st.session_state.pop("qcl_admin_user_id", None)
            st.session_state.pop("qcl_admin_expires_at", None)
            _rerun(st)

    repo = str(config("QCL_ADMIN_DATA_REPO") or DEFAULT_REPO).strip()
    branch = str(config("QCL_ADMIN_DATA_BRANCH") or "main").strip()
    token = str(config("QCL_ADMIN_GITHUB_TOKEN") or "").strip()

    context = f"{(user or {}).get('id')}|{repo}|{branch}|{st.session_state.get('qcl_admin_expires_at')}"
    root_key = f"qcl_admin_ui_easy_{_short_key(context)}"
    active_section_key = f"{root_key}_section"
    current_section = st.session_state.get(active_section_key, "home")

    # All 7 large action buttons active in two clean rows (4 + 3)
    row1 = st.columns(4)
    for idx, (sec_id, title, subtitle) in enumerate(FIVE_ACTIONS[:4]):
        with row1[idx]:
            if st.button(
                title,
                key=f"{root_key}_tile_{sec_id}",
                type="primary" if current_section == sec_id else "secondary",
                help=subtitle,
                use_container_width=True,
            ):
                st.session_state[active_section_key] = sec_id
                _rerun(st)
    row2 = st.columns(3)
    for idx, (sec_id, title, subtitle) in enumerate(FIVE_ACTIONS[4:]):
        with row2[idx]:
            if st.button(
                title,
                key=f"{root_key}_tile_{sec_id}",
                type="primary" if current_section == sec_id else "secondary",
                help=subtitle,
                use_container_width=True,
            ):
                st.session_state[active_section_key] = sec_id
                _rerun(st)

    notice = st.session_state.get(f"{root_key}_notice")
    if isinstance(notice, dict):
        st.success(notice["message"])
        st.markdown(f"[View saved commit on GitHub]({notice['url']})")
        if st.button("Dismiss", key=f"{root_key}_dismiss"):
            st.session_state.pop(f"{root_key}_notice", None)
            _rerun(st)

    try:
        user_dict = user if isinstance(user, dict) else {"id": str(user or "")}
        engine._assert_authorized(st, user_dict, config)
        repo = engine._validate_repo_name(repo)
        branch = engine._validate_branch(branch)

        if current_section == "advanced":
            if st.button("← Back to QCL Admin Center", key=f"{root_key}_back_adv"):
                st.session_state[active_section_key] = "home"
                _rerun(st)
            engine.render_admin_console(st, user, config, http)
            return

        snapshot_key = f"{root_key}_snapshot"
        snapshot = st.session_state.get(snapshot_key)
        if snapshot is None:
            with st.spinner("Loading QCL workspace…"):
                snapshot = engine._snapshot(http, token, repo, branch, require_private=False)
            st.session_state[snapshot_key] = snapshot

        frame = _load_feed(stats_loader)
        players = _players_df(frame)
        season_cfg = _read_json_file(http, token, repo, snapshot, "qcl_season_config.json", {})

        if current_section == "home":
            st.info("Tap any big button above — **Bracket & Finals**, **Tag Games**, **Schedule**, **Player Pictures**, **News**, **Seasons**, or **Backups**.")
        elif current_section == "bracket":
            _render_bracket_section(st, user, config, http, token, repo, branch, snapshot, root_key)
        elif current_section == "tag_games":
            _render_tag_games_section(st, user, config, http, token, repo, branch, snapshot, frame, root_key)
        elif current_section == "schedule":
            _render_schedule_section(st, user, config, http, token, repo, branch, snapshot, frame, season_cfg, root_key)
        elif current_section == "cards":
            _render_cards_section(st, user, config, http, token, repo, branch, snapshot, players, root_key)
        elif current_section == "news":
            _render_news_section(st, user, config, http, token, repo, branch, snapshot, players, root_key)
        elif current_section == "seasons":
            _render_seasons_section(st, user, config, http, token, repo, branch, snapshot, frame, season_cfg, root_key)
        elif current_section == "backups":
            _render_backups_section(st, user, config, http, token, repo, branch, snapshot, root_key)

        st.divider()
        foot_l, foot_r = st.columns([3, 1])
        foot_l.caption(f"Connected: `{repo}` · `{branch}` · Timezone: EST (`America/New_York`)")
        with foot_r:
            if st.button("⚙️ Advanced details", key=f"{root_key}_open_adv", use_container_width=True):
                st.session_state[active_section_key] = "advanced"
                _rerun(st)

    except (engine.AdminConsoleError, img_providers.ImageProviderError) as exc:
        st.error(str(exc))
    except Exception as exc:
        import re as _err_re, traceback as _tb
        frames = _tb.extract_tb(exc.__traceback__) if exc.__traceback__ else []
        trace_str = " -> ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}({f.line})" for f in frames[-3:])
        safe_detail = _err_re.sub(r"(gh[pousr]_[A-Za-z0-9_]+|Bearer\s+\S+)", "[REDACTED]", f"{exc} | {trace_str}")
        st.error(
            f"Admin action could not complete ({type(exc).__name__}: {safe_detail}). "
            "No credentials were exposed."
        )