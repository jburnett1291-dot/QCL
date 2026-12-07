"""Shared Broadcast Terminal HUD components for QCL Hub."""

import html
import streamlit as st

HUD_CSS = """
<style>
.qcl-hud-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 1rem;
    padding: 1.35rem 1.6rem;
    margin-bottom: 1.2rem;
    border-radius: 14px;
    border: 1px solid rgba(230, 191, 85, 0.28);
    border-left: 4px solid #e6bf55;
    background:
        radial-gradient(circle at 85% 20%, rgba(230, 191, 85, 0.14), transparent 50%),
        linear-gradient(135deg, #13161b 0%, #0d0f12 100%);
    box-shadow: 0 14px 34px rgba(0, 0, 0, 0.45);
}
.qcl-hud-left {
    display: flex;
    align-items: center;
    gap: 1rem;
}
.qcl-hud-icon {
    width: 44px;
    height: 44px;
    border-radius: 10px;
    display: grid;
    place-items: center;
    background: rgba(230, 191, 85, 0.12);
    border: 1px solid rgba(230, 191, 85, 0.35);
    flex-shrink: 0;
}
.qcl-hud-kicker {
    color: #e6bf55;
    font-size: 0.68rem;
    font-weight: 800;
    letter-spacing: 0.16em;
    text-transform: uppercase;
}
.qcl-hud-title {
    color: #f4f1ea;
    font-size: clamp(1.35rem, 2.4vw, 1.85rem);
    font-weight: 900;
    letter-spacing: -0.03em;
    line-height: 1.1;
    margin: 0.15rem 0;
}
.qcl-hud-sub {
    color: #8f96a0;
    font-size: 0.82rem;
}
.qcl-hud-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 0.38rem 0.8rem;
    border-radius: 999px;
    background: rgba(88, 211, 154, 0.12);
    border: 1px solid rgba(88, 211, 154, 0.38);
    color: #6ee7b7;
    font-size: 0.7rem;
    font-weight: 800;
    letter-spacing: 0.11em;
    text-transform: uppercase;
}
.qcl-hud-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #58d39a;
    box-shadow: 0 0 8px #58d39a;
}
.qcl-hud-kpi {
    background: linear-gradient(160deg, #16191e 0%, #111317 100%);
    border: 1px solid rgba(235, 231, 220, 0.12);
    border-radius: 12px;
    padding: 1rem 1.2rem;
    margin-bottom: 0.75rem;
}
.qcl-hud-kpi-label {
    color: #8f96a0;
    font-size: 0.66rem;
    font-weight: 800;
    letter-spacing: 0.12em;
    text-transform: uppercase;
}
.qcl-hud-kpi-val {
    color: #f4f1ea;
    font-size: 1.75rem;
    font-weight: 900;
    letter-spacing: -0.04em;
    margin: 0.25rem 0 0.15rem;
}
.qcl-hud-kpi-sub {
    color: #e6bf55;
    font-size: 0.74rem;
    font-weight: 700;
}
.qcl-feed-card {
    background: #14171c;
    border: 1px solid rgba(235, 231, 220, 0.11);
    border-radius: 10px;
    padding: 0.75rem 0.95rem;
    margin-bottom: 0.65rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.qcl-feed-card.active {
    border-color: rgba(230, 191, 85, 0.65);
    background: linear-gradient(90deg, rgba(230, 191, 85, 0.12), #14171c 65%);
    box-shadow: inset 3px 0 0 #e6bf55;
}
.qcl-feed-tag {
    font-size: 0.65rem;
    font-weight: 800;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #e6bf55;
    background: rgba(230, 191, 85, 0.12);
    border: 1px solid rgba(230, 191, 85, 0.35);
    padding: 0.22rem 0.55rem;
    border-radius: 6px;
}
</style>
"""


def install_hud():
    st.markdown(HUD_CSS, unsafe_allow_html=True)


def render_hud_banner(kicker: str, title_html: str, subtitle: str, status: str = "LIVE FEED SYNCED"):
    install_hud()
    st.markdown(f"""
    <div class="qcl-hud-banner">
        <div class="qcl-hud-left">
            <div class="qcl-hud-icon">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e6bf55" stroke-width="2.2">
                    <rect x="2" y="4" width="20" height="16" rx="3"></rect>
                    <polygon points="10 9 15 12 10 15 10 9" fill="#e6bf55"></polygon>
                </svg>
            </div>
            <div>
                <div class="qcl-hud-kicker">{html.escape(kicker)}</div>
                <div class="qcl-hud-title">{title_html}</div>
                <div class="qcl-hud-sub">{html.escape(subtitle)}</div>
            </div>
        </div>
        <div class="qcl-hud-pill"><span class="qcl-hud-dot"></span> {html.escape(status)}</div>
    </div>
    """, unsafe_allow_html=True)


def render_kpi_strip(cards: list[tuple[str, str, str]]):
    cols = st.columns(len(cards))
    for col, (label, val, sub) in zip(cols, cards):
        col.markdown(
            f"<div class='qcl-hud-kpi'>"
            f"<div class='qcl-hud-kpi-label'>{html.escape(label)}</div>"
            f"<div class='qcl-hud-kpi-val'>{html.escape(val)}</div>"
            f"<div class='qcl-hud-kpi-sub'>{html.escape(sub)}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
