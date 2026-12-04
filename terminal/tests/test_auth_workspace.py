import json

import pytest

from gterm import workspace as ws
from gterm.core import audit, auth


@pytest.fixture(autouse=True)
def reset_fails():
    auth._fails.clear()


def test_login_off_until_first_admin_and_first_must_be_admin():
    assert not auth.enabled()
    with pytest.raises(auth.AuthError, match="first account must be an admin"):
        auth.create_user("viewer1", "longpassword1", "viewer")
    auth.create_user("Graeme", "correct horse 1", "admin")
    assert auth.enabled() and auth.list_users()[0] == {"username": "graeme", "role": "admin", "created": auth.list_users()[0]["created"]}


def test_passwords_are_hashed_and_verified():
    auth.create_user("admin1", "s3cret-pass!", "admin")
    raw = (auth.config.DATA_DIR / "users.json").read_text()
    assert "s3cret-pass!" not in raw and json.loads(raw)["admin1"]["hash"]
    assert auth.verify("ADMIN1 ", "s3cret-pass!") == "admin"
    assert auth.verify("admin1", "wrong-password") is None
    assert auth.verify("nobody", "whatever-123") is None
    with pytest.raises(auth.AuthError, match="at least"):
        auth.create_user("viewer2", "short", "viewer")
    with pytest.raises(auth.AuthError, match="Username"):
        auth.create_user("x", "longpassword1", "viewer")


def test_lockout_after_repeated_failures():
    auth.create_user("admin1", "s3cret-pass!", "admin")
    for _ in range(auth.MAX_FAILS):
        assert auth.verify("admin1", "nope-nope-nope") is None
    with pytest.raises(auth.AuthError, match="Too many attempts"):
        auth.verify("admin1", "s3cret-pass!")  # locked even with the right password


def test_roles_and_last_admin_protection():
    auth.create_user("boss", "s3cret-pass!", "admin")
    auth.create_user("guest", "guest-pass-1", "viewer")
    with pytest.raises(auth.AuthError, match="last admin"):
        auth.set_role("boss", "viewer")
    with pytest.raises(auth.AuthError, match="last admin"):
        auth.delete_user("boss")
    auth.set_role("guest", "admin")
    auth.set_role("boss", "viewer")
    auth.set_password("boss", "new-pass-123")
    assert auth.verify("boss", "new-pass-123") == "viewer"
    auth.delete_user("boss")
    assert [u["username"] for u in auth.list_users()] == ["guest"]


def test_audit_log_append_and_read():
    audit.log("apikey.set", "GROQ_API_KEY", user="tester")
    audit.log("order.submit", '{"symbol": "SPY"}', user="tester")
    rows = audit.read()
    assert [r["action"] for r in rows] == ["order.submit", "apikey.set"]  # newest first
    assert rows[1]["detail"] == "GROQ_API_KEY" and rows[0]["user"] == "tester"


def test_notes_round_trip_and_search():
    n = ws.save_note(ws.Note("", "SAP thesis", "Cloud growth **strong**", ["sap.de", " ", "SAP.DE"]))
    assert n.id and n.tickers == ["SAP.DE"]
    again = ws.load_note(n.id)
    assert again.title == "SAP thesis" and again.body == "Cloud growth **strong**" and again.created
    assert ws.list_notes("cloud")[0].id == n.id and ws.list_notes(ticker="AAPL") == []
    ws.delete_note(n.id)
    assert ws.list_notes() == []
    with pytest.raises(ValueError):
        ws.load_note("../../etc/passwd")


def test_files_are_kept_inside_the_store():
    p = ws.save_file("../../evil/..\\report 2025.pdf", b"%PDF-1.4 test")
    assert p.parent == ws._dir("files") and p.name == "report 2025.pdf"
    p2 = ws.save_file("report 2025.pdf", b"second")
    assert p2.name == "report 2025 (2).pdf"
    assert {f["name"] for f in ws.list_files()} == {"report 2025.pdf", "report 2025 (2).pdf"}
    with pytest.raises((ValueError, FileNotFoundError)):
        ws.file_path("../users.json")
    ws.delete_file("report 2025.pdf")
    assert len(ws.list_files()) == 1
    with pytest.raises(ValueError):
        ws.save_file("big.bin", b"0" * (ws.MAX_FILE_MB * 1024 * 1024 + 1))
