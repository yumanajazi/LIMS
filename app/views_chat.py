"""Small task groups for quick coordination. NOT a quality record: a group can be deleted with its files."""
import os, secrets, shutil
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file
from .db import audit, get_db, now, tx
from .security import login_required

bp = Blueprint("chat", __name__)
CREATORS = ("administrator", "qc_manager", "microbiologist")
EXT = {".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".csv", ".txt"}


def _dir(gid):
    return os.path.join(current_app.config["DATA_DIR"], "chat", str(int(gid)))


def _group(db, gid):
    gr = db.execute("SELECT * FROM chat_groups WHERE id=?", (gid,)).fetchone()
    if not gr or not db.execute("SELECT 1 FROM chat_members WHERE group_id=? AND user_id=?", (gid, g.user["id"])).fetchone():
        abort(404)
    return gr


def _manager(gr):
    return gr["created_by"] == g.user["id"]


@bp.route("/chat", methods=["GET", "POST"])
@login_required
def groups():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:60]
        if g.user["role"] not in CREATORS:
            abort(403)
        if not name:
            flash("Give the group a name.", "err")
            return redirect("/chat")
        with tx() as db2:
            gid = db2.execute("INSERT INTO chat_groups(name,created_by,created_at) VALUES(?,?,?)", (name, g.user["id"], now())).lastrowid
            db2.execute("INSERT INTO chat_members(group_id,user_id) VALUES(?,?)", (gid, g.user["id"]))
            audit(db2, "CHAT_GROUP_CREATED", str(gid), name)
        return redirect(f"/chat/{gid}")
    mine = db.execute("SELECT g.* FROM chat_groups g JOIN chat_members m ON m.group_id=g.id WHERE m.user_id=? ORDER BY g.id DESC", (g.user["id"],)).fetchall()
    return render_template("chat.html", mine=mine, gr=None, may_create=g.user["role"] in CREATORS)


@bp.route("/chat/<int:gid>", methods=["GET", "POST"])
@login_required
def group(gid):
    db = get_db()
    gr = _group(db, gid)
    if request.method == "POST":
        act = request.form.get("act")
        if act == "send":
            body = request.form.get("body", "").strip()[:2000]
            f = request.files.get("file")
            stored = original = None
            if f and f.filename:
                ext = os.path.splitext(f.filename)[1].lower()
                if ext not in EXT:
                    flash("Allowed files: " + ", ".join(sorted(EXT)), "err")
                    return redirect(f"/chat/{gid}")
                stored, original = secrets.token_hex(12) + ext, f.filename[:100]
                os.makedirs(_dir(gid), exist_ok=True)
                f.save(os.path.join(_dir(gid), stored))
            if body or stored:
                with tx() as db2:
                    db2.execute("INSERT INTO chat_messages(group_id,user_id,body,file,file_name,at) VALUES(?,?,?,?,?,?)",
                                (gid, g.user["id"], body, stored, original, now()))
        elif act in ("add", "remove", "delete"):
            if not _manager(gr):
                abort(403)
            with tx() as db2:
                if act == "delete":
                    db2.execute("DELETE FROM chat_messages WHERE group_id=?", (gid,))
                    db2.execute("DELETE FROM chat_members WHERE group_id=?", (gid,))
                    db2.execute("DELETE FROM chat_groups WHERE id=?", (gid,))
                    audit(db2, "CHAT_GROUP_DELETED", str(gid), gr["name"])
                else:
                    uid = int(request.form.get("user") or 0)
                    u = db2.execute("SELECT username FROM users WHERE id=? AND active=1", (uid,)).fetchone()
                    if u and uid != gr["created_by"]:
                        if act == "add":
                            db2.execute("INSERT OR IGNORE INTO chat_members(group_id,user_id) VALUES(?,?)", (gid, uid))
                        else:
                            db2.execute("DELETE FROM chat_members WHERE group_id=? AND user_id=?", (gid, uid))
                        audit(db2, "CHAT_MEMBER_" + act.upper(), str(gid), u["username"])
            if act == "delete":
                shutil.rmtree(_dir(gid), ignore_errors=True)
                return redirect("/chat")
        return redirect(f"/chat/{gid}")
    msgs = db.execute("SELECT m.*, u.full_name FROM chat_messages m JOIN users u ON u.id=m.user_id WHERE group_id=? ORDER BY m.id", (gid,)).fetchall()
    members = db.execute("SELECT u.id, u.full_name FROM chat_members c JOIN users u ON u.id=c.user_id WHERE group_id=?", (gid,)).fetchall()
    others = db.execute("SELECT id, full_name FROM users WHERE active=1 AND id NOT IN (SELECT user_id FROM chat_members WHERE group_id=?) ORDER BY full_name", (gid,)).fetchall()
    return render_template("chat.html", gr=gr, msgs=msgs, members=members, others=others, manager=_manager(gr))


@bp.get("/chat/<int:gid>/file/<int:mid>")
@login_required
def chat_file(gid, mid):
    db = get_db()
    _group(db, gid)
    m = db.execute("SELECT * FROM chat_messages WHERE id=? AND group_id=? AND file IS NOT NULL", (mid, gid)).fetchone()
    if not m:
        abort(404)
    return send_file(os.path.abspath(os.path.join(_dir(gid), m["file"])), as_attachment=True, download_name=m["file_name"])
