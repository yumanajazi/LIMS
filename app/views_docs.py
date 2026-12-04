import io, json
from datetime import date
from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from werkzeug.security import check_password_hash
from . import docs
from .db import audit, get_db, tx
from .defs import UNITS
from .security import can, login_required, visible_units
from .views_auth import current_signature

bp = Blueprint("docs", __name__)


def type_or_404(db, key):
    d = docs.get_type(db, key)
    if not d or not can(g.user, key, "view"):
        abort(404)                      # hidden, not "forbidden": people cannot learn that it exists
    return d


def rec_or_404(db, rid):
    rec = db.execute("SELECT * FROM records WHERE id=? AND voided=0", (rid,)).fetchone()
    if not rec:
        abort(404)
    d = type_or_404(db, rec["doc_type"])
    if rec["unit"] not in visible_units(g.user):
        abort(404)
    return rec, d


def _in(units):
    return ",".join("?" * len(units))


@bp.get("/home")
@login_required
def home():
    db, u = get_db(), g.user
    vu = visible_units(u)
    cards = []
    for d in docs.all_types(db):
        if not can(u, d["key"], "view"):
            continue
        waiting = 0
        for i, s in enumerate(d["stages"]):
            if can(u, d["key"], s["key"]) and vu:
                waiting += db.execute("SELECT COUNT(*) FROM records WHERE doc_type=? AND voided=0 AND stage_idx=? AND unit IN (%s)" % _in(vu),
                                      [d["key"], i] + vu).fetchone()[0]
        cards.append(dict(d=d, waiting=waiting, can_new=can(u, d["key"], d["stages"][0]["key"])))
    return render_template("home.html", cards=cards, sig=current_signature(db, u["id"]))


@bp.get("/sops")
@login_required
def sops():
    if not can(g.user, "system", "sops"):
        abort(403)
    db = get_db()
    types = {}
    for d in docs.all_types(db):
        if can(g.user, d["key"], "view"):
            types.setdefault(d.get("sop"), []).append(d)
    return render_template("sops.html", rows=db.execute("SELECT * FROM sops ORDER BY no").fetchall(), types=types)


@bp.get("/doc/<key>")
@login_required
def doc_list(key):
    """One wide table per form: every column, filled step by step, with bulk signing where it applies."""
    db = get_db()
    d = type_or_404(db, key)
    vu = visible_units(g.user)
    q = (request.args.get("q") or "").strip().lower()
    staff = g.user["role"] != "unit"
    unit = request.args.get("unit", "") if staff else ""
    stage = request.args.get("stage", "") if staff else ""
    labels = [c["label"] for c in (d.get("master") or docs.default_master(d))]
    cols = d.get("master") or docs.default_master(d)
    recs = db.execute("SELECT * FROM records WHERE doc_type=? AND voided=0 AND unit IN (%s) ORDER BY id DESC" % _in(vu), [key] + vu).fetchall() if vu else []
    filled = {x["rec"]["id"]: x["cells"] for x in docs.master_rows(db, d, vu)[1]}
    rows = []
    for r in recs:
        data = json.loads(r["data_json"]) or (json.loads(r["draft_json"]) if r["draft_json"] else {})
        cells = filled.get(r["id"])
        if cells is None:                                   # draft, not signed yet
            cells = [r["ref_no"] if c["src"] == "ref" else data.get(c["src"][2:], "") if c["src"].startswith("f:") else "" for c in cols]
        blob = " ".join([r["ref_no"], r["ar_no"] or ""] + [str(v) for v in data.values()]).lower()
        if (q and q not in blob) or (unit and r["unit"] != unit) or (stage != "" and str(r["stage_idx"]) != stage):
            continue
        rows.append(dict(r=r, cells=cells, status=docs.status_text(d, r)))
    bulk = [s for i, s in enumerate(d["stages"]) if i and s["key"] in BULK and can(g.user, key, s["key"])]
    waiting = {s["key"]: sum(1 for r in recs if r["stage_idx"] == docs.stage_index(d, s["key"])) for s in bulk}
    return render_template("doc_list.html", d=d, rows=rows, labels=labels, vu=vu, q=q, unit=unit, stage=stage, staff=staff,
                           bulk=bulk, waiting=waiting, can_new=can(g.user, key, d["stages"][0]["key"]))


BULK = ("receive", "check")        # stages that can be signed for many rows at once


@bp.route("/doc/<key>/bulk/<skey>", methods=["GET", "POST"])
@login_required
def bulk_sign(key, skey):
    db = get_db()
    d = type_or_404(db, key)
    st = docs.stage_of(d, skey)
    if not st or skey not in BULK or not can(g.user, key, skey):
        abort(404)
    vu = visible_units(g.user)
    recs = db.execute("SELECT * FROM records WHERE doc_type=? AND voided=0 AND locked=0 AND stage_idx=? AND unit IN (%s) ORDER BY id" % _in(vu),
                      [key, docs.stage_index(d, skey)] + vu).fetchall() if vu else []
    fields = docs.fields_of(d, skey)
    if request.method == "POST":
        picked = {int(x) for x in request.form.getlist("pick") if x.isdigit()}
        err, sig = _sign_check(db, request.form.get("password"))
        if not request.form.get("confirm"):
            err = err or "Tick the confirmation to sign."
        if not picked:
            err = err or "Tick at least one row."
        if err:
            flash(err, "err")
        else:
            done, problems = 0, []
            for r in recs:
                if r["id"] not in picked:
                    continue
                form = {f["key"]: request.form.get(f"{f['key']}__{r['id']}", "") for f in fields}
                clean, errs = docs.validate_stage(d, st, form, json.loads(r["data_json"]), db)
                if not errs:
                    with tx() as db2:
                        e = docs.sign_stage(db2, d, r["id"], skey, clean, g.user, sig)
                    errs = [e] if e else []
                if errs:
                    problems.append(f"{r['ref_no']}: " + "; ".join(errs))
                else:
                    done += 1
            flash(f"{done} row(s) signed.", "ok")
            for p in problems:
                flash(p, "err")
            return redirect(f"/doc/{key}/bulk/{skey}")
    cols = [f for f in d["fields"] if docs.stage_index(d, f["stage"]) < docs.stage_index(d, skey) and not f.get("computed")]
    if d.get("log"):
        cols += [f for f in d["fields"] if f.get("computed")]
    rows = [dict(r=r, data=json.loads(r["data_json"])) for r in recs]
    return render_template("bulk.html", d=d, st=st, rows=rows, cols=cols, fields=fields,
                           defaults={f["key"]: docs.default_value(f) for f in fields})


def _sign_check(db, password):
    """Re-authentication + signature image check. Returns (error, signature_row)."""
    if not check_password_hash(g.user["password_hash"], password or ""):
        with tx() as d2:
            audit(d2, "SIGNATURE_FAILED", "", "wrong password at e-signature")
        return "Electronic signature failed: password incorrect.", None
    sig = current_signature(db, g.user["id"])
    if not sig:
        return "Upload your signature picture first (menu: My account), then sign.", None
    return None, sig


def _form_values(d, skey):
    return {f["key"]: (request.form.get(f["key"]) or "").strip() for f in docs.fields_of(d, skey)}


@bp.route("/doc/<key>/new", methods=["GET", "POST"])
@login_required
def new(key):
    db = get_db()
    d = type_or_404(db, key)
    st = d["stages"][0]
    if not can(g.user, key, st["key"]):
        abort(403)
    if not d.get("unit_scoped", True):
        units = ["OWN"]
    elif g.user["role"] == "unit":
        units = [g.user["unit"]]
    else:
        units = list(UNITS)
    values = {f["key"]: docs.default_value(f) for f in docs.fields_of(d, st["key"])}
    unit = units[0]
    if request.method == "POST":
        unit = request.form.get("unit") or units[0]
        if unit not in units:
            abort(403)
        values = _form_values(d, st["key"])
        if request.form.get("action") == "draft":
            with tx() as db2:
                rid, ref = docs.create_record(db2, d, unit, g.user["username"], draft=values)
                audit(db2, "DRAFT_SAVED", ref, st["label"])
            flash("Draft saved. Nothing is final until you sign.", "ok")
            return redirect(f"/rec/{rid}")
        err, sig = _sign_check(db, request.form.get("password"))
        clean, errs = docs.validate_stage(d, st, values, {}, db)
        if not errs:
            dup = docs.find_duplicate(db, d, unit, clean)
            if dup:
                errs.append(f"Possible duplicate: {dup} already exists for this unit with the same " + "/".join(d["unique"]) + ".")
        if err:
            errs.insert(0, err)
        if not request.form.get("confirm"):
            errs.append("Tick the confirmation to sign.")
        if not errs:
            with tx() as db2:
                rid, ref = docs.create_record(db2, d, unit, g.user["username"])
                e = docs.sign_stage(db2, d, rid, st["key"], clean, g.user, sig)
            flash(f"Submitted and signed. Reference {ref}.", "ok")
            return redirect(f"/rec/{rid}")
        for e in errs:
            flash(e, "err")
    return render_template("doc_new.html", d=d, st=st, values=values, units=units, unit=unit,
                           options=_options(db, d), my_sig=current_signature(db, g.user["id"]))


def _options(db, d):
    return {f["key"]: docs.link_options(db, f["link"]) for f in d["fields"] if f["type"] == "link"}


def _chain(db, rec, data, d):
    """Traceability: entries this record points to, and entries that point to it."""
    uses, used_by = [], []
    for f in d["fields"]:
        if f["type"] == "link" and data.get(f["key"]):
            r = db.execute("SELECT id, ref_no, doc_type, voided FROM records WHERE ref_no=?", (data[f["key"]],)).fetchone()
            if r and not r["voided"]:
                uses.append((f["label"], r))
    vu = visible_units(g.user)
    for r in db.execute("SELECT id, ref_no, doc_type, unit, data_json FROM records WHERE voided=0 AND data_json LIKE ?", (f'%"{rec["ref_no"]}"%',)):
        if r["unit"] in vu and can(g.user, r["doc_type"], "view"):
            used_by.append((docs.get_type(db, r["doc_type"], False)["title"], r))
    return uses, used_by


def _history(db, rec):
    return db.execute("SELECT ts,username,action,detail FROM audit_log WHERE ref=? ORDER BY id", (rec["ref_no"],)).fetchall()


def _obs_count(db, rec):
    if g.user["role"] == "unit":
        return 0
    return db.execute("SELECT COUNT(*) FROM observations WHERE ref_no=?", (rec["ref_no"],)).fetchone()[0]


def render_record(db, rec, d, values=None, errors=None):
    data = json.loads(rec["data_json"])
    sigs = {s["stage"]: s for s in db.execute("SELECT * FROM signatures WHERE record_id=? ORDER BY id", (rec["id"],))}
    stages = []
    for i, s in enumerate(d["stages"]):
        stages.append(dict(s=s, i=i, done=i < rec["stage_idx"], current=i == rec["stage_idx"] and not rec["locked"],
                           sig=sigs.get(s["key"]), fields=docs.fields_of(d, s["key"], include_computed=True)))
    cur = next((x for x in stages if x["current"]), None)
    can_fill = bool(cur and can(g.user, d["key"], cur["s"]["key"]))
    draft = json.loads(rec["draft_json"]) if rec["draft_json"] else {}
    if cur and values is None:
        values = {f["key"]: draft.get(f["key"], docs.default_value(f)) for f in cur["fields"] if not f.get("computed")}
    blocked_sod = bool(cur and any(o in sigs and sigs[o]["username"] == g.user["username"]
                                   for o in cur["s"].get("distinct_from", [])))
    hist = db.execute("SELECT ts,username,action,detail FROM audit_log WHERE ref=? ORDER BY id", (rec["ref_no"],)).fetchall()
    vers = db.execute("SELECT version,label,changed_by,changed_at FROM record_versions WHERE record_id=? ORDER BY version", (rec["id"],)).fetchall()
    return render_template("record.html", rec=rec, d=d, data=data, stages=stages, cur=cur, can_fill=can_fill, values=values or {},
                           draft=bool(draft), sod=blocked_sod, status=docs.status_text(d, rec), hist=hist, vers=vers,
                           my_sig=current_signature(db, g.user["id"]), options=_options(db, d), chain=_chain(db, rec, data, d), obs=_obs_count(db, rec),
                           amended=any(h["action"].startswith("DEVELOPER_") for h in hist))


@bp.get("/rec/<int:rid>/report")
@login_required
def report(rid):
    db = get_db()
    rec, d = rec_or_404(db, rid)
    sigs = {s["stage"]: s for s in db.execute("SELECT * FROM signatures WHERE record_id=? ORDER BY id", (rid,))}
    return render_template("report.html", rec=rec, d=d, data=json.loads(rec["data_json"]), sigs=sigs,
                           amendments=[h for h in _history(db, rec) if h["action"].startswith("DEVELOPER_")])


@bp.get("/rec/<int:rid>")
@login_required
def record(rid):
    db = get_db()
    rec, d = rec_or_404(db, rid)
    return render_record(db, rec, d)


@bp.post("/rec/<int:rid>/stage/<skey>")
@login_required
def stage_post(rid, skey):
    db = get_db()
    rec, d = rec_or_404(db, rid)
    st = docs.stage_of(d, skey)
    if not st:
        abort(404)
    if not can(g.user, d["key"], skey):
        abort(403)
    if rec["locked"] or rec["stage_idx"] != docs.stage_index(d, skey):
        flash("This record is not waiting at that stage.", "err")
        return redirect(f"/rec/{rid}")
    values = _form_values(d, skey)
    if request.form.get("action") == "draft":
        with tx() as db2:
            db2.execute("UPDATE records SET draft_json=? WHERE id=? AND locked=0", (json.dumps(values), rid))
            audit(db2, "DRAFT_SAVED", rec["ref_no"], st["label"])
        flash("Draft saved. Nothing is final until you sign.", "ok")
        return redirect(f"/rec/{rid}")
    err, sig = _sign_check(db, request.form.get("password"))
    clean, errs = docs.validate_stage(d, st, values, json.loads(rec["data_json"]), db)
    if err:
        errs.insert(0, err)
    if not request.form.get("confirm"):
        errs.append("Tick the confirmation to sign.")
    if not errs:
        with tx() as db2:
            err = docs.sign_stage(db2, d, rid, skey, clean, g.user, sig)
        if err:
            errs.append(err)
    if errs:
        for e in errs:
            flash(e, "err")
        return render_record(db, db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone(), d, values=values)
    flash(f"{st['label']} signed.", "ok")
    return redirect(f"/rec/{rid}")


def _master_units(d):
    vu = visible_units(g.user) if d.get("unit_scoped", True) else ["OWN"]
    return [u for u in UNITS if u in vu]


@bp.get("/master/<key>")
@bp.get("/master/<key>/<unit>")
@login_required
def master(key, unit=None):
    db = get_db()
    d = type_or_404(db, key)
    units = _master_units(d)
    if not units:
        abort(404)
    unit = unit or units[0]
    if unit not in units:
        abort(404)
    labels, rows = docs.master_rows(db, d, [unit])
    title = d.get("master_title", "Master: " + d["title"]).format(unit=UNITS[unit]["name"].upper())
    return render_template("master.html", d=d, unit=unit, units=units, labels=labels, rows=rows, title=title)


@bp.get("/master/<key>/<unit>.xlsx")
@login_required
def master_xlsx(key, unit):
    db = get_db()
    d = type_or_404(db, key)
    if unit not in _master_units(d):
        abort(404)
    labels, rows = docs.master_rows(db, d, [unit])
    wb = Workbook()
    ws = wb.active
    ws.title = "Master"
    ws["A1"], ws["A2"] = "RSH WELLNESS PRIVATE LIMITED", d["title"] + " - " + (d.get("doc_no") or "") + " - " + UNITS[unit]["title"]
    ws["A1"].font = Font(bold=True)
    ws.append([])
    ws.append(labels)
    for c in ws[4]:
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True)
    for r in rows:
        out = []
        for v in r["cells"]:
            dt = docs.parse_date(v) if isinstance(v, str) else None
            if isinstance(v, str) and v.startswith(("=", "+", "-", "@")):
                v = "'" + v                       # never let typed text run as an Excel formula
            out.append(dt if dt else v)
        ws.append(out)
        for c in ws[ws.max_row]:
            if isinstance(c.value, date):
                c.number_format = "dd-mm-yyyy"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    with tx() as db2:
        audit(db2, "MASTER_EXPORTED", d["key"], f"{UNITS[unit]['name']}; {len(rows)} rows")
    return send_file(buf, as_attachment=True, download_name=f"master_{key}_{unit}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
