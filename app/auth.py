"""One shared demo password for a public deployment.

When DEMO_PASSWORD is set, every page and API call needs it, except /healthz
(for the platform's health check) and the login page itself. Pages redirect to
the login form; API calls get 401. Without DEMO_PASSWORD the app is open, which
is the normal setting for local use.
"""
import hmac
import time

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for

bp = Blueprint("auth", __name__)

OPEN_ENDPOINTS = {"auth.login", "auth.logout", "healthz", "static"}


def password_ok(given):
    expected = current_app.config.get("DEMO_PASSWORD") or ""
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def require_login():
    """Registered as a before_request hook."""
    if not current_app.config.get("DEMO_PASSWORD"):
        return None
    if session.get("demo_ok") or request.endpoint in OPEN_ENDPOINTS:
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "login required"}), 401
    return redirect(url_for("auth.login", next=request.path))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if password_ok(request.form.get("password", "")):
            session.clear()
            session["demo_ok"] = True
            session.permanent = True
            target = request.args.get("next", "")
            # Only follow local paths, never another site.
            if not target.startswith("/") or target.startswith("//"):
                target = url_for("index")
            return redirect(target)
        time.sleep(1)  # slows down password guessing
        flash("Wrong password.")
    return render_template("login.html"), (401 if request.method == "POST" else 200)


@bp.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
