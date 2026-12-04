"""Small task groups for quick coordination. NOT a quality record: a group can be deleted with its files."""
import json, os, re, secrets, shutil
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file
from markupsafe import Markup, escape
from . import docs
from .db import audit, get_db, now, tx
from .security import can, login_required, visible_units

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
    return render_template("chat.html", mine=_mine(db), gr=None, may_create=g.user["role"] in CREATORS)


def _mine(db):
    return db.execute("SELECT g.*, (SELECT COUNT(*) FROM chat_messages x WHERE x.group_id=g.id AND x.id>m.last_read AND x.user_id!=m.user_id) unread "
                      "FROM chat_groups g JOIN chat_members m ON m.group_id=g.id WHERE m.user_id=? ORDER BY unread DESC, g.id DESC", (g.user["id"],)).fetchall()


TOKEN = re.compile(r"(@[a-z0-9_.-]+|REC-\d{4}-\d{3,6}|#[a-z0-9_]+)", re.I)


def render_body(db, text):
    """Turn @name, a record reference and #logbook into highlights and links. Everything else is escaped."""
    out = []
    for i, part in enumerate(TOKEN.split(text)):
        if not i % 2:
            out.append(escape(part))
            continue
        html = escape(part)
        if part.startswith("@"):
            html = Markup('<span class="mention">%s</span>') % part
        elif part.startswith("#"):
            d = docs.get_type(db, part[1:].lower())
            if d and can(g.user, d["key"], "view"):
                html = Markup('<a class="ref" href="/doc/%s">#%s</a>') % (d["key"], d["title"])
        else:
            r = db.execute("SELECT * FROM records WHERE ref_no=? AND voided=0", (part.upper(),)).fetchone()
            if r and r["unit"] in visible_units(g.user) and can(g.user, r["doc_type"], "view"):
                html = Markup('<a class="ref" href="/rec/%d">%s</a>') % (r["id"], r["ar_no"] or r["ref_no"])
        out.append(html)
    return Markup("").join(out)


def _messages(db, gid):
    msgs = [dict(m, html=render_body(db, m["body"])) for m in db.execute(
        "SELECT m.*, u.full_name FROM chat_messages m JOIN users u ON u.id=m.user_id WHERE group_id=? ORDER BY m.id DESC LIMIT 200", (gid,))][::-1]
    if msgs:
        db.execute("UPDATE chat_members SET last_read=? WHERE group_id=? AND user_id=?", (msgs[-1]["id"], gid, g.user["id"]))
    return msgs


@bp.get("/chat/<int:gid>/feed")
@login_required
def feed(gid):
    db = get_db()
    _group(db, gid)
    return render_template("chat_msgs.html", msgs=_messages(db, gid), gr={"id": gid})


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
                            db2.execute("INSERT OR IGNORE INTO chat_members(group_id,user_id,last_read) VALUES(?,?,(SELECT COALESCE(MAX(id),0) FROM chat_messages))", (gid, uid))
                        else:
                            db2.execute("DELETE FROM chat_members WHERE group_id=? AND user_id=?", (gid, uid))
                        audit(db2, "CHAT_MEMBER_" + act.upper(), str(gid), u["username"])
            if act == "delete":
                shutil.rmtree(_dir(gid), ignore_errors=True)
                return redirect("/chat")
        return redirect(f"/chat/{gid}")
    msgs = _messages(db, gid)
    members = db.execute("SELECT u.id, u.full_name, u.username FROM chat_members c JOIN users u ON u.id=c.user_id WHERE group_id=?", (gid,)).fetchall()
    others = db.execute("SELECT id, full_name FROM users WHERE active=1 AND id NOT IN (SELECT user_id FROM chat_members WHERE group_id=?) ORDER BY full_name", (gid,)).fetchall()
    recs, books = [], []
    vu = visible_units(g.user)
    for d in docs.all_types(db):
        if can(g.user, d["key"], "view"):
            books.append((d["key"], d["title"]))
    for r in db.execute("SELECT * FROM records WHERE voided=0 ORDER BY id DESC LIMIT 100"):
        if r["unit"] in vu and can(g.user, r["doc_type"], "view"):
            data = json.loads(r["data_json"])
            recs.append((r["ref_no"], " · ".join(x for x in (r["ar_no"] or r["ref_no"], data.get("product") or r["doc_type"]) if x)))
    return render_template("chat.html", gr=gr, msgs=msgs, members=members, others=others, manager=_manager(gr), mine=_mine(db),
                           recs=recs, books=books, may_create=g.user["role"] in CREATORS)


@bp.get("/chat/<int:gid>/file/<int:mid>")
@login_required
def chat_file(gid, mid):
    db = get_db()
    _group(db, gid)
    m = db.execute("SELECT * FROM chat_messages WHERE id=? AND group_id=? AND file IS NOT NULL", (mid, gid)).fetchone()
    if not m:
        abort(404)
    return send_file(os.path.abspath(os.path.join(_dir(gid), m["file"])), as_attachment=True, download_name=m["file_name"])
