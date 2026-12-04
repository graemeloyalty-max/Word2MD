"""Shared UI helpers: provenance labels, number formatting, sidebar status."""
from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from .core import config
from .data import registry


def provenance(source: str, as_of: datetime, price_date=None, cached: bool = False) -> str:
    """The 'Source · as of' caption shown under every number (ground rule 2)."""
    as_of_txt = as_of.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    parts = [f"Source: **{source}**"]
    if price_date is not None:
        parts.append(f"price date {price_date:%Y-%m-%d}")
    parts.append(f"retrieved {as_of_txt}" + (" (cached)" if cached else ""))
    return " · ".join(parts)


def fmt_price(x: float, ccy: str = "") -> str:
    if x is None:
        return "–"
    digits = 4 if abs(x) < 10 else 2
    return f"{x:,.{digits}f} {ccy}".strip()


def page_setup(title: str, icon: str = "📈", admin_only: bool = False):
    st.set_page_config(page_title=f"{title} · Global Equity Terminal", page_icon=icon, layout="wide")
    login_gate()
    sidebar_status()
    st.title(f"{icon} {title}")
    if admin_only:
        require_admin()


# ---------------------------------------------------------------- access control (see gterm/core/auth.py)

def login_gate():
    """When login is enabled (an admin account exists), stop the page until the user signs in."""
    from .core import audit, auth

    if not auth.enabled() or st.session_state.get("auth_user"):
        return
    st.title("🔐 Sign in")
    with st.form("login"):
        u = st.text_input("Username")
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            try:
                role = auth.verify(u, pw)
            except auth.AuthError as exc:
                st.error(str(exc))
                st.stop()
            if role:
                st.session_state["auth_user"], st.session_state["auth_role"] = u.strip().lower(), role
                audit.log("login.success", user=u.strip().lower())
                st.rerun()
            audit.log("login.failed", user=u.strip().lower() or "(blank)")
            st.error("Wrong username or password.")
    st.caption("Forgot the admin password? On this machine, delete data/users.json to switch login off, then create a new admin.")
    st.stop()


def is_admin() -> bool:
    from .core import auth

    return (not auth.enabled()) or st.session_state.get("auth_role") == "admin"


def require_admin():
    if not is_admin():
        st.warning("This page needs an **admin** account. You're signed in as a viewer.", icon="🔒")
        st.stop()


def sidebar_status():
    with st.sidebar:
        src = registry.active_source_name()
        settings = config.load_settings()
        st.markdown("### Global Equity Terminal")
        if src == "demo":
            st.warning("Data source: **demo (synthetic)**. Numbers are NOT real market data.", icon="⚠️")
        else:
            st.success(f"Data source: **{src}**", icon="✅")
        st.caption(f"Base currency: **{settings['base_currency']}** · change in Settings")
        from .core import auth

        if auth.enabled() and st.session_state.get("auth_user"):
            st.caption(f"Signed in as **{st.session_state['auth_user']}** ({st.session_state.get('auth_role')})")
            if st.button("Sign out", key="signout"):
                from .core import audit

                audit.log("logout")
                for k in ("auth_user", "auth_role"):
                    st.session_state.pop(k, None)
                st.rerun()
        elif not auth.enabled():
            st.caption("🔓 Login is off. Create an admin on the Access page to turn it on.")


def symbol_input(label: str = "Company name or ticker", default: str = "", key: str = "sym", container=None, help: str | None = None,
                 from_query: bool = True) -> str:
    """One box for a ticker OR a company name. A ticker is returned as is; a name shows matching companies to choose from
    (main listing first). Returns the chosen ticker in capitals, or "" while nothing is chosen."""
    from . import symbols

    box = container or st
    start = st.query_params.get("symbol", default) if from_query else default
    raw = box.text_input(label, start, key=f"{key}_text",
                         help=help or "Type a ticker (KO, SAP.DE, NPN.JO) or part of a company name (coca cola, shoprite, novo nordisk).")
    raw = (raw or "").strip()
    if not raw:
        return ""
    if symbols.looks_like_ticker(raw):
        return raw.upper()
    matches = symbols.search(raw)
    if not matches:
        box.warning(f"No company found for '{raw}'. Try another spelling, or type the ticker.")
        return ""
    labels = [symbols.label(m) for m in matches]
    pick = box.selectbox(f"Matches for '{raw}'", range(len(matches)), format_func=lambda i: labels[i], key=f"{key}_pick_{raw.lower()}")
    return matches[pick]["symbol"]
