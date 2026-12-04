import hashlib, io, os
from datetime import datetime, timedelta
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_from_directory, session
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash
from .db import audit, get_db, now, tx
from .security import login_required, pw_problem

bp = Blueprint("auth", __name__)
MAX_FAILS, LOCK_MIN = 5, 15


@bp.get("/")
def landing():
    if g.user:
        return redirect("/home")
    return render_template("landing.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = request.form.get("username", "").strip()
        pw = request.form.get("password", "")
        db = get_db()
        u = db.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
        locked = bool(u and u["locked_until"] and u["locked_until"] > now())
        if u and u["active"] and not locked and check_password_hash(u["password_hash"], pw):
            session.clear()
            session["uid"] = u["id"]
            with tx() as d2:
                d2.execute("UPDATE users SET failed_count=0, locked_until=NULL WHERE id=?", (u["id"],))
                audit(d2, "LOGIN", "", "", u["username"])
            return redirect("/home")
        with tx() as d2:
            if u and not locked:
                n = u["failed_count"] + 1
                lock = (datetime.now() + timedelta(minutes=LOCK_MIN)).strftime("%Y-%m-%d %H:%M:%S") if n >= MAX_FAILS else None
                d2.execute("UPDATE users SET failed_count=?, locked_until=? WHERE id=?", (0 if lock else n, lock, u["id"]))
                if lock:
                    audit(d2, "ACCOUNT_LOCKED", "", f"{MAX_FAILS} wrong passwords; locked {LOCK_MIN} min", u["username"])
            audit(d2, "LOGIN_FAILED", "", "", name[:40] or "?")
        flash("Wrong username or password, or the account is locked or disabled.", "err")
    return render_template("login.html")


@bp.post("/logout")
def logout():
    if g.user:
        with tx() as db:
            audit(db, "LOGOUT")
    session.clear()
    return redirect("/")


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        kind = "PASSWORD" if request.form.get("kind") == "password" else "USERNAME"
        who = request.form.get("who", "").strip()[:80]
        note = request.form.get("note", "").strip()[:300]
        if who:
            with tx() as db:
                db.execute("INSERT INTO reset_requests(kind,who,note,requested_at) VALUES(?,?,?,?)", (kind, who, note, now()))
                audit(db, "RESET_REQUESTED", "", f"{kind.lower()} help for '{who}'", "anonymous")
        flash("Request sent. The Administrator will contact you. (Nothing is revealed about whether the account exists.)", "ok")
        return redirect("/login")
    return render_template("forgot.html")


def current_signature(db, uid):
    return db.execute("SELECT * FROM user_signatures WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()


@bp.route("/me", methods=["GET", "POST"])
@login_required
def me():
    db = get_db()
    if request.method == "POST":
        act = request.form.get("act")
        if act == "password":
            u = g.user
            new = request.form.get("new", "")
            if not check_password_hash(u["password_hash"], request.form.get("current", "")):
                flash("Current password is wrong.", "err")
            elif pw_problem(new):
                flash(pw_problem(new), "err")
            elif new != request.form.get("again", ""):
                flash("The two new passwords do not match.", "err")
            else:
                with tx() as d2:
                    d2.execute("UPDATE users SET password_hash=?, must_change=0 WHERE id=?", (generate_password_hash(new), u["id"]))
                    audit(d2, "PASSWORD_CHANGED")
                flash("Password changed.", "ok")
                return redirect("/home")
        elif act == "signature":
            f = request.files.get("sig")
            try:
                if not f:
                    raise ValueError("Choose an image file.")
                img = Image.open(io.BytesIO(f.read()))
                if img.format not in ("PNG", "JPEG"):
                    raise ValueError("Signature must be a PNG or JPEG picture.")
                img.load()
                if max(img.size) > 3000 or min(img.size) < 40:
                    raise ValueError("Picture size is unusable (between 40 and 3000 pixels, please).")
                buf = io.BytesIO()
                img.convert("RGBA").save(buf, "PNG")           # re-encoded: strips hidden data
                sha = hashlib.sha256(buf.getvalue()).hexdigest()
                name = sha[:24] + ".png"
                with open(os.path.join(current_app.config["SIGS_DIR"], name), "wb") as fh:
                    fh.write(buf.getvalue())
                with tx() as d2:
                    d2.execute("INSERT INTO user_signatures(user_id,file,sha256,uploaded_at) VALUES(?,?,?,?)",
                               (g.user["id"], name, sha, now()))
                    audit(d2, "SIGNATURE_UPLOADED", "", f"sha256 {sha[:16]}")
                flash("Signature saved. It will be placed on documents you sign.", "ok")
            except Exception as e:
                flash(str(e) if isinstance(e, ValueError) else "That file is not a valid picture.", "err")
        return redirect("/me")
    return render_template("me.html", sig=current_signature(db, g.user["id"]))


@bp.get("/sig/<name>")
@login_required
def sig_file(name):
    if "/" in name or "\\" in name or not name.endswith(".png"):
        abort(404)
    return send_from_directory(current_app.config["SIGS_DIR"], name, mimetype="image/png")
