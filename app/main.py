"""Review Request Engine demo: login, admin/viewer roles, and free/pro plan limits on drafts."""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth  # noqa: E402
import db  # noqa: E402
from drafts import draft, model_enabled  # noqa: E402

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
SERVICES = ["roof repair", "roof replacement", "gutter installation", "gutter cleaning", "storm damage inspection",
            "emergency tarp service", "skylight repair", "roof inspection", "attic ventilation upgrade"]


def load_local_env() -> None:
    """Local development convenience: read ../.env if present. Render uses dashboard settings instead."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists() and not os.environ.get("RENDER"):
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def create_app(test_config: dict | None = None) -> Flask:
    if not test_config:
        load_local_env()
    app = Flask(__name__, instance_relative_config=True)
    on_render = bool(os.environ.get("RENDER"))
    secret = os.environ.get("SECRET_KEY")
    if not secret:
        if on_render:
            raise RuntimeError("SECRET_KEY must be set in production.")
        secret = secrets.token_hex(32)  # local dev only: sessions reset when the app restarts
    app.config.update(
        SECRET_KEY=secret,
        DATABASE=os.environ.get("DATABASE_PATH", str(Path(app.instance_path) / "app.db")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=on_render,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SITE_DAILY_MODEL_CAP=int(os.environ.get("SITE_DAILY_MODEL_CAP", "30")),
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    with app.app_context():
        conn = db.connect(app.config["DATABASE"])
        db.init(conn)
        created = db.seed_demo(conn, os.environ.get("DEMO_ADMIN_PASSWORD"), os.environ.get("DEMO_VIEWER_PASSWORD"))
        if created:
            db.audit(conn, "seed", detail=",".join(created))
        conn.close()

    @app.before_request
    def load_user():
        g.db = db.connect(app.config["DATABASE"])
        g.user = None
        uid = session.get("user_id")
        if uid:
            g.user = g.db.execute(
                "SELECT u.*, a.name AS account_name, a.plan FROM users u JOIN accounts a ON a.id = u.account_id "
                "WHERE u.id = ?", (uid,)).fetchone()
            if g.user is None:
                session.clear()
        auth.check_csrf()

    @app.teardown_request
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        if request.endpoint not in ("static",):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    app.jinja_env.globals["csrf_token"] = auth.csrf_token

    # ---------- auth ----------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            if auth.is_locked_out(username):
                db.audit(g.db, "login_locked", username=username)
                flash("Too many failed attempts. Try again in 15 minutes.")
                return render_template("login.html"), 429
            user = auth.verify_login(g.db, username, password)
            if user is None:
                auth.record_failure(username)
                db.audit(g.db, "login_failed", username=username)
                flash("Wrong username or password.")
                return render_template("login.html"), 401
            auth.clear_failures(username)
            auth.start_session(user)
            db.audit(g.db, "login", username=user["username"], account_id=user["account_id"])
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        if g.user:
            db.audit(g.db, "logout", username=g.user["username"], account_id=g.user["account_id"])
        session.clear()
        return redirect(url_for("login"))

    # ---------- everyone signed in ----------
    @app.get("/")
    @auth.login_required
    def dashboard():
        rows = g.db.execute("SELECT d.*, u.username FROM drafts d JOIN users u ON u.id = d.created_by "
                            "WHERE d.account_id = ? ORDER BY d.id DESC LIMIT 20", (g.user["account_id"],)).fetchall()
        drafts_ = [dict(r, retrieved=json.loads(r["retrieved"])) for r in rows]
        return render_template("dashboard.html", drafts=drafts_, used=db.drafts_used_today(g.db, g.user["account_id"]),
                               limit=db.PLAN_LIMITS[g.user["plan"]], services=SERVICES, model_on=model_enabled())

    # ---------- admin only ----------
    @app.post("/drafts")
    @auth.role_required("admin")
    def create_draft():
        review = request.form.get("review", "").strip()[:1000]
        service = request.form.get("service", "")
        try:
            stars = int(request.form.get("stars", ""))
        except ValueError:
            stars = 0
        if not review or service not in SERVICES or stars not in range(1, 6):
            flash("Enter a review, a star rating from 1 to 5, and a service.")
            return redirect(url_for("dashboard"))
        acct = g.user["account_id"]
        if not db.try_consume_draft(g.db, acct, g.user["plan"]):
            db.audit(g.db, "draft_blocked_plan_limit", g.user["username"], acct, g.user["plan"])
            flash(f"Daily limit reached for the {g.user['plan']} plan "
                  f"({db.PLAN_LIMITS[g.user['plan']]} drafts per day). It resets at midnight UTC.")
            return redirect(url_for("dashboard"))
        under_cap = site_model_calls_today() < app.config["SITE_DAILY_MODEL_CAP"]
        result = draft(review, stars, service, use_model=under_cap)
        if model_enabled() and not under_cap:
            result["text"] = ("The site-wide daily AI limit for this free demo is used up, so no model was called. "
                              "Below is the grounded prompt it would have received.")
        g.db.execute("INSERT INTO drafts (account_id, created_by, star_rating, service, review_text, draft_text, "
                     "retrieved, mode, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (acct, g.user["id"], stars, service, review, result["text"], json.dumps(result["retrieved"]),
                      result["mode"], db.now()))
        g.db.commit()
        db.audit(g.db, "draft_created", g.user["username"], acct,
                 f"mode={result['mode']} grounded_on=" + "|".join(r["job_id"] for r in result["retrieved"]))
        session["last_prompt"] = result["prompt"][:6000]
        return redirect(url_for("dashboard"))

    def site_model_calls_today() -> int:
        row = g.db.execute("SELECT COUNT(*) AS n FROM drafts WHERE mode LIKE 'model:%' AND substr(created_at, 1, 10) = ?",
                           (db.today(),)).fetchone()
        return row["n"]

    @app.get("/admin")
    @auth.role_required("admin")
    def admin():
        acct = g.user["account_id"]
        users = g.db.execute("SELECT id, username, role, created_at FROM users WHERE account_id = ? ORDER BY id",
                             (acct,)).fetchall()
        events = g.db.execute("SELECT * FROM audit WHERE account_id = ? ORDER BY id DESC LIMIT 30",
                              (acct,)).fetchall()
        return render_template("admin.html", users=users, events=events, limits=db.PLAN_LIMITS)

    @app.post("/admin/users")
    @auth.role_required("admin")
    def add_user():
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "")
        if not USERNAME_RE.match(username) or role not in db.ROLES or len(password) < 12:
            flash("Username: 3-32 letters, numbers, dots, dashes or underscores. Password: 12+ characters. "
                  "Role: admin or viewer.")
            return redirect(url_for("admin"))
        try:
            db.create_user(g.db, g.user["account_id"], username, password, role)
        except Exception:
            flash("That username is taken.")
            return redirect(url_for("admin"))
        db.audit(g.db, "user_created", g.user["username"], g.user["account_id"], f"{username} as {role}")
        flash(f"Created {username} ({role}).")
        return redirect(url_for("admin"))

    @app.post("/admin/plan")
    @auth.role_required("admin")
    def set_plan():
        plan = request.form.get("plan", "")
        if plan not in db.PLAN_LIMITS:
            abort(400)
        g.db.execute("UPDATE accounts SET plan = ? WHERE id = ?", (plan, g.user["account_id"]))
        g.db.commit()
        db.audit(g.db, "plan_changed", g.user["username"], g.user["account_id"], plan)
        flash(f"Plan set to {plan}. (Demo control: in a real product the plan comes from billing.)")
        return redirect(url_for("admin"))

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403, message="Your role doesn't allow that."), 403

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("error.html", code=400, message=getattr(e, "description", "Bad request.")), 400

    return app


if __name__ == "__main__":
    create_app().run(debug=False, port=int(os.environ.get("PORT", "5000")))
