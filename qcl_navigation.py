"""
QCL grouped navigation.

Uses the existing VIEWS list as the list of available pages.
Permission-gated pages are displayed only when app.py includes them
in VIEWS. Authorization remains the responsibility of each page/router.
"""

import streamlit as st


PAGE_GROUPS = {
    "🏀 League": (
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
    "🏀 League": "News, teams, standings, and postseason.",
    "👥 Players": "Player profiles, comparisons, and league records.",
    "🧰 Tools": "Build lineups and explore matchup projections.",
    "🎬 Film": "Upload and review game footage.",
    "🎴 QTCG": "Your collection, packs, and fantasy tools.",
    "👤 My Account": "Your profile, registration, and member access.",
    "🔐 League Management": "Authorized commissioner and owner tools.",
    "📂 Other": "Additional Hub pages.",
}


def _available_groups(views):
    """Filter groups using app.py's existing available-page list."""
    available = set(views)
    grouped = {}
    assigned = set()

    for group, pages in PAGE_GROUPS.items():
        visible = [page for page in pages if page in available]

        if visible:
            grouped[group] = visible
            assigned.update(visible)

    # Future pages remain reachable even before being assigned a group.
    remaining = [page for page in views if page not in assigned]

    if remaining:
        grouped["📂 Other"] = remaining

    return grouped


def _select_first_page_in_group(groups):
    """Runs before the next render when the section selector changes."""
    selected_group = st.session_state.get("qcl_nav_group")
    pages = groups.get(selected_group, [])

    if pages:
        st.session_state["qcl_nav"] = pages[0]


def render_navigation(views):
    """
    Render grouped navigation and return the selected existing page name.

    Preserves qcl_nav so router buttons and other page shortcuts can continue
    selecting pages. A shortcut to another section automatically switches
    the section selector on the next run.
    """
    views = list(dict.fromkeys(views))

    if not views:
        raise ValueError("QCL navigation requires at least one available page.")

    groups = _available_groups(views)
    group_names = list(groups)

    selected_page = st.session_state.get("qcl_nav")

    if selected_page not in views:
        selected_page = views[0]
        st.session_state["qcl_nav"] = selected_page

    selected_group = next(
        group
        for group, pages in groups.items()
        if selected_page in pages
    )

    # Synchronize before creating widgets. This also handles navigation
    # initiated by Mobile Hub or other page shortcuts.
    if st.session_state.get("qcl_nav_group") != selected_group:
        st.session_state["qcl_nav_group"] = selected_group

    with st.sidebar:
        st.markdown("### 🏀 QCL League Hub")
        st.caption("QSPN Analytics · Ball or Mute")

        st.selectbox(
            "Section",
            group_names,
            key="qcl_nav_group",
            on_change=_select_first_page_in_group,
            args=(groups,),
        )

        active_group = st.session_state["qcl_nav_group"]
        pages = groups[active_group]

        st.caption(GROUP_DESCRIPTIONS.get(active_group, ""))

        selected_page = st.radio(
            "Pages",
            pages,
            key="qcl_nav",
            label_visibility="collapsed",
        )

    return selected_page
