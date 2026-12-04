"""Alerts: what is waiting for this person (worked out live) and unread chat messages / mentions."""
from flask import Blueprint, g, jsonify, render_template
from . import docs
from .db import get_db
from .security import can, login_required, visible_units

bp = Blueprint("alerts", __name__)


def alerts_for(user):
    db, out = get_db(), []
    vu = visible_units(user)
    if user["role"] != "unit" and vu:
        marks = ",".join("?" * len(vu))
        counts = {(r[0], r[1]): r[2] for r in db.execute(
            f"SELECT doc_type, stage_idx, COUNT(*) FROM records WHERE voided=0 AND locked=0 AND unit IN ({marks}) GROUP BY doc_type, stage_idx", vu)}
        for d in docs.all_types(db):
            for i, s in enumerate(d["stages"]):
                n = counts.get((d["key"], i), 0)
                if n and i and can(user, d["key"], s["key"]):
                    link = f"/doc/{d['key']}/bulk/{s['key']}" if s["key"] in ("receive", "check") else f"/doc/{d['key']}?stage={i}"
                    out.append(dict(n=n, text=f"{d['title']}: waiting for {s['label'].lower()}", link=link))
    for r in db.execute(
            "SELECT g.id, g.name, COUNT(x.id) n, SUM(x.body LIKE ? OR x.body LIKE '%@all%') mentions FROM chat_members m "
            "JOIN chat_groups g ON g.id=m.group_id JOIN chat_messages x ON x.group_id=g.id AND x.id>m.last_read AND x.user_id!=m.user_id "
            "WHERE m.user_id=? GROUP BY g.id", (f"%@{user['username']}%", user["id"])):
        extra = f" ({r['mentions']} mention you)" if r["mentions"] else ""
        out.insert(0, dict(n=r["n"], text=f"{r['name']}: new messages{extra}", link=f"/chat/{r['id']}"))
    return out


@bp.get("/alerts")
@login_required
def page():
    return render_template("alerts.html", items=alerts_for(g.user))


@bp.get("/alerts.json")
@login_required
def count():
    return jsonify(n=sum(a["n"] for a in alerts_for(g.user)))
