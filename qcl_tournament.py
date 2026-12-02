"""Read-only QCL tournament page. No statistics pipeline required."""

import json
import logging
from pathlib import Path

import streamlit as st


ROUND_NAMES = (
    ("opening", "Opening Round"),
    ("quarterfinal", "Quarterfinals"),
    ("semifinal", "Semifinals"),
    ("final", "Championship"),
)


def _load_tournament():
    path = Path(__file__).resolve().with_name("qcl_tournament.json")
    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, dict):
        raise ValueError("Tournament must be a JSON object.")

    teams = data.get("teams")
    series = data.get("series")

    if not isinstance(teams, list) or not isinstance(series, list):
        raise ValueError("Tournament teams and series must be lists.")

    teams_by_id = {team["id"]: team for team in teams}
    series_by_id = {item["id"]: item for item in series}

    if len(teams_by_id) != len(teams):
        raise ValueError("Duplicate team IDs.")
    if len(series_by_id) != len(series):
        raise ValueError("Duplicate series IDs.")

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

        wins = item.get("wins")
        if wins is not None:
            if (
                not isinstance(wins, list)
                or len(wins) != 2
                or any(type(value) is not int or value < 0 for value in wins)
            ):
                raise ValueError("Invalid series score.")

            best_of = item.get("best_of", data.get("best_of", 3))
            if type(best_of) is not int or best_of < 1 or best_of % 2 != 1:
                raise ValueError("Invalid best-of format.")

            target = best_of // 2 + 1
            if completed:
                winning_index = participants.index(winner_id)
                if (
                    wins[winning_index] != target
                    or wins[1 - winning_index] >= target
                ):
                    raise ValueError("Score does not match the winner.")

    return data, teams_by_id, series_by_id, resolve


def render():
    st.title("🏆 Tournament Central")
    st.caption("Series results, advancement, and tournament status.")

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
        f"Best-of-{data.get('best_of', 3)} series"
    )

    def team_label(team_id):
        team = teams[team_id]
        seed = team.get("seed")
        prefix = f"#{seed} " if seed is not None else ""
        return prefix + str(team["name"])

    def slot_label(slot):
        team_id = resolve(slot)
        if team_id:
            return team_label(team_id)
        return f"Winner of {slot['winner_of']}"

    eliminated = set()
    completed_count = 0

    for item in series_by_id.values():
        if item.get("status") == "completed":
            completed_count += 1
            for slot in item["slots"]:
                team_id = resolve(slot)
                if team_id != item["winner_id"]:
                    eliminated.add(team_id)

    c1, c2, c3 = st.columns(3)
    c1.metric("Teams", len(teams))
    c2.metric("Still in contention", len(teams) - len(eliminated))
    c3.metric("Completed series", completed_count)

    tabs = st.tabs(["Matchups & Results", "Team Status", "Schedule"])

    with tabs[0]:
        for round_id, round_name in ROUND_NAMES:
            st.subheader(round_name)

            for item in series_by_id.values():
                if item["round"] != round_id:
                    continue

                with st.container(border=True):
                    st.caption(
                        f"{item['id']} · "
                        f"Best of {item.get('best_of', data.get('best_of', 3))}"
                    )

                    labels = [slot_label(slot) for slot in item["slots"]]
                    st.markdown(f"**{labels[0]} vs. {labels[1]}**")

                    if item.get("status") == "completed":
                        winner_id = item["winner_id"]
                        wins = item.get("wins")
                        if wins is not None:
                            participants = [resolve(s) for s in item["slots"]]
                            index = participants.index(winner_id)
                            result = f" — {wins[index]}–{wins[1 - index]}"
                        else:
                            result = " — series score not recorded"

                        action = (
                            "wins the championship"
                            if round_id == "final"
                            else "advances"
                        )
                        st.success(f"{team_label(winner_id)} {action}{result}")
                    else:
                        st.caption("Result not recorded.")

    with tabs[1]:
        final = series_by_id.get("F1", {})
        champion = (
            final.get("winner_id")
            if final.get("status") == "completed"
            else None
        )

        rows = []
        for team_id, team in sorted(
            teams.items(), key=lambda pair: pair[1].get("seed", 999)
        ):
            status = (
                "Champion" if team_id == champion
                else "Eliminated" if team_id in eliminated
                else "In contention"
            )
            rows.append({
                "Seed": team.get("seed"),
                "Team": team["name"],
                "Status": status,
            })

        st.dataframe(rows, use_container_width=True, hide_index=True)
        st.caption(
            "Elimination applies only to this tournament. "
            "This page does not remove or modify player statistics."
        )

    with tabs[2]:
        st.info("Confirmed dates and times have not been entered.")
        st.caption(
            "Pending matchups appear under Matchups & Results. "
            "This version does not yet display individual game schedules."
        )
