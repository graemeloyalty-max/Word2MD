import pandas as pd
import streamlit as st

from gterm import ui
from gterm.core import audit, auth

ui.page_setup("Access & Audit", "🔐")

if not auth.enabled():
    st.info("**Login is currently off**: anyone who can open this app can use everything. Create the first **admin** account to turn "
            "login on. From then on every page asks for a username and password.", icon="🔓")
    with st.form("first_admin"):
        u = st.text_input("Admin username", placeholder="e.g. graeme")
        p1 = st.text_input(f"Password (at least {auth.MIN_PASSWORD} characters)", type="password")
        p2 = st.text_input("Repeat password", type="password")
        if st.form_submit_button("Create admin and turn on login", type="primary"):
            if p1 != p2:
                st.error("The passwords don't match.")
            else:
                try:
                    auth.create_user(u, p1, "admin")
                    audit.log("user.create", f"{u.strip().lower()} (admin, first account)", user=u.strip().lower())
                    st.session_state["auth_user"], st.session_state["auth_role"] = u.strip().lower(), "admin"
                    st.success("Admin created. Login is now on, and you're signed in.")
                    st.rerun()
                except auth.AuthError as exc:
                    st.error(str(exc))
    st.caption("Once login is on, you stay signed in while you move between pages with the sidebar; refreshing the browser or opening "
               "a page link directly asks you to sign in again (sessions live in the browser tab).")
    st.caption("Stored on this machine in data/users.json as salted scrypt hashes (never the password itself). "
               "If you forget the only admin password, delete that file to switch login off again.")
    st.stop()

me = st.session_state.get("auth_user")
with st.expander("Change my password"):
    with st.form("mypw", clear_on_submit=True):
        old = st.text_input("Current password", type="password")
        new1 = st.text_input("New password", type="password")
        new2 = st.text_input("Repeat new password", type="password")
        if st.form_submit_button("Change password"):
            try:
                if not auth.verify(me, old):
                    st.error("Current password is wrong.")
                elif new1 != new2:
                    st.error("The new passwords don't match.")
                else:
                    auth.set_password(me, new1)
                    audit.log("user.password_change", me)
                    st.success("Password changed.")
            except auth.AuthError as exc:
                st.error(str(exc))

if not ui.is_admin():
    st.caption("You're signed in as a viewer: user management and the audit log are for admins.")
    st.stop()

t_users, t_audit = st.tabs(["👥 Users", "📜 Audit log"])
with t_users:
    st.dataframe(pd.DataFrame(auth.list_users()), use_container_width=True, hide_index=True)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Add a user**")
        with st.form("adduser", clear_on_submit=True):
            u = st.text_input("Username")
            r = st.radio("Role", list(auth.ROLES), index=1, horizontal=True, help="viewer: browse and research only")
            pw = st.text_input("Temporary password", type="password")
            if st.form_submit_button("Add user"):
                try:
                    auth.create_user(u, pw, r)
                    audit.log("user.create", f"{u.strip().lower()} ({r})")
                    st.rerun()
                except auth.AuthError as exc:
                    st.error(str(exc))
    with c2:
        st.markdown("**Manage a user**")
        others = [x["username"] for x in auth.list_users()]
        who = st.selectbox("User", others)
        a, b = st.columns(2)
        role = a.radio("Role", list(auth.ROLES), index=list(auth.ROLES).index(next(x["role"] for x in auth.list_users() if x["username"] == who)),
                       horizontal=True, key="role_" + who)
        if a.button("Save role"):
            try:
                auth.set_role(who, role)
                audit.log("user.role", f"{who} -> {role}")
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))
        newpw = b.text_input("Reset password", type="password", key="reset_" + who)
        if b.button("Reset"):
            try:
                auth.set_password(who, newpw)
                audit.log("user.password_reset", who)
                st.success("Password reset.")
            except auth.AuthError as exc:
                st.error(str(exc))
        if st.button(f"🗑 Remove {who}", disabled=who == me):
            try:
                auth.delete_user(who)
                audit.log("user.delete", who)
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))

with t_audit:
    rows = audit.read(2000)
    df = pd.DataFrame(rows, columns=["ts", "user", "action", "detail"])
    c1, c2 = st.columns(2)
    act = c1.multiselect("Actions", sorted(df["action"].unique()) if len(df) else [])
    usr = c2.multiselect("Users", sorted(df["user"].unique()) if len(df) else [])
    if act:
        df = df[df["action"].isin(act)]
    if usr:
        df = df[df["user"].isin(usr)]
    st.dataframe(df, use_container_width=True, hide_index=True, height=480)
    st.download_button("⬇ Audit log (CSV)", df.to_csv(index=False).encode(), "audit_log.csv", "text/csv")
    with st.expander("What is logged"):
        st.markdown(audit.__doc__)
