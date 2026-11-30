"""Login, sessions, CSRF protection, login throttling and role checks."""
from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash

# A real hash of a random password, so a login for a username that doesn't exist
# still runs one scrypt check and takes about as long as a wrong password.
_DUMMY_HASH = None

MAX_FAILURES = 5          # failed logins allowed...
WINDOW_SECONDS = 15 * 60  # ...per username + IP within this window
_failures: dict[str, deque] = defaultdict(deque)


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        from werkzeug.security import generate_password_hash
        _DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(16), method="scrypt")
    return _DUMMY_HASH


def _throttle_key(username: str) -> str:
    return f"{(username or '').lower()}|{request.remote_addr}"


def is_locked_out(username: str) -> bool:
    q = _failures[_throttle_key(username)]
    while q and time.time() - q[0] > WINDOW_SECONDS:
        q.popleft()
    return len(q) >= MAX_FAILURES


def record_failure(username: str) -> None:
    _failures[_throttle_key(username)].append(time.time())


def clear_failures(username: str) -> None:
    _failures.pop(_throttle_key(username), None)


def verify_login(conn, username: str, password: str):
    """Return the user row if the password is right, else None. Same work either way."""
    row = conn.execute("SELECT * FROM users WHERE username = ?", ((username or "").strip(),)).fetchone()
    if row is None:
        check_password_hash(_dummy_hash(), password or "")
        return None
    return row if check_password_hash(row["password_hash"], password or "") else None


def start_session(user) -> None:
    session.clear()  # drop anything from before login (prevents session fixation)
    session["user_id"] = user["id"]
    session["csrf"] = secrets.token_urlsafe(32)
    session.permanent = True


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf() -> None:
    """Every state-changing request must echo the session's CSRF token."""
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400, "Missing or invalid CSRF token. Reload the page and try again.")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def role_required(role: str):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] != role:
                current_app.logger.info("forbidden: %s tried %s", g.user["username"], request.path)
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator
