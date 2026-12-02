"""Simple roster-connected asset manager for the QCL Streamlit Hub.

Uses qcl_admin_console.py for:
- Owner allowlist and PIN authentication.
- Credential/path validation.
- Repository permission checks.
- Atomic GitHub commits and stale-branch protection.
- Existing advanced file-management tools.

The dashboard supplies its existing load_data function as stats_loader.
No second roster or Google Sheets loader is created.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import warnings
from pathlib import PurePosixPath

import pandas as pd

import qcl_admin_console as engine

DEFAULT_REPO = "jburnett1291-dot/QCL"
IMAGE_EXTENSIONS = engine.IMAGE_EXTENSIONS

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

MAX_IMAGE_PIXELS = 25_000_000


def _rerun(st):
    engine._rerun(st)


def _slug(value):
    """Same squashed-name convention used by the Hub's asset readers."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _short_key(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:14]


def _json_bytes(value):
    return (
        json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")


def _select(st, label, options, key, preferred=None):
    """Keep dependent dropdown values valid when their options change."""
    options = list(options)
    if not options:
        return None

    if st.session_state.get(key) not in options:
        st.session_state[key] = (
            preferred if preferred in options else options[0]
        )

    return st.selectbox(label, options, key=key)


def _gate(st, user, config):
    """Reuse the original owner/PIN state and original authorization check."""
    uid = str((user or {}).get("id") or "")

    if not engine.is_owner_id(
        uid, config("QCL_ADMIN_OWNER_DISCORD_IDS")
    ):
        st.error("This screen is only available to approved league owners.")
        return False

    expected = str(config("QCL_ADMIN_PIN") or "")
    if not re.fullmatch(r"\d{6,12}", expected):
        st.error("Configure a 6–12 digit QCL_ADMIN_PIN in Streamlit secrets.")
        return False

    state = st.session_state
    unlocked = (
        state.get("qcl_admin_user_id") == uid
        and float(state.get("qcl_admin_expires_at", 0) or 0)
        > engine.time_now()
    )

    if not unlocked:
        engine._clear_admin_work(state)
        st.caption("Enter your PIN to unlock league tools for 30 minutes.")

        if (
            float(state.get("qcl_admin_locked_until", 0) or 0)
            > engine.time_now()
        ):
            st.error("Too many incorrect attempts. Please wait and try again.")
            return False

        with st.form("qcl_easy_admin_unlock", clear_on_submit=True):
            provided = st.text_input(
                "Your admin PIN",
                type="password",
                max_chars=12,
            )
            submitted = st.form_submit_button("Unlock")

        if submitted:
            success, message = engine.record_pin_attempt(
                state, uid, provided, expected
            )
            if success:
                _rerun(st)
            state["qcl_admin_pin_message"] = message

        if state.get("qcl_admin_pin_message"):
            st.error(state["qcl_admin_pin_message"])

        return False

    try:
        engine._assert_authorized(st, user, config)
    except engine.AdminConsoleError as exc:
        st.error(str(exc))
        return False

    return True


def _roster(stats_loader):
    """Read the dashboard's already-normalized, already-deduplicated data."""
    if not callable(stats_loader):
        raise engine.AdminConsoleError(
            "Connect this screen to the dashboard's load_data function."
        )

    result = stats_loader()

    if not isinstance(result, dict):
        raise engine.AdminConsoleError(
            "League stats could not be loaded. Try refreshing the roster."
        )

    frame = result.get("df")

    if not isinstance(frame, pd.DataFrame):
        raise engine.AdminConsoleError("The roster data is unavailable.")

    required = {"Type", "Player/Team", "Team Name"}
    if not required.issubset(frame.columns):
        raise engine.AdminConsoleError(
            "The stats feed is missing player or team columns."
        )

    players = frame[
        frame["Type"].astype(str).str.strip().str.casefold().eq("player")
    ].copy()

    players = players.dropna(subset=["Player/Team", "Team Name"])
    players["Player/Team"] = players["Player/Team"].astype(str).str.strip()
    players["Team Name"] = players["Team Name"].astype(str).str.strip()

    players = players[
        players["Player/Team"].ne("")
        & players["Team Name"].ne("")
        & players["Team Name"].ne("0")
    ]

    return players


def _read_metadata(http, token, repo, snapshot):
    return engine._metadata(
        http,
        token,
        repo,
        {"snapshot": snapshot, "staged": {}},
    )


def _card_paths(snapshot):
    return sorted(
        path
        for path in snapshot["files"]
        if path.startswith("cards/")
        and len(PurePosixPath(path).parts) == 2
        and PurePosixPath(path).suffix.lower() in IMAGE_EXTENSIONS
    )


def _metadata_entry(meta, path):
    """Exact stem first; allow only an unambiguous case-only legacy match."""
    stem = PurePosixPath(path).stem

    if stem in meta:
        key = stem
    else:
        matches = [
            key for key in meta
            if str(key).casefold() == stem.casefold()
        ]
        if len(matches) > 1:
            raise engine.AdminConsoleError(
                "This image has ambiguous metadata. Resolve it in Advanced tools."
            )
        key = matches[0] if matches else stem

    value = meta.get(key, {})
    if not isinstance(value, dict):
        raise engine.AdminConsoleError(
            "This card's metadata is not an object. Review it in Advanced tools."
        )

    return key, dict(value)


def _scope_picker(st, players, key):
    """All history is available by default; filters are optional."""
    scoped = players.copy()

    with st.expander("More options: edition and season"):
        if "Game Edition" in scoped.columns:
            editions = sorted(
                {
                    str(value)
                    for value in scoped["Game Edition"].dropna()
                    if str(value).strip()
                },
                key=str.casefold,
            )
            edition = _select(
                st,
                "Game edition",
                ["All editions"] + editions,
                f"{key}_edition",
            )
            if edition != "All editions":
                scoped = scoped[
                    scoped["Game Edition"].astype(str).eq(edition)
                ]

        if "Season" in scoped.columns:
            numbers = pd.to_numeric(scoped["Season"], errors="coerce")
            seasons = sorted(
                {int(value) for value in numbers.dropna() if value > 0},
                reverse=True,
            )
            labels = {
                (
                    f"SPAM Season {number - 100}"
                    if number >= 100 else f"QCL Season {number}"
                ): number
                for number in seasons
            }
            season = _select(
                st,
                "Season",
                ["All seasons"] + list(labels),
                f"{key}_season",
            )
            if season != "All seasons":
                scoped = scoped[numbers.eq(labels[season])]

    return scoped


def _target_picker(st, scoped, saved, key, team_only=False):
    """Dropdown-only attachment. Historical metadata can be kept explicitly."""
    saved_team = str(saved.get("team") or "").strip()
    saved_player = str(saved.get("player") or "").strip()

    teams = sorted(
        set(scoped["Team Name"].tolist()),
        key=str.casefold,
    )

    # Do not silently detach historical cards absent from the current filter.
    if saved_team and saved_team not in teams:
        teams.append(saved_team)
        st.warning(
            f"Saved team “{saved_team}” is not in this roster filter. "
            "You can keep it or select a team from the sheet."
        )

    team = _select(
        st,
        "① Pick the team",
        ["Choose a team…"] + teams,
        f"{key}_team",
        preferred=saved_team,
    )

    if not team or team == "Choose a team…":
        st.info("Pick a team to continue.")
        return None, None, scoped.iloc[0:0]

    team_rows = scoped[scoped["Team Name"].eq(team)]

    if team_only:
        return team, None, team_rows

    names = sorted(
        set(team_rows["Player/Team"].tolist()),
        key=str.casefold,
    )

    if team == saved_team and saved_player and saved_player not in names:
        names.append(saved_player)
        st.warning(
            f"Saved player “{saved_player}” is not in this team's "
            "filtered sheet rows. Keeping it preserves the historical attachment."
        )

    player = _select(
        st,
        "② Pick the player",
        ["Choose a player…"] + names,
        f"{key}_player_{_short_key(team)}",
        preferred=saved_player if team == saved_team else None,
    )

    if not player or player == "Choose a player…":
        st.info("Pick a player to continue.")
        return team, None, team_rows.iloc[0:0]

    rows = team_rows[team_rows["Player/Team"].eq(player)]
    return team, player, rows


def _stat_summary(rows):
    if rows.empty:
        return ""

    labels = [
        ("PTS", "PPG"),
        ("REB", "RPG"),
        ("AST", "APG"),
        ("STL", "SPG"),
        ("BLK", "BPG"),
        ("3PM", "3PM/G"),
    ]
    output = []

    for column, label in labels:
        if column not in rows.columns:
            continue
        values = pd.to_numeric(rows[column], errors="coerce").dropna()
        if not values.empty:
            output.append(f"{values.mean():.1f} {label}")

    return " • ".join(output)


def _validate_image(content):
    """Verify actual bytes, not just the uploaded filename."""
    engine._validate_content("cards/validation.png", content)

    try:
        from PIL import Image

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(io.BytesIO(content)) as image:
                detected = image.format
                if detected not in {"PNG", "JPEG", "WEBP", "GIF"}:
                    raise ValueError("Unsupported image format")
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError("Image dimensions are too large")
                image.verify()

    except Exception:
        raise engine.AdminConsoleError(
            "Choose a valid PNG, JPEG, WebP, or GIF under 10 MB "
            "and 25 million pixels."
        ) from None

    return {
        "PNG": ".png",
        "JPEG": ".jpg",
        "WEBP": ".webp",
        "GIF": ".gif",
    }[detected]


def _as_png(content):
    """Photos/logos use a consistent extension; first frame for animated input."""
    _validate_image(content)

    try:
        from PIL import Image

        with Image.open(io.BytesIO(content)) as image:
            image.seek(0)
            image = image.convert("RGBA")
            image.thumbnail((2048, 2048))
            output = io.BytesIO()
            image.save(output, format="PNG")
            result = output.getvalue()

    except Exception:
        raise engine.AdminConsoleError(
            "This image could not be prepared for the Hub."
        ) from None

    return engine._validate_content("headshots/validation.png", result)


def _matching_assets(snapshot, folder, identity):
    want = _slug(identity)
    return sorted(
        path
        for path in snapshot["files"]
        if path.startswith(folder + "/")
        and len(PurePosixPath(path).parts) == 2
        and PurePosixPath(path).suffix.lower() in IMAGE_EXTENSIONS
        and _slug(PurePosixPath(path).stem) == want
    )


def _check_slug_collision(players, identity, column):
    want = _slug(identity)
    matches = {
        str(value)
        for value in players[column].dropna()
        if _slug(value) == want
    }

    if len(matches) > 1:
        raise engine.AdminConsoleError(
            "Two sheet names resolve to the same photo/logo filename. "
            "Use Advanced tools and review the identity mapping first."
        )


def _publish(st, user, config, http, token, repo, branch,
             snapshot, changes, message, key, success_message):
    """One action, one commit. Existing engine checks the branch twice."""
    engine._assert_authorized(st, user, config)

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

    st.session_state[f"{key}_notice"] = {
        "message": success_message,
        "url": result["url"],
    }
    st.session_state.pop(f"{key}_snapshot", None)

    # Public GitHub-backed readers should fetch fresh metadata/art listings.
    # Local checkout readers still need deployment synchronization.
    st.cache_data.clear()
    _rerun(st)


def _render_card(st, user, config, http, token, repo, branch,
                 snapshot, players, key, edit):
    meta = _read_metadata(http, token, repo, snapshot)
    old_path = ""
    old_meta_key = ""
    saved = {}

    if edit:
        paths = _card_paths(snapshot)
        if not paths:
            st.info("No existing card pictures were found. Choose Add card.")
            return

        def label(path):
            _, info = _metadata_entry(meta, path)
            player = str(info.get("player") or "Not attached")
            award = str(info.get("award") or "Player card")
            return f"{player} · {award} · {PurePosixPath(path).name}"

        old_path = st.selectbox(
            "Choose an existing picture",
            paths,
            format_func=label,
            key=f"{key}_existing",
        )
        old_meta_key, saved = _metadata_entry(meta, old_path)

    item_key = f"{key}_{_short_key(old_path or 'new-card')}"
    scoped = _scope_picker(st, players, item_key)
    team, player, rows = _target_picker(
        st, scoped, saved, item_key
    )

    if not team or not player:
        return

    # Target-dependent keys prevent another player's draft text carrying over.
    form_key = f"{item_key}_{_short_key((team, player))}"

    left, right = st.columns([1, 2])

    with left:
        st.markdown("### ③ Add the picture")
        upload = st.file_uploader(
            "Choose a card picture",
            type=["png", "jpg", "jpeg", "webp", "gif"],
            key=f"{form_key}_art",
            help=(
                "Optional when attaching or editing an existing card."
                if edit else "Upload the picture you want to attach."
            ),
        )

        if upload is not None:
            _validate_image(upload.getvalue())
            st.image(upload.getvalue(), width=260)
        elif old_path:
            st.image(
                engine._read_file(
                    http, token, repo, snapshot, old_path
                ),
                width=260,
            )
        else:
            st.info("Your picture preview will appear here.")

    with right:
        st.markdown("### Card details")
        st.info(f"Attached to: {player} · {team}")

        saved_award = str(saved.get("award") or "")
        extra_awards = {
            str(value.get("award")).strip()
            for value in meta.values()
            if isinstance(value, dict) and value.get("award")
        }
        award_options = list(dict.fromkeys(
            AWARDS + sorted(extra_awards, key=str.casefold)
            + ([saved_award] if saved_award else [])
        ))
        custom_label = "Other award…"

        award = _select(
            st,
            "Choose an award",
            award_options + [custom_label],
            f"{form_key}_award",
            preferred=saved_award or "Player Card",
        )
        if award == custom_label:
            award = st.text_input(
                "Award name",
                max_chars=100,
                key=f"{form_key}_custom_award",
            ).strip()

        suggested = _stat_summary(rows)

        with st.expander("Optional: stats, description, and highlights"):
            if not rows.empty:
                st.caption(
                    f"Suggested averages use {len(rows)} player-game rows "
                    "for this team in the selected filters."
                )
                if suggested:
                    st.caption("Sheet suggestion: " + suggested)
            else:
                st.caption(
                    "No matching sheet rows in this filter. "
                    "Existing written stats are preserved."
                )

            stats = st.text_input(
                "Stats shown on the card",
                value=str(saved.get("stats") or suggested),
                max_chars=1000,
                key=f"{form_key}_stats",
            )
            blurb = st.text_area(
                "Short description",
                value=str(saved.get("blurb") or ""),
                max_chars=4000,
                key=f"{form_key}_blurb",
            )
            highlights_value = saved.get("highlights", [])
            highlights = st.text_area(
                "Highlights: one per line",
                value=(
                    "\n".join(str(item) for item in highlights_value)
                    if isinstance(highlights_value, list) else ""
                ),
                max_chars=6000,
                key=f"{form_key}_highlights",
            )

    if edit and old_meta_key != PurePosixPath(old_path).stem:
        st.caption(
            "Saving will align this card's metadata key with the image's "
            "exact filename casing."
        )

    st.caption(
        "Save writes to GitHub immediately. It does not change the stat sheet "
        "or mint a collectible."
    )

    if not st.button(
        f"Save card for {player}",
        type="primary",
        disabled=(not award or (not edit and upload is None)),
        use_container_width=True,
        key=f"{form_key}_save",
    ):
        return

    changes = []
    path = old_path

    if upload is not None:
        content = upload.getvalue()
        extension = _validate_image(content)

        if old_path:
            actual_suffix = PurePosixPath(old_path).suffix.lower()
            compatible = (
                actual_suffix == extension
                or {actual_suffix, extension}.issubset({".jpg", ".jpeg"})
            )
            if not compatible:
                raise engine.AdminConsoleError(
                    "Replacement artwork must use the same image format as "
                    "the existing card. Alternatively, add it as a new card."
                )
        else:
            safe_player = _slug(player)
            if not safe_player:
                raise engine.AdminConsoleError(
                    "This player name needs a manual filename in Advanced tools."
                )

            # Content + identity gives a repeatable, automatic filename.
            identity = f"{player}|{team}|{award}|".encode("utf-8")
            suffix = hashlib.sha256(identity + content).hexdigest()[:16]
            path = f"cards/{safe_player[:60]}_{suffix}{extension}"

            if path in snapshot["files"] or PurePosixPath(path).stem in meta:
                raise engine.AdminConsoleError(
                    "This picture/card already exists. "
                    "Choose Attach / edit card to update it."
                )

        changes.append({
            "path": path,
            "action": "write",
            "content": content,
        })

    stem = PurePosixPath(path).stem

    if edit and old_meta_key != stem:
        # Never move a metadata key that still belongs to another exact stem.
        other_images = [
            item for item in _card_paths(snapshot)
            if item != path and PurePosixPath(item).stem == old_meta_key
        ]
        if other_images:
            raise engine.AdminConsoleError(
                "Another picture uses the old metadata key. "
                "Resolve this in Advanced tools before saving."
            )
        meta.pop(old_meta_key, None)

    updated = dict(saved)
    updated.update({
        "player": player,
        "team": team,
        "award": award,
        "stats": stats.strip(),
        "blurb": blurb.strip(),
        "highlights": [
            line.strip()
            for line in highlights.splitlines()
            if line.strip()
        ],
    })

    # Preserve all existing fields, including legacy null seasons.
    # For a new card, record season/edition only if the selected rows are unique.
    if not edit and not rows.empty:
        if "Season" in rows.columns:
            seasons = pd.to_numeric(
                rows["Season"], errors="coerce"
            ).dropna().unique()
            if len(seasons) == 1:
                updated["season"] = int(seasons[0])

        if "Game Edition" in rows.columns:
            editions = rows["Game Edition"].dropna().astype(str).unique()
            if len(editions) == 1:
                updated["game_edition"] = editions[0]

    meta[stem] = updated
    changes.append({
        "path": "cards/meta.json",
        "action": "write",
        "content": _json_bytes(meta),
    })

    _publish(
        st, user, config, http, token, repo, branch,
        snapshot, changes,
        f"Attach player card: {player}",
        key,
        f"Card saved and attached to {player} · {team}.",
    )


def _render_photo_or_logo(st, user, config, http, token, repo, branch,
                          snapshot, players, key, logo):
    scoped = _scope_picker(st, players, key)
    team, player, _ = _target_picker(
        st, scoped, {}, key, team_only=logo
    )

    if not team or (not logo and not player):
        return

    identity = team if logo else player
    folder = "logos" if logo else "headshots"
    column = "Team Name" if logo else "Player/Team"

    _check_slug_collision(players, identity, column)

    slug = _slug(identity)
    if not slug:
        raise engine.AdminConsoleError(
            "This name needs a manual asset mapping in Advanced tools."
        )

    existing = _matching_assets(snapshot, folder, identity)

    if existing:
        st.caption("Current picture")
        st.image(
            engine._read_file(
                http, token, repo, snapshot, existing[0]
            ),
            width=180,
        )

    upload = st.file_uploader(
        "③ Choose the picture",
        type=["png", "jpg", "jpeg", "webp", "gif"],
        key=f"{key}_picture_{_short_key(identity)}",
    )

    if upload is None:
        return

    content = _as_png(upload.getvalue())
    st.image(content, width=240)
    st.info(f"This picture belongs to: {identity}")
    st.caption(
        "Saved as a PNG, up to 2048 pixels per side. "
        "Animated images use their first frame."
    )

    approved = True
    if existing:
        approved = st.checkbox(
            f"Replace the current picture for {identity}",
            key=f"{key}_replace_{_short_key(identity)}",
        )
        st.caption(
            "Older matching image files are removed in the same commit "
            "so the Hub does not pick the wrong picture."
        )

    if logo:
        st.caption(
            "A registered team's branding logo URL takes priority in parts "
            "of your current dashboard. Updating logos/ does not replace "
            "that separate branding URL."
        )
    else:
        st.caption(
            "Player photos appear where the Hub uses headshots. "
            "Existing custom card artwork still takes priority on card fronts."
        )

    if st.button(
        f"Save {'logo' if logo else 'photo'} for {identity}",
        type="primary",
        disabled=not approved,
        use_container_width=True,
        key=f"{key}_save_{_short_key(identity)}",
    ):
        path = f"{folder}/{slug}.png"
        changes = [
            {"path": old, "action": "delete"}
            for old in existing if old != path
        ]
        changes.append({
            "path": path,
            "action": "write",
            "content": content,
        })

        _publish(
            st, user, config, http, token, repo, branch,
            snapshot, changes,
            f"Update {'logo' if logo else 'photo'}: {identity}",
            key,
            f"{'Logo' if logo else 'Photo'} saved for {identity}.",
        )


def render_admin_console(st, user, config, http, stats_loader=None):
    st.title("🏀 League Admin")
    st.caption("Pick who it belongs to. Add a picture. Save.")

    if not _gate(st, user, config):
        return

    if st.button("🔒 Lock", key="qcl_easy_admin_lock"):
        engine._clear_admin_work(st.session_state)
        st.session_state.pop("qcl_admin_user_id", None)
        st.session_state.pop("qcl_admin_expires_at", None)
        _rerun(st)

    action = st.radio(
        "What do you want to do?",
        [
            "🃏 Add card",
            "🔗 Attach / edit card",
            "📸 Player photo",
            "🛡️ Team logo",
            "🏆 Tournament Manager",
            "⚙️ Advanced tools",
        ],
        key="qcl_admin_ui_easy_action",
    )

    if action == "⚙️ Advanced tools":
        engine.render_admin_console(st, user, config, http)
        return

    repo = str(
        config("QCL_ADMIN_DATA_REPO") or DEFAULT_REPO
    ).strip()
    branch = str(
        config("QCL_ADMIN_DATA_BRANCH") or "main"
    ).strip()
    token = str(config("QCL_ADMIN_GITHUB_TOKEN") or "").strip()

    context = (
        f"{(user or {}).get('id')}|{repo}|{branch}|"
        f"{st.session_state.get('qcl_admin_expires_at')}"
    )
    key = f"qcl_admin_ui_easy_{_short_key(context)}"

    notice = st.session_state.get(f"{key}_notice")
    if isinstance(notice, dict):
        st.success(notice["message"])
        st.markdown(f"[View saved change on GitHub]({notice['url']})")
        st.caption(
            "GitHub is saved. Local-file pages update when the deployed "
            "app receives the new repository files."
        )
        if st.button("Dismiss", key=f"{key}_dismiss"):
            st.session_state.pop(f"{key}_notice", None)
            _rerun(st)

    try:
        engine._assert_authorized(st, user, config)
        repo = engine._validate_repo_name(repo)
        branch = engine._validate_branch(branch)

        # The simple manager must not silently publish to a different repo.
        if repo.casefold() != DEFAULT_REPO.casefold():
            st.error(
                "Simple asset tools are configured for jburnett1291-dot/QCL. "
                "Use Advanced tools for a different repository."
            )
            return

        st.caption(f"Saving to {repo} · {branch}")

        if branch != "main":
            st.warning(
                "This is not main. Saved changes will not appear in readers "
                "that are hardcoded to main until merged or reconfigured."
            )

        if st.button("↻ Refresh roster and pictures", key=f"{key}_refresh"):
            clear = getattr(stats_loader, "clear", None)
            if callable(clear):
                clear()
            st.session_state.pop(f"{key}_snapshot", None)
            _rerun(st)

        snapshot_key = f"{key}_snapshot"
        snapshot = st.session_state.get(snapshot_key)

        if snapshot is None:
            with st.spinner("Opening your QCL pictures…"):
                snapshot = engine._snapshot(
                    http, token, repo, branch, require_private=False
                )
            st.session_state[snapshot_key] = snapshot

        if action == "🏆 Tournament Manager":
            from qcl_tournament_admin import render as render_tournament_admin

            render_tournament_admin(
                st=st,
                user=user,
                config=config,
                http=http,
                token=token,
                repo=repo,
                branch=branch,
                snapshot=snapshot,
                key=key,
                publish=_publish,
            )
            return

        players = _roster(stats_loader)

        if players.empty:
            st.info(
                "No sheet players are available yet. "
                "Advanced tools remain available."
            )
            return

        st.caption(
            f"{players['Team Name'].nunique()} teams · "
            f"{players['Player/Team'].nunique()} player names · "
            "repeated game appearances are removed from the dropdowns"
        )

        action_key = f"{key}_{_short_key(action)}"

        if action in {"🃏 Add card", "🔗 Attach / edit card"}:
            _render_card(
                st, user, config, http, token, repo, branch,
                snapshot, players,
                action_key,
                edit=action == "🔗 Attach / edit card",
            )
        else:
            _render_photo_or_logo(
                st, user, config, http, token, repo, branch,
                snapshot, players,
                action_key,
                logo=action == "🛡️ Team logo",
            )

        # Publishing helpers use action_key for their result notices.
        action_notice = st.session_state.pop(
            f"{action_key}_notice", None
        )
        if action_notice:
            st.session_state[f"{key}_notice"] = action_notice
            _rerun(st)

    except engine.AdminConsoleError as exc:
        st.error(str(exc))
        st.caption(
            "If the branch changed, use Refresh roster and pictures, "
            "then review and save again."
        )
    except Exception as exc:
        st.error(
            f"This operation could not finish ({type(exc).__name__}). "
            "No credentials were displayed. If saving had started, "
            "check GitHub history before retrying."
        )
