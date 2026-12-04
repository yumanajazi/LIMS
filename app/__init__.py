import hmac, os, secrets
from datetime import timedelta
from flask import Flask, abort, g, redirect, render_template, request, session
from flask.sessions import SecureCookieSessionInterface
from markupsafe import Markup
from . import db as dbm, security
from .defs import ROLES, UNITS


class QuietRefresh(SecureCookieSessionInterface):
    """Automatic page refreshes (alerts, chat) must not keep an unattended computer logged in."""
    def should_set_cookie(self, app, session):
        return not request.headers.get("X-Background") and super().should_set_cookie(app, session)


def create_app(data_dir=None):
    app = Flask(__name__)
    base = data_dir or os.environ.get("MICRO_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    for sub in ("", "sigs", "backups"):
        os.makedirs(os.path.join(base, sub), exist_ok=True)
    key_file = os.path.join(base, "secret.key")
    if not os.path.exists(key_file):                       # generated once, never in the code
        with open(key_file, "w") as fh:
            fh.write(secrets.token_hex(32))
        os.chmod(key_file, 0o600)
    app.secret_key = open(key_file).read().strip()
    app.config.update(DATA_DIR=base, DB_PATH=os.path.join(base, "micro.db"), SIGS_DIR=os.path.join(base, "sigs"),
                      BACKUP_DIR=os.path.join(base, "backups"), SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
                      MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    app.config["MAX_FORM_PARTS"] = 5000
    app.session_interface = QuietRefresh()
    app.teardown_appcontext(dbm.close_db)

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(24)
        return session["_csrf"]

    @app.before_request
    def guard():
        session.permanent = True                           # 30 minutes of inactivity logs you out
        security.load_user()
        if request.method == "POST" and request.endpoint != "static":
            if not hmac.compare_digest(request.form.get("_csrf", ""), session.get("_csrf", "-")):
                abort(400)
        u = g.user
        if u and u["must_change"] and request.endpoint not in ("auth.me", "auth.logout", "static"):
            return redirect("/me")

    @app.context_processor
    def inject():
        u = g.get("user")
        return dict(me=u, UNITS=UNITS, ROLES=ROLES,
                    csrf=lambda: Markup('<input type="hidden" name="_csrf" value="%s">' % csrf_token()),
                    has=lambda res, act: security.can(u, res, act),
                    bell=sum(a["n"] for a in alerts_for(u)) if u else 0, coa_units=allowed_units(u) if u else [])

    @app.template_filter("dmy")
    def dmy(v):
        v = str(v or "")
        if len(v) >= 10 and v[4:5] == "-" and v[7:8] == "-":
            return f"{v[8:10]}-{v[5:7]}-{v[:4]}" + (v[10:16] if len(v) > 10 else "")
        return v

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def err(e):
        msg = {400: "That form expired or was invalid. Go back, refresh the page and try again.",
               403: "You do not have permission to do this.", 404: "We could not find that page."}[e.code]
        return render_template("error.html", code=e.code, msg=msg), e.code

    from .views_auth import bp as auth_bp
    from .views_docs import bp as docs_bp
    from .views_admin import bp as admin_bp
    from .views_sys import bp as sys_bp
    from . import views_dev  # noqa: F401  (adds routes to the developer area)
    from .views_bulk import bp as bulk_bp
    from .views_paper import bp as paper_bp
    from .views_obs import bp as obs_bp
    from .views_chat import bp as chat_bp
    from .views_alerts import bp as alerts_bp, alerts_for
    from .views_coa import bp as coa_bp, allowed_units
    for b in (auth_bp, docs_bp, admin_bp, sys_bp, bulk_bp, paper_bp, obs_bp, chat_bp, alerts_bp, coa_bp):
        app.register_blueprint(b)
    with app.app_context():
        dbm.init_db()
    return app
