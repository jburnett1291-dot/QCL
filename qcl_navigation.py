"""
QCL interactive navigation.

Clickable section tiles and page buttons replace dropdown/radio navigation.

Keeps qcl_nav compatible with app.py, the router, and existing page shortcuts.
Permission-based visibility still comes from the VIEWS list supplied by app.py.
"""

import streamlit as st


PAGE_GROUPS = {
    "🏀 League": (
        "🏆 Tournament Central",
        "📰 News & Updates",
        "📱 Mobile Hub",
        "🏠 League Home & Awards",
        "🛡️ League Teams",
        "🏢 Franchise Hub",
        "🏆 Power Rankings & SOS",
        "🏆 Playoffs",
        "🧢 Draft Room",
    ),
    "👥 Players": (
        "🔦 Player Spotlight",
        "🗃️ Full Player Database",
        "🌌 Player Galaxy",
        "⚔️ Head-to-Head Radar",
        "🥊 Rivalry Corner",
        "📖 Record Book & Milestones",
        "🏦 The Vault",
    ),
    "🧰 Tools": (
        "🔮 Oracle Predictor",
        "🧪 Lineup Lab",
        "🔬 Advanced Analytics Lab",
    ),
    "🎬 Film": (
        "Film Terminal",
    ),
    "🎴 QTCG": (
        "🎮 QTCG Desk",
        "🗂 My QTCG Binder",
        "🎁 Open Packs",
        "📈 Card Market",
        "🎴 Qwiks TCG",
        "🏅 Awards & Rewards",
    ),
    "👤 My Account": (
        "👤 My Profile",
        "📝 Register",
        "🃏 Player Cards",
        "💬 Discord",
        "🏢 GM Desk",
        "👥 Players Desk",
    ),
    "🔐 League Management": (
        "Commissioner Desk",
        "🔐 Admin Console",
    ),
}


GROUP_DESCRIPTIONS = {
    "🏀 League": "The league. Your next destination.",
    "👥 Players": "Scout the talent. Compare the numbers.",
    "🧰 Tools": "Build a lineup. Test a matchup.",
    "🎬 Film": "Step into the Film Terminal.",
    "🎴 QTCG": "Your cards. Your packs. Your collection.",
    "👤 My Account": "Your identity and league connections.",
    "🔐 League Management": "Commissioner and owner controls.",
    "📂 Other": "More from the QCL Hub.",
}


# Shorter labels are presentation-only.
# The original page names remain unchanged in qcl_nav.
PAGE_LABELS = {
    "🏆 Tournament Central": "🏆 Tournament Central",
    "📰 News & Updates": "📰 News & Updates",
    "📱 Mobile Hub": "📱 Mobile Hub",
    "🏠 League Home & Awards": "🏠 League Central",
    "🛡️ League Teams": "🛡️ League Teams",
    "🏢 Franchise Hub": "🏢 Franchise Hub",
    "🏆 Power Rankings & SOS": "📊 Power Rankings",
    "🏆 Playoffs": "🏆 Playoff Central",
    "🧢 Draft Room": "🧢 Draft Room",
    "🔦 Player Spotlight": "🔦 Player Spotlight",
    "🗃️ Full Player Database": "🗃️ Player Database",
    "🌌 Player Galaxy": "🌌 Player Galaxy",
    "⚔️ Head-to-Head Radar": "⚔️ Head-to-Head",
    "🥊 Rivalry Corner": "🥊 Rivalries",
    "📖 Record Book & Milestones": "📖 Records & Milestones",
    "🏦 The Vault": "🏦 The Vault",
    "🔮 Oracle Predictor": "🔮 Oracle Predictor",
    "🧪 Lineup Lab": "🧪 Lineup Lab",
    "🔬 Advanced Analytics Lab": "🔬 Analytics Lab",
    "Film Terminal": "🎬 Film Terminal",
    "🎮 QTCG Desk": "🎮 QTCG Desk",
    "🗂 My QTCG Binder": "🗂 My Binder",
    "🎁 Open Packs": "🎁 Open Packs",
    "📈 Card Market": "📈 Card Market",
    "🎴 Qwiks TCG": "🎴 Fantasy Lineups",
    "🏅 Awards & Rewards": "🏅 Awards & Rewards",
    "👤 My Profile": "👤 My Profile",
    "📝 Register": "📝 Register",
    "🃏 Player Cards": "🃏 Player Cards",
    "💬 Discord": "💬 Discord",
    "🏢 GM Desk": "🏢 GM Desk",
    "👥 Players Desk": "👥 Players Desk",
    "Commissioner Desk": "📋 Commissioner Desk",
    "🔐 Admin Console": "🔐 Admin Console",
}


def _available_groups(views):
    """Keep only pages app.py makes available to this viewer."""
    available = set(views)
    groups = {}
    assigned = set()

    for group, pages in PAGE_GROUPS.items():
        visible = [page for page in pages if page in available]

        if visible:
            groups[group] = visible
            assigned.update(visible)

    remaining = [page for page in views if page not in assigned]

    if remaining:
        groups["📂 Other"] = remaining

    return groups


def _group_for_page(page, groups):
    for group, pages in groups.items():
        if page in pages:
            return group
    return None


def _open_section(group):
    """Explore a section without changing the currently displayed page."""
    st.session_state["_qcl_click_section"] = group


def _show_menu():
    st.session_state["_qcl_click_section"] = None


def _open_page(page, group):
    """Widget callbacks execute before app.py starts its next render."""
    st.session_state["qcl_nav"] = page
    st.session_state["_qcl_click_section"] = group
    st.session_state["_qcl_click_last_page"] = page


def render_navigation(views):
    """
    Render clickable navigation and return the selected original page name.

    No radio widget owns qcl_nav, so existing page shortcuts can continue
    setting it directly.
    """
    views = list(dict.fromkeys(views))

    if not views:
        raise ValueError("QCL navigation requires at least one available page.")

    groups = _available_groups(views)
    selected_page = st.session_state.get("qcl_nav")

    if selected_page not in views:
        selected_page = views[0]
        st.session_state["qcl_nav"] = selected_page

    current_group = _group_for_page(selected_page, groups)

    if "_qcl_click_section" not in st.session_state:
        # First visit starts with the section launcher.
        st.session_state["_qcl_click_section"] = None

    last_page = st.session_state.get("_qcl_click_last_page")

    # A shortcut elsewhere in the Hub changed the page.
    # Reveal that page's section automatically.
    if last_page is not None and last_page != selected_page:
        st.session_state["_qcl_click_section"] = current_group

    section = st.session_state.get("_qcl_click_section")

    # Permission or availability changes must not leave stale menu entries.
    if section not in groups:
        section = None
        st.session_state["_qcl_click_section"] = None

    with st.sidebar:
        st.caption("QSPN / LEAGUE CONTROL")
        st.markdown("## 🏀 QCL HUB")

        if section is None:
            st.caption("PICK YOUR NEXT MOVE")
            st.write("")

            group_names = list(groups)

            # Two-column section launcher.
            for index in range(0, len(group_names), 2):
                columns = st.columns(2)

                for offset, column in enumerate(columns):
                    position = index + offset

                    if position >= len(group_names):
                        continue

                    group = group_names[position]

                    with column:
                        st.button(
                            group,
                            key=f"qcl_click_group_{position}",
                            use_container_width=True,
                            type=(
                                "primary"
                                if group == current_group
                                else "secondary"
                            ),
                            help=GROUP_DESCRIPTIONS.get(group, ""),
                            on_click=_open_section,
                            args=(group,),
                        )

            st.write("")
            st.caption("NOW OPEN")
            st.write(PAGE_LABELS.get(selected_page, selected_page))

            if current_group:
                st.button(
                    "↗ Show current section",
                    key="qcl_click_current_section",
                    use_container_width=True,
                    on_click=_open_section,
                    args=(current_group,),
                )

        else:
            st.button(
                "← Back to menu",
                key="qcl_click_back",
                use_container_width=True,
                on_click=_show_menu,
            )

            st.markdown(f"### {section}")
            st.caption(GROUP_DESCRIPTIONS.get(section, ""))
            st.write("")

            for index, page in enumerate(groups[section]):
                active = page == selected_page
                label = PAGE_LABELS.get(page, page)

                if active:
                    label = f"{label}  •"

                st.button(
                    label,
                    key=f"qcl_click_page_{section}_{index}",
                    use_container_width=True,
                    type="primary" if active else "secondary",
                    help="Currently open" if active else f"Open {label}",
                    on_click=_open_page,
                    args=(page, section),
                )

            st.write("")
            st.caption(
                "Highlighted = currently open. "
                "Back to menu lets you explore another section."
            )

    st.session_state["_qcl_click_last_page"] = selected_page

    return selected_page
