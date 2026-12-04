"""Daily observation counts. Each reading belongs to one inward sample (MLT) or water sampling entry.
Readings are append-only: a re-test or re-sample is a NEW line with its reason, next to the earlier ones."""
import json
from datetime import date
from flask import Blueprint, abort, flash, g, redirect, render_template, request
from .db import audit, get_db, now, tx
from .defs import UNITS
from .security import login_required

bp = Blueprint("obs", __name__)
ROLES_ALLOWED = ("qc_manager", "microbiologist")
KINDS = ("Initial", "Re-test", "Re-sample")


def count_value(v):
    v = (v or "").strip()
    if v.upper() in ("TNTC", "TMTC"):
        return float("inf")
    if v.lower() in ("", "nil", "no growth", "na"):
        return 0
    try:
        n = float(v.lstrip("< "))
    except ValueError:
        return None
    return n if 0 <= n < float("inf") else None


def limits(doc_type, data):
    if doc_type == "water_sampling":
        return (500 if data.get("water_type") == "Raw Water" else 100), None
    return 100, 10


def _sources(db):
    out = {}
    for r in db.execute("SELECT * FROM records WHERE voided=0 AND ((doc_type='mlt_inward' AND ar_no IS NOT NULL) "
                        "OR (doc_type='water_sampling' AND stage_idx>=1)) ORDER BY id DESC"):
        data = json.loads(r["data_json"])
        if r["doc_type"] == "mlt_inward":
            name = " · ".join(x for x in (r["ar_no"], data.get("product"), data.get("batch_no"), data.get("sample_type")) if x)
        else:
            name = " · ".join(x for x in (r["ref_no"], "Water", data.get("point"), data.get("water_type"), data.get("date")) if x)
        out[r["ref_no"]] = dict(rec=r, data=data, name=name)
    return out


@bp.route("/observations", methods=["GET", "POST"])
@login_required
def observations():
    if g.user["role"] not in ROLES_ALLOWED:
        abort(404)
    db = get_db()
    src = _sources(db)
    unit = request.args.get("unit", "")
    if request.method == "POST":
        f = request.form
        ref, kind, reason = f.get("ref"), f.get("kind"), f.get("reason", "").strip()
        tbc, tymc = f.get("tbc", "").strip(), f.get("tymc", "").strip()
        err = None
        try:
            if date.fromisoformat(f.get("obs_date", "")) > date.today():
                err = "The reading date cannot be in the future."
        except ValueError:
            err = "Enter the reading date."
        if ref not in src or kind not in KINDS:
            err = "Choose the sample and the type of reading."
        elif not tbc or count_value(tbc) is None or count_value(tymc) is None:
            err = "Counts must be a number, <10, Nil or TNTC (TBC is required)."
        elif kind != "Initial" and len(reason) < 10:
            err = "Write why it was re-tested or re-sampled (at least 10 characters)."
        if err:
            flash(err, "err")
        else:
            with tx() as db2:
                db2.execute("INSERT INTO observations(ref_no,obs_date,kind,tbc,tymc,reason,by_user,at) VALUES(?,?,?,?,?,?,?,?)",
                            (ref, f["obs_date"], kind, tbc, tymc, reason, g.user["username"], now()))
                audit(db2, "OBSERVATION_ADDED", ref, f"{f['obs_date']} {kind}: TBC {tbc}, TYMC {tymc or '-'}; {reason}")
            flash("Reading saved.", "ok")
        return redirect("/observations")
    rows = []
    for o in db.execute("SELECT * FROM observations ORDER BY id DESC"):
        s = src.get(o["ref_no"])
        if not s or (unit and s["rec"]["unit"] != unit):
            continue
        a, b = limits(s["rec"]["doc_type"], s["data"])
        high = (count_value(o["tbc"]) or 0) > a or (b is not None and (count_value(o["tymc"]) or 0) > b)
        rows.append(dict(o=o, s=s, high=high))
    return render_template("observations.html", src=src, rows=rows, unit=unit, KINDS=KINDS, today=date.today().isoformat())


def high_readings(db, ref, doc_type, data):
    a, b = limits(doc_type, data)
    return sum(1 for o in db.execute("SELECT tbc,tymc FROM observations WHERE ref_no=?", (ref,))
               if (count_value(o["tbc"]) or 0) > a or (b is not None and (count_value(o["tymc"]) or 0) > b))
