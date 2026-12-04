"""Who is logged in, what they may do, which units they may see. All checks run on the server."""
import re
from functools import wraps
from flask import g, abort, redirect, session
from .db import get_db
from .defs import INTERNAL, UNITS


def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        g.user = get_db().execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
        if g.user is None:
            session.clear()


def can(user, resource, action):
    """Permission matrix lookup (the Administrator edits the matrix)."""
    if user is None:
        return False
    r = get_db().execute("SELECT allowed FROM perms WHERE role=? AND resource=? AND action=?",
                         (user["role"], resource, action)).fetchone()
    return bool(r and r["allowed"])


def visible_units(user):
    """Internal staff see all units; a unit user sees only their own unit plus any the Administrator granted."""
    if user["role"] in INTERNAL:
        return list(UNITS)
    rows = get_db().execute("SELECT unit FROM user_unit_access WHERE user_id=?", (user["id"],)).fetchall()
    return sorted(({user["unit"]} | {r["unit"] for r in rows}) - {None})


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if g.get("user") is None:
            return redirect("/login")
        return f(*a, **k)
    return w


def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if g.get("user") is None:
            return redirect("/login")
        if g.user["role"] != "administrator":
            abort(403)
        return f(*a, **k)
    return w


def pw_problem(pw):
    if len(pw) < 8:
        return "Password must be at least 8 characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "Password must contain letters and at least one digit."
    return None
