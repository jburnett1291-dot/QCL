"""Tournament result editor using the existing protected publishing engine."""

import copy
import json
from datetime import datetime, timezone

import qcl_admin_console as engine


def validate(data):
    """Validate identities, bracket dependencies, and recorded results."""
    def require(condition, message):
        if not condition:
            raise engine.AdminConsoleError(message)

    require(isinstance(data, dict), "Tournament must be a JSON object.")
    teams = data.get("teams")
    items = data.get("series")
    require(isinstance(teams, list) and teams, "Tournament teams are missing.")
    require(isinstance(items, list) and items, "Tournament series are missing.")

    team_map = {}
    for team in teams:
        require(isinstance(team, dict), "Invalid team record.")
        team_id = team.get("id")
        require(
            isinstance(team_id, str) and team_id and team_id not in team_map,
            "Team IDs must be unique, nonempty strings.",
        )
        require(
            isinstance(team.get("name"), str) and team["name"].strip(),
            "Each team needs a name.",
        )
        team_map[team_id] = team

    series_map = {}
    for item in items:
        require(isinstance(item, dict), "Invalid series record.")
        series_id = item.get("id")
        require(
            isinstance(series_id, str)
            and series_id
            and series_id not in series_map,
            "Series IDs must be unique, nonempty strings.",
        )
        series_map[series_id] = item

    resolved = {}
    visiting = set()

    def resolve(series_id):
        if series_id in resolved:
            return resolved[series_id]
        require(series_id not in visiting, "Bracket contains a circular reference.")
        require(series_id in series_map, "Bracket references an unknown series.")
        visiting.add(series_id)
        item = series_map[series_id]
        slots = item.get("slots")
        require(
            isinstance(slots, list) and len(slots) == 2,
            "Each series needs exactly two slots.",
        )

        participants = []
        for slot in slots:
            require(isinstance(slot, dict), "Invalid bracket slot.")
            require(
                ("team_id" in slot) != ("winner_of" in slot),
                "A slot must identify either a team or a previous winner.",
            )
            if "team_id" in slot:
                team_id = slot["team_id"]
                require(
                    isinstance(team_id, str) and team_id in team_map,
                    "Bracket references an unknown team.",
                )
            else:
                source_id = slot["winner_of"]
                require(
                    isinstance(source_id, str) and source_id in series_map,
                    "Bracket references an unknown series.",
                )
                resolve(source_id)
                source = series_map[source_id]
                team_id = (
                    source.get("winner_id")
                    if source.get("status") == "completed"
                    else None
                )
            participants.append(team_id)

        require(
            participants[0] is None
            or participants[1] is None
            or participants[0] != participants[1],
            "A team cannot play itself.",
        )

        status = item.get("status")
        require(
            status in {"pending", "in_progress", "completed"},
            "Unsupported series status.",
        )
        best_of = item.get("best_of", data.get("best_of", 3))
        require(
            type(best_of) is int and best_of > 0 and best_of % 2 == 1,
            "Best-of must be a positive odd integer.",
        )
        target = best_of // 2 + 1
        wins = item.get("wins")
        winner_id = item.get("winner_id")

        if wins is not None:
            require(
                isinstance(wins, list)
                and len(wins) == 2
                and all(type(n) is int and 0 <= n <= target for n in wins),
                "Invalid series score.",
            )
            require(None not in participants, "Scored series needs both teams.")

        if status == "completed":
            require(
                isinstance(winner_id, str)
                and winner_id in team_map
                and winner_id in participants
                and None not in participants,
                "Completed series needs two teams and a valid winner.",
            )
            if wins is not None:
                index = participants.index(winner_id)
                require(
                    wins[index] == target and wins[1 - index] < target,
                    "Series score does not match its winner.",
                )
        else:
            require(winner_id is None, "Unfinished series cannot have a winner.")
            if wins is not None:
                require(max(wins) < target, "A clinched series must be completed.")

        visiting.remove(series_id)
        resolved[series_id] = tuple(participants)
        return resolved[series_id]

    for series_id in series_map:
        resolve(series_id)

    return team_map, series_map, resolved


def apply_result(data, series_id, wins):
    """Return an edited copy; protect later rounds with recorded activity."""
    _, original_series, original_participants = validate(data)
    if series_id not in original_series:
        raise engine.AdminConsoleError("Unknown series.")

    participants = original_participants[series_id]
    if None in participants:
        raise engine.AdminConsoleError("Both teams must be determined first.")

    updated = copy.deepcopy(data)
    item = next(s for s in updated["series"] if s["id"] == series_id)
    best_of = item.get("best_of", updated.get("best_of", 3))
    target = best_of // 2 + 1

    if (
        not isinstance(wins, list)
        or len(wins) != 2
        or any(type(n) is not int or n < 0 or n > target for n in wins)
        or sum(n == target for n in wins) != 1
    ):
        raise engine.AdminConsoleError(
            f"Exactly one team must have {target} wins; the other must have fewer."
        )

    item["wins"] = wins
    item["winner_id"] = participants[wins.index(target)]
    item["status"] = "completed"

    # Resolve the candidate bracket without old downstream results first.
    probe = copy.deepcopy(updated)
    for other in probe["series"]:
        if other["id"] != series_id:
            other["status"] = "pending"
            other["winner_id"] = None
            other["wins"] = None

    # Use dependency traversal to find every later round.
    descendants = set()
    frontier = {series_id}
    while frontier:
        found = {
            other_id
            for other_id, other in original_series.items()
            if other_id not in descendants
            and any(slot.get("winner_of") in frontier for slot in other["slots"])
        }
        descendants.update(found)
        frontier = found

    old_winner = original_series[series_id].get("winner_id")
    if old_winner != item["winner_id"]:
        for other_id in descendants:
            other = original_series[other_id]
            if (
                other.get("status") != "pending"
                or other.get("wins") is not None
                or other.get("games")
            ):
                raise engine.AdminConsoleError(
                    f"Cannot change this winner: {other_id} already has activity. "
                    "Review and correct later-round records first."
                )

    validate(updated)
    return updated


def _read_json(http, token, repo, snapshot, path):
    raw = engine._read_file(http, token, repo, snapshot, path)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise engine.AdminConsoleError(f"{path} is not valid UTF-8 JSON.") from None


def _json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def render(st, user, config, http, token, repo, branch, snapshot, key, publish):
    """Called only from the existing authorized admin console."""
    engine._assert_authorized(st, user, config)
    st.subheader("🏆 Tournament Manager")
    st.caption(f"Save target: {repo} · {branch}")
    st.warning(
        "Saving updates GitHub. The public page updates only after its "
        "deployment receives the changed JSON files."
    )

    if "qcl_tournament.json" not in snapshot["files"]:
        st.info(
            "This branch does not contain qcl_tournament.json. "
            "Publish the feature branch or merge it before editing results."
        )
        return

    data = _read_json(http, token, repo, snapshot, "qcl_tournament.json")
    teams, series_map, participants = validate(data)

    def label(team_id):
        if team_id is None:
            return "TBD"
        team = teams[team_id]
        seed = team.get("seed")
        return f"#{seed} {team['name']}" if seed is not None else team["name"]

    ready = [
        series_id for series_id, pair in participants.items()
        if None not in pair
    ]
    if not ready:
        st.info("No series has two confirmed participants yet.")
        return

    series_id = st.selectbox(
        "Series",
        ready,
        format_func=lambda sid: (
            f"{sid}: {label(participants[sid][0])} vs. "
            f"{label(participants[sid][1])}"
        ),
        key=f"{key}_series",
    )
    item = series_map[series_id]
    pair = participants[series_id]
    target = item.get("best_of", data.get("best_of", 3)) // 2 + 1
    current = item.get("wins") or [0, 0]

    st.caption(
        f"Current status: {item['status']} · "
        f"First to {target} wins. This editor records completed series only."
    )

    with st.form(f"{key}_{series_id}_result"):
        first = st.number_input(
            f"{label(pair[0])} — series wins",
            min_value=0, max_value=target, value=current[0], step=1,
        )
        second = st.number_input(
            f"{label(pair[1])} — series wins",
            min_value=0, max_value=target, value=current[1], step=1,
        )
        add_news = st.checkbox("Publish a matching news story", value=False)
        confirmed = st.checkbox(
            f"I reviewed this result and authorize saving to {repo} · {branch}."
        )
        save = st.form_submit_button("Save completed series")

    if not save:
        return
    if not confirmed:
        st.error("Confirm the save target and result first.")
        return

    engine._assert_authorized(st, user, config)
    updated = apply_result(data, series_id, [int(first), int(second)])
    updated_item = next(s for s in updated["series"] if s["id"] == series_id)
    uploads = [("qcl_tournament.json", _json_bytes(updated))]

    if add_news:
        news = _read_json(http, token, repo, snapshot, "qcl_news.json")
        if (
            not isinstance(news, dict)
            or not isinstance(news.get("posts"), list)
        ):
            raise engine.AdminConsoleError("Unexpected news structure.")

        winner_id = updated_item["winner_id"]
        index = pair.index(winner_id)
        loser_id = pair[1 - index]
        scores = updated_item["wins"]
        score = f"{scores[index]}–{scores[1 - index]}"
        title = f"{teams[winner_id]['name']} defeats {teams[loser_id]['name']} {score}"
        post_id = f"{data['id']}-{series_id}-result"
        post = {
            "id": post_id,
            "title": title,
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tournament_id": data["id"],
            "series_id": series_id,
            "body": (
                f"**{title}**\n\n"
                f"{data.get('name', 'QCL Tournament')} · Series {series_id}\n\n"
                "This is a recorded series result. "
                "Player statistics are not changed by this announcement."
            ),
        }

        # Replace matching stories rather than duplicating this series result.
        news["posts"] = [
            existing for existing in news["posts"]
            if not (
                isinstance(existing, dict)
                and (
                    existing.get("id") == post_id
                    or (
                        existing.get("tournament_id") == data["id"]
                        and existing.get("series_id") == series_id
                    )
                    or (
                        series_id == "QF1"
                        and existing.get("id")
                        == "above-all-chosen1s-quarterfinal-sweep"
                    )
                )
            )
        ]
        news["posts"].insert(0, post)
        uploads.append(("qcl_news.json", _json_bytes(news)))

    if updated == data and not add_news:
        st.info("This result is already saved. No changes published.")
        return

    manifest = engine.build_upload_manifest(uploads)
    publish(
        st, user, config, http, token, repo, branch,
        snapshot, manifest,
        f"Record tournament result {series_id}",
        key,
        f"Saved {series_id}" + (" and its news story." if add_news else "."),
    )
