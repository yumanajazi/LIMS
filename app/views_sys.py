"""Developer-only area. Not linked from anywhere; wrong address = ordinary 404.

Login, health checks and backups are here; changes to data are in views_dev.py.
Logins go to a private journal (sys_journal); every DATA CHANGE also goes to the normal audit trail.
"""
import hashlib, hmac, os, time
from datetime import datetime, timedelta
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, send_file, session
from werkzeug.security import check_password_hash
from .backup import make_backup
from .db import get_db, now, tx, verify_audit_chain

bp = Blueprint("sysx", __name__)


def _account(db, token):
    a = db.execute("SELECT * FROM sys_account WHERE id=1").fetchone()
    if a and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), a["token_hash"]):
        return a
    return None


def _journal(db, event, detail=""):
    db.execute("INSERT INTO sys_journal(ts,event,detail,ip) VALUES(?,?,?,?)", (now(), event, detail, request.remote_addr or ""))


def _session_ok():
    return time.time() - session.get("sysx", 0) < 900          # 15 minutes


@bp.route("/x/<token>", methods=["GET", "POST"])
def login(token):
    db = get_db()
    a = _account(db, token)
    if not a:
        abort(404)
    if request.method == "POST":
        locked = bool(a["locked_until"] and a["locked_until"] > now())
        ok = (not locked) and check_password_hash(a["pw_hash"], request.form.get("password", ""))
        with tx() as d2:
            if ok:
                d2.execute("UPDATE sys_account SET failed=0, locked_until=NULL WHERE id=1")
                _journal(d2, "LOGIN")
            else:
                n = a["failed"] + 1
                lock = (datetime.now() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S") if n >= 5 else None
                d2.execute("UPDATE sys_account SET failed=?, locked_until=? WHERE id=1", (0 if lock else n, lock))
                _journal(d2, "LOGIN_FAILED", "locked" if lock or locked else "")
        if ok:
            session["sysx"] = time.time()
            return redirect(f"/x/{token}/panel")
    return render_template("sys_login.html", token=token)


@bp.get("/x/<token>/panel")
def panel(token):
    db = get_db()
    if not _account(db, token):
        abort(404)
    if not _session_ok():
        return redirect(f"/x/{token}")
    info = dict(
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0],
        chain=verify_audit_chain(db),
        users=db.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        records=db.execute("SELECT COUNT(*) FROM records").fetchone()[0],
        done=db.execute("SELECT COUNT(*) FROM records WHERE locked=1").fetchone()[0],
        audit=db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
    bdir = current_app.config["BACKUP_DIR"]
    files = sorted((n for n in os.listdir(bdir) if n.endswith(".zip")), reverse=True)[:15]
    journal = db.execute("SELECT * FROM sys_journal ORDER BY id DESC LIMIT 40").fetchall()
    return render_template("sys_panel.html", token=token, info=info, files=files, journal=journal)


@bp.post("/x/<token>/backup")
def backup(token):
    db = get_db()
    if not _account(db, token):
        abort(404)
    if not _session_ok():
        return redirect(f"/x/{token}")
    path, sha = make_backup(current_app.config["DB_PATH"], current_app.config["SIGS_DIR"], current_app.config["BACKUP_DIR"])
    with tx() as d2:
        _journal(d2, "BACKUP", f"{os.path.basename(path)} sha256 {sha}")
    return send_file(path, as_attachment=True, download_name=os.path.basename(path))


@bp.post("/x/<token>/logout")
def logout(token):
    if _account(get_db(), token):
        session.pop("sysx", None)
    return redirect("/")
