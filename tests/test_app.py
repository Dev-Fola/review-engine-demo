import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import auth  # noqa: E402
import db  # noqa: E402
from main import create_app  # noqa: E402

ADMIN_PW = "admin-test-password-1"
VIEWER_PW = "viewer-test-password-1"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", ADMIN_PW)
    monkeypatch.setenv("DEMO_VIEWER_PASSWORD", VIEWER_PW)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    auth._failures.clear()
    return create_app({"DATABASE": str(tmp_path / "test.db"), "TESTING": True})


@pytest.fixture
def client(app):
    return app.test_client()


def token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, user, pw):
    return client.post("/login", data={"username": user, "password": pw, "csrf_token": token(client)})


def draft(client, review="Gutters came loose", stars=2, service="gutter installation"):
    return client.post("/drafts", data={"review": review, "stars": stars, "service": service,
                                        "csrf_token": token(client, "/")})


def test_passwords_are_hashed_not_stored(app):
    conn = db.connect(app.config["DATABASE"])
    for row in conn.execute("SELECT password_hash FROM users"):
        assert row["password_hash"].startswith("scrypt:") and ADMIN_PW not in row["password_hash"]


def test_pages_require_login(client):
    for path in ("/", "/admin"):
        r = client.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_login_and_logout(client):
    assert login(client, "demo-admin", ADMIN_PW).status_code == 302
    assert client.get("/").status_code == 200
    client.post("/logout", data={"csrf_token": token(client, "/")})
    assert client.get("/").status_code == 302


def test_wrong_password_and_unknown_user_get_the_same_message(client):
    a = login(client, "demo-admin", "wrong-password-xx")
    b = login(client, "nobody-here", "wrong-password-xx")
    assert a.status_code == b.status_code == 401
    assert "Wrong username or password" in a.get_data(as_text=True)
    assert "Wrong username or password" in b.get_data(as_text=True)


def test_lockout_after_five_failures(client):
    for _ in range(5):
        login(client, "demo-admin", "wrong-password-xx")
    assert login(client, "demo-admin", ADMIN_PW).status_code == 429  # even the right password is refused


def test_post_without_csrf_token_is_rejected(client):
    login(client, "demo-admin", ADMIN_PW)
    r = client.post("/drafts", data={"review": "x", "stars": 5, "service": "roof repair"})
    assert r.status_code == 400


def test_viewer_cannot_draft_or_open_admin(client):
    login(client, "demo-viewer", VIEWER_PW)
    assert client.get("/admin").status_code == 403
    assert draft(client).status_code == 403
    assert client.post("/admin/plan", data={"plan": "pro", "csrf_token": token(client, "/")}).status_code == 403


def test_admin_can_draft_and_grounding_is_logged(client, app):
    login(client, "demo-admin", ADMIN_PW)
    assert draft(client).status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "Grounded on: NR-" in page and "Demo mode" in page
    conn = db.connect(app.config["DATABASE"])
    ev = conn.execute("SELECT detail FROM audit WHERE event = 'draft_created'").fetchone()
    assert "grounded_on=NR-" in ev["detail"]


def test_free_plan_limit_is_enforced_then_pro_raises_it(client):
    login(client, "demo-admin", ADMIN_PW)
    for _ in range(db.PLAN_LIMITS["free"]):
        draft(client)
    draft(client)
    assert "Daily limit reached for the free plan" in client.get("/").get_data(as_text=True)
    client.post("/admin/plan", data={"plan": "pro", "csrf_token": token(client, "/admin")})
    draft(client)
    assert f"Drafts used today: {db.PLAN_LIMITS['free'] + 1} of {db.PLAN_LIMITS['pro']}" in client.get("/").get_data(as_text=True)


def test_limit_counter_is_atomic(app):
    conn = db.connect(app.config["DATABASE"])
    acct = conn.execute("SELECT id FROM accounts").fetchone()["id"]
    results = [db.try_consume_draft(conn, acct, "free") for _ in range(db.PLAN_LIMITS["free"] + 2)]
    assert results.count(True) == db.PLAN_LIMITS["free"]


def test_accounts_cannot_see_each_others_drafts(client, app):
    login(client, "demo-admin", ADMIN_PW)
    draft(client, review="A very specific review about a chimney")
    conn = db.connect(app.config["DATABASE"])
    other = db.create_account(conn, "Other Co (sample)", "free")
    db.create_user(conn, other, "other-admin", "other-password-123", "admin")
    client.post("/logout", data={"csrf_token": token(client, "/")})
    login(client, "other-admin", "other-password-123")
    assert "specific review about a chimney" not in client.get("/").get_data(as_text=True)


def test_admin_creates_user_with_validation(client):
    login(client, "demo-admin", ADMIN_PW)
    t = token(client, "/admin")
    client.post("/admin/users", data={"username": "new-viewer", "password": "short", "role": "viewer", "csrf_token": t})
    assert "new-viewer" not in client.get("/admin").get_data(as_text=True)
    t = token(client, "/admin")
    client.post("/admin/users", data={"username": "new-viewer", "password": "long-enough-pass-1", "role": "viewer",
                                      "csrf_token": t})
    assert "new-viewer" in client.get("/admin").get_data(as_text=True)


def test_open_redirect_blocked(client):
    r = client.post("/login?next=//evil.example", data={"username": "demo-admin", "password": ADMIN_PW,
                                                       "csrf_token": token(client)})
    assert r.headers["Location"] == "/"


def test_security_headers(client):
    h = client.get("/login").headers
    assert "default-src 'self'" in h["Content-Security-Policy"] and h["X-Frame-Options"] == "DENY"


def test_production_refuses_to_start_without_secret_key(monkeypatch, tmp_path):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app({"DATABASE": str(tmp_path / "x.db")})
