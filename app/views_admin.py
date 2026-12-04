import json, re
from flask import Blueprint, abort, flash, g, redirect, render_template, request
from werkzeug.security import generate_password_hash
from . import docs
from .db import audit, get_db, now, tx, verify_audit_chain
from .defs import MLT_INWARD, ROLES, SYSTEM_ACTIONS, UNITS
from .security import admin_required, can, login_required, pw_problem

bp = Blueprint("admin", __name__)


@bp.get("/admin")
@admin_required
def admin_home():
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM reset_requests WHERE status='OPEN'").fetchone()[0]
    return render_template("admin_home.html", open_resets=n)


@bp.route("/admin/users", methods=["GET", "POST"])
@admin_required
def users():
    db = get_db()
    if request.method == "POST":
        f = request.form
        name, full, role, unit, pw = f.get("username", "").strip().lower(), f.get("full_name", "").strip(), f.get("role"), f.get("unit") or None, f.get("password", "")
        err = None
        if not re.match(r"^[a-z0-9._-]{3,30}$", name):
            err = "Username: 3-30 characters, lowercase letters, digits . _ -"
        elif not full or role not in ROLES:
            err = "Full name and role are required."
        elif role == "unit" and unit not in UNITS:
            err = "A Unit user must belong to a unit."
        elif pw_problem(pw):
            err = pw_problem(pw)
        elif db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            err = "That username already exists."
        if err:
            flash(err, "err")
        else:
            with tx() as d2:
                d2.execute("INSERT INTO users(username,full_name,password_hash,role,unit,must_change,created_at) VALUES(?,?,?,?,?,1,?)",
                           (name, full, generate_password_hash(pw), role, unit if role == "unit" else None, now()))
                audit(d2, "USER_CREATED", name, f"role {role}; unit {unit or '-'}")
            flash(f"User {name} created. They must change the password at first login.", "ok")
        return redirect("/admin/users")
    rows = db.execute("SELECT u.*, (SELECT COUNT(*) FROM user_signatures s WHERE s.user_id=u.id) AS sigs FROM users u ORDER BY role, username").fetchall()
    resets = db.execute("SELECT * FROM reset_requests WHERE status='OPEN' ORDER BY id").fetchall()
    return render_template("admin_users.html", rows=rows, resets=resets)


@bp.route("/admin/users/<int:uid>", methods=["GET", "POST"])
@admin_required
def user_edit(uid):
    db = get_db()
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not u:
        abort(404)
    if request.method == "POST":
        f, act = request.form, request.form.get("act")
        if act == "save":
            role, unit = f.get("role"), f.get("unit") or None
            extra = [x for x in f.getlist("extra") if x in UNITS and x != unit]
            active = 1 if f.get("active") else 0
            admins = db.execute("SELECT COUNT(*) FROM users WHERE role='administrator' AND active=1 AND id!=?", (uid,)).fetchone()[0]
            if role not in ROLES or (role == "unit" and unit not in UNITS):
                flash("Pick a valid role (and a unit for Unit users).", "err")
            elif u["id"] == g.user["id"] and (not active or role != "administrator"):
                flash("You cannot disable or demote your own account.", "err")
            elif u["role"] == "administrator" and (not active or role != "administrator") and admins == 0:
                flash("There must always be one active Administrator.", "err")
            else:
                with tx() as d2:
                    d2.execute("UPDATE users SET role=?, unit=?, full_name=?, active=? WHERE id=?",
                               (role, unit if role == "unit" else None, f.get("full_name", u["full_name"]).strip() or u["full_name"], active, uid))
                    old_rows = d2.execute("SELECT unit FROM user_unit_access WHERE user_id=?", (uid,)).fetchall()
                    d2.execute("DELETE FROM user_unit_access WHERE user_id=?", (uid,))
                    for x in extra:
                        d2.execute("INSERT INTO user_unit_access(user_id,unit) VALUES(?,?)", (uid, x))
                    new_name = f.get("full_name", u["full_name"]).strip() or u["full_name"]
                    old_extra = sorted(x["unit"] for x in old_rows)
                    audit(d2, "USER_CHANGED", u["username"], f"name '{u['full_name']}' -> '{new_name}'; role {u['role']} -> {role}; "
                          f"unit {u['unit'] or '-'} -> {(unit if role == 'unit' else None) or '-'}; active {u['active']} -> {active}; extra units {old_extra} -> {sorted(extra)}")
                flash("Saved.", "ok")
        elif act == "password":
            pw = f.get("password", "")
            if pw_problem(pw):
                flash(pw_problem(pw), "err")
            else:
                with tx() as d2:
                    d2.execute("UPDATE users SET password_hash=?, must_change=1, failed_count=0, locked_until=NULL WHERE id=?",
                               (generate_password_hash(pw), uid))
                    d2.execute("UPDATE reset_requests SET status='DONE', handled_by=?, handled_at=? WHERE status='OPEN' AND who=?",
                               (g.user["username"], now(), u["username"]))
                    audit(d2, "PASSWORD_RESET_BY_ADMIN", u["username"], "temporary password set; change forced at next login")
                flash("Temporary password set. Give it to the user in person.", "ok")
        return redirect(f"/admin/users/{uid}")
    extra = {r["unit"] for r in db.execute("SELECT unit FROM user_unit_access WHERE user_id=?", (uid,))}
    return render_template("admin_user.html", u=u, extra=extra)


@bp.post("/admin/resets/<int:rid>")
@admin_required
def reset_done(rid):
    with tx() as db:
        db.execute("UPDATE reset_requests SET status='DONE', handled_by=?, handled_at=? WHERE id=?", (g.user["username"], now(), rid))
        audit(db, "RESET_REQUEST_CLOSED", str(rid))
    return redirect("/admin/users")


@bp.route("/admin/matrix", methods=["GET", "POST"])
@admin_required
def matrix():
    db = get_db()
    blocks = [dict(res="system", title="System", cols=list(SYSTEM_ACTIONS))]
    for d in docs.all_types(db, active_only=False):
        blocks.append(dict(res=d["key"], title=f"{d['title']}" + ("" if d["_active"] else " (inactive)"),
                           cols=[("view", "View")] + [(s["key"], s["label"]) for s in d["stages"]]))
    if request.method == "POST":
        changes = []
        with tx() as d2:
            for b in blocks:
                for role in ROLES:
                    for act, _ in b["cols"]:
                        new = 1 if request.form.get(f"p|{b['res']}|{role}|{act}") else 0
                        old = d2.execute("SELECT allowed FROM perms WHERE role=? AND resource=? AND action=?", (role, b["res"], act)).fetchone()
                        if role == "administrator" and b["res"] == "system" and act == "audit":
                            new = 1                                   # the Administrator can never lock themselves out of the audit trail
                        if old is None:
                            d2.execute("INSERT INTO perms(role,resource,action,allowed) VALUES(?,?,?,?)", (role, b["res"], act, new))
                        elif old[0] != new:
                            d2.execute("UPDATE perms SET allowed=? WHERE role=? AND resource=? AND action=?", (new, role, b["res"], act))
                            changes.append(f"{role}:{b['res']}.{act} {old[0]}->{new}")
            if changes:
                audit(d2, "PERMISSIONS_CHANGED", "", "; ".join(changes))
        flash(f"Saved. {len(changes)} change(s) recorded in the audit trail." if changes else "No changes.", "ok")
        return redirect("/admin/matrix")
    allowed = {(r["role"], r["resource"], r["action"]) for r in db.execute("SELECT * FROM perms WHERE allowed=1")}
    return render_template("admin_matrix.html", blocks=blocks, allowed=allowed)


EXAMPLE = {
    "key": "temp_rh_log", "sop": 4, "title": "Temperature & Humidity Log", "icon": "🌡️", "unit_scoped": False,
    "stages": [{"key": "entry", "label": "Daily entry", "sign": "Recorded by", "meaning": "I recorded these readings as observed."}],
    "fields": [
        {"key": "area", "label": "Area", "type": "text", "required": True, "stage": "entry"},
        {"key": "temp_c", "label": "Temperature (°C)", "type": "number", "required": True, "stage": "entry"},
        {"key": "rh", "label": "Relative humidity (%)", "type": "number", "required": True, "stage": "entry"}],
    "default_perms": {"analyst": ["view", "entry"], "microbiologist": ["view", "entry"], "qc_manager": ["view"], "administrator": ["view"]},
}


@bp.route("/admin/types", methods=["GET", "POST"])
@admin_required
def types():
    db = get_db()
    text = json.dumps(EXAMPLE, indent=2, ensure_ascii=False)
    if request.method == "POST":
        act = request.form.get("act")
        if act == "toggle":
            key = request.form.get("key")
            r = db.execute("SELECT active FROM doc_types WHERE key=?", (key,)).fetchone()
            if r:
                with tx() as d2:
                    d2.execute("UPDATE doc_types SET active=? WHERE key=?", (0 if r["active"] else 1, key))
                    audit(d2, "DOCTYPE_ACTIVE_CHANGED", key, "deactivated" if r["active"] else "activated")
                flash("Updated. (Documents are only hidden, never deleted.)", "ok")
            return redirect("/admin/types")
        text = request.form.get("definition", "")
        try:
            d = json.loads(text)
        except ValueError as e:
            flash(f"That is not valid JSON: {e}", "err")
            d = None
        if d is not None:
            errs = docs.validate_definition(d)
            if db.execute("SELECT 1 FROM doc_types WHERE key=?", (d.get("key"),)).fetchone():
                errs.append("A document type with this key already exists (editing existing types comes in a later phase).")
            if errs:
                for e in errs:
                    flash(e, "err")
            else:
                with tx() as d2:
                    docs.add_type(d2, d, g.user["username"])
                    audit(d2, "DOCTYPE_ADDED", d["key"], d["title"])
                flash("Document type added. Set who can use it in the permission matrix.", "ok")
                return redirect("/admin/matrix")
    sops = {r["no"]: r["title"] for r in db.execute("SELECT no,title FROM sops")}
    return render_template("admin_types.html", types=docs.all_types(db, active_only=False), text=text, sops=sops)


@bp.route("/admin/counters", methods=["GET", "POST"])
@admin_required
def counters():
    db = get_db()
    if request.method == "POST":
        unit = request.form.get("unit")
        try:
            val = int(request.form.get("last", ""))
        except ValueError:
            val = -1
        cur = (db.execute("SELECT last FROM counters WHERE name=?", ("ar:" + str(unit),)).fetchone() or [0])[0]
        if unit not in UNITS or val < cur or val > 99999:
            flash(f"Enter a whole number that is not lower than the current value ({cur}). Numbers never go backwards.", "err")
        else:
            with tx() as d2:
                d2.execute("INSERT OR IGNORE INTO counters(name,last) VALUES(?,0)", ("ar:" + unit,))
                d2.execute("UPDATE counters SET last=? WHERE name=?", (val, "ar:" + unit))
                audit(d2, "AR_COUNTER_SET", unit, f"last issued serial {cur} -> {val}; next A.R. will be {val + 1}")
            flash(f"{UNITS[unit]['name']}: next A.R. serial will be {val + 1}.", "ok")
        return redirect("/admin/counters")
    rows = []
    for k, v in UNITS.items():
        last = (db.execute("SELECT last FROM counters WHERE name=?", ("ar:" + k,)).fetchone() or [0])[0]
        rows.append(dict(unit=k, name=v["name"], prefix=v["ar"], last=last))
    return render_template("admin_counters.html", rows=rows)


@bp.get("/audit")
@login_required
def audit_view():
    if not can(g.user, "system", "audit"):
        abort(403)
    db = get_db()
    who, act, ref = (request.args.get(k, "").strip() for k in ("user", "action", "ref"))
    q, a = "SELECT * FROM audit_log WHERE 1=1", []
    for col, val in (("username", who), ("action", act.upper()), ("ref", ref)):
        if val:
            q += f" AND {col} LIKE ?"
            a.append(f"%{val}%")
    rows = db.execute(q + " ORDER BY id DESC LIMIT 300", a).fetchall()
    chain = verify_audit_chain(db) if request.args.get("verify") else None
    return render_template("audit.html", rows=rows, who=who, act=act, ref=ref, chain=chain)
