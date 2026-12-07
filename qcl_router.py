"""
QCL page router
==============

Centralizes routes that do not require the analytics pipeline.

Existing renderers remain in qcl_hub.py.
The Film renderer remains in qcl_film.py.

Phases:
    before_stats:
        Mobile Hub, News, Registration, member desks,
        Commissioner Desk, Binder, QTCG Desk, Film,
        Profile, Open Packs, Player Cards, and Discord.

    after_loader:
        Admin Console, after load_data has been defined
        but before the normal statistics load runs.

The router stops Streamlit execution after handling a page.
Unknown pages fall through to the existing analytics code.
"""

from dataclasses import dataclass
from importlib import import_module
from typing import Any, Mapping, Optional

import streamlit as st


@dataclass(frozen=True)
class Route:
    phase: str
    renderer: str
    access: str = "public"
    argument: str = "none"
    module: Optional[str] = None


ROUTES = {
    "🏆 Tournament Central": Route(
        phase="before_stats",
        renderer="render",
        module="qcl_experience",
    ),
    "📱 Mobile Hub": Route(
        phase="before_stats",
        renderer="_render_mobile_hub",
    ),
    "📰 News & Updates": Route(
        phase="after_loader",
        renderer="_render_news",
    ),
    "📝 Register": Route(
        phase="before_stats",
        renderer="_render_registration",
    ),
    "🏢 GM Desk": Route(
        phase="before_stats",
        renderer="_gm_desk",
        access="gm",
        argument="access",
    ),
    "👥 Players Desk": Route(
        phase="before_stats",
        renderer="_gm_desk",
        access="player",
        argument="access",
    ),
    "Commissioner Desk": Route(
        phase="before_stats",
        renderer="_render_commissioner_desk",
        access="commissioner",
        argument="user",
    ),
    "🗂 My QTCG Binder": Route(
        phase="before_stats",
        renderer="render_qtcg_binder",
        argument="user",
    ),
    "🎮 QTCG Desk": Route(
        phase="before_stats",
        renderer="render_qtcg_desk",
        argument="user",
    ),
    "Film Terminal": Route(
        phase="before_stats",
        renderer="render",
        module="qcl_film",
    ),
    "👤 My Profile": Route(
        phase="before_stats",
        renderer="render_profile_page",
        argument="user",
    ),
    "🎁 Open Packs": Route(
        phase="before_stats",
        renderer="render_open_pack",
        argument="user",
    ),
    "🃏 Player Cards": Route(
        phase="before_stats",
        renderer="render_merged_cards_v2",
    ),
    "💬 Discord": Route(
        phase="before_stats",
        renderer="render_discord_page",
    ),
    "🔐 Admin Console": Route(
        phase="after_loader",
        renderer="_render_admin_console",
        access="owner",
        argument="admin",
    ),
}


MOBILE_LINKS = (
    "🏆 Tournament Central",
    "📰 News & Updates",
    "📝 Register",
    "Film Terminal",
    "👤 My Profile",
    "🏠 League Home & Awards",
    "🛡️ League Teams",
    "🗃️ Full Player Database",
    "🎮 QTCG Desk",
    "🧢 Draft Room",
    "🗂 My QTCG Binder",
    "🎁 Open Packs",
    "🃏 Player Cards",
    "💬 Discord",
)


def _required(namespace: Mapping[str, Any], name: str):
    """Resolve an existing Hub dependency with a clear setup error."""
    value = namespace.get(name)

    if not callable(value):
        raise RuntimeError(
            f"QCL router needs '{name}' to be defined before dispatch. "
            "Check the router integration point in qcl_hub.py."
        )

    return value


def _open_page(page: str):
    """Widget callback: update navigation before the next script run."""
    st.session_state["qcl_nav"] = page


def _button(page: str, key: str):
    st.button(
        page,
        key=key,
        on_click=_open_page,
        args=(page,),
        use_container_width=True,
    )


def _render_mobile_hub(
    namespace: Mapping[str, Any],
    access: Mapping[str, Any],
):
    st.title("📱 QCL Mobile Hub")
    st.caption(
        "Choose a page. News, registration, member desks, "
        "QTCG collection pages, Profile, Open Packs, Player Cards, "
        "Discord, and Film open without loading league statistics."
    )

    available = set(namespace.get("VIEWS", ()))

    for index, page in enumerate(MOBILE_LINKS):
        if page in available:
            _button(page, key=f"router_mobile_{index}")

    role = access.get("role")

    if role == "gm" and "🏢 GM Desk" in available:
        _button("🏢 GM Desk", key="router_mobile_gm")

    elif role == "player" and "👥 Players Desk" in available:
        _button("👥 Players Desk", key="router_mobile_player")

    if namespace.get("_commissioner_access"):
        if "Commissioner Desk" in available:
            _button(
                "Commissioner Desk",
                key="router_mobile_commissioner",
            )

    if "🔐 Admin Console" in available:
        _button(
            "🔐 Admin Console",
            key="router_mobile_admin",
        )


def _allowed(
    route: Route,
    namespace: Mapping[str, Any],
    user,
    access: Mapping[str, Any],
):
    """Check access again at dispatch, not just in navigation."""
    if route.access == "public":
        return True

    if route.access == "gm":
        return access.get("role") == "gm"

    if route.access == "player":
        return access.get("role") in {"gm", "player"}

    if route.access == "commissioner":
        # This value comes from the Hub's server-side status lookup.
        # The Commissioner renderer also uses Railway authorization.
        return bool(namespace.get("_commissioner_access"))

    if route.access == "owner":
        owner_check = _required(namespace, "_qcl_admin_owner_id")
        config = _required(namespace, "_cfg")

        return bool(
            owner_check(
                (user or {}).get("id"),
                config("QCL_ADMIN_OWNER_DISCORD_IDS", ""),
            )
        )

    return False


def dispatch(
    view_mode: str,
    namespace: Mapping[str, Any],
    phase: str = "before_stats",
):
    """
    Render a matching route and stop execution.

    Returns False when this phase does not own the selected page,
    allowing the existing statistics pipeline to continue.

    Pass globals() from qcl_hub.py as namespace. It stays server-side;
    it is never serialized or sent to the browser.
    """
    if phase not in {"before_stats", "after_loader"}:
        raise ValueError(f"Unknown QCL routing phase: {phase}")

    route = ROUTES.get(view_mode)

    if route is None or route.phase != phase:
        return False

    try:
        current_user = _required(namespace, "current_user")
        user = current_user()

        # Only consult registration access when a route needs it.
        access = {"role": "guest", "team_records": []}

        if view_mode == "📱 Mobile Hub" or route.argument == "access":
            access = _required(namespace, "_access")(user)

        if not _allowed(route, namespace, user, access):
            st.error(
                "This page is not available to your account. "
                "Sign in with an approved Discord account."
            )

        elif view_mode == "📱 Mobile Hub":
            _render_mobile_hub(namespace, access)

        else:
            if view_mode == "📰 News & Updates":
                _button(
                    "📱 Mobile Hub",
                    key="router_news_mobile",
                )

            if route.module:
                module = import_module(route.module)
                renderer = getattr(module, route.renderer, None)

                if not callable(renderer):
                    raise RuntimeError(
                        f"{route.module} must provide a callable "
                        f"'{route.renderer}' renderer."
                    )

            else:
                renderer = _required(namespace, route.renderer)

            if route.argument == "user":
                renderer(user)

            elif route.argument == "access":
                renderer(access)

            elif route.argument == "admin":
                renderer(
                    st=st,
                    user=user,
                    config=_required(namespace, "_cfg"),
                    http=namespace["_hub_requests"],
                    stats_loader=_required(namespace, "load_data"),
                )

            else:
                renderer()

    except Exception as exc:
        # Do not expose backend responses, local paths, or secrets.
        st.error(
            "This page could not be opened. "
            f"Check the server logs for details ({type(exc).__name__})."
        )

        import logging

        logging.getLogger(__name__).exception(
            "QCL route failed: page=%s phase=%s",
            view_mode,
            phase,
        )

    # Deliberately outside the exception handler.
    # Streamlit's stop/rerun control flow must not be swallowed.
    st.stop()
