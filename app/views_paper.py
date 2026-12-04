"""Records that were first made on paper. They are typed in later and ALWAYS shown as such:
names are kept as written on the paper, no electronic signature is created, the real entry
date is stored, and a second person verifies each row against the paper."""
import io, json, zipfile
from datetime import date, datetime
from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file
from openpyxl import Workbook, load_workbook
from .db import audit, get_db, now, tx
from .defs import UNITS
from .security import can, login_required, visible_units
from .views_docs import _sign_check, type_or_404

bp = Blueprint("paper", __name__)


def _columns(d):
    head = [("activity_date", "Date on paper (dd/mm/yyyy) *"), ("paper_ref", "Paper file / page reference *"),
            ("done_by", "Done by (as written) *"), ("checked_by", "Checked by (as written)")]
    if not d.get("log"):
        head.append(("ar_no", "A.R. No. (as written)"))
    return head + [(f["key"], f["label"].split(" (required")[0]) for f in d["fields"] if f["type"] != "link"]


def _roles(d):
    acts = [s["key"] for s in d["stages"] if s["key"] != "request"]
    may = g.user["role"] != "unit" and any(can(g.user, d["key"], a) for a in acts)
    return may, g.user["role"] != "unit" and can(g.user, d["key"], d["stages"][-1]["key"])


def _units(d):
    return visible_units(g.user) if d.get("unit_scoped", True) else ["OWN"]


@bp.get("/paper/<key>/template.xlsx")
@login_required
def template(key):
    d = type_or_404(get_db(), key)
    wb = Workbook()
    ws = wb.active
    ws.title = "Paper"
    for i, (_k, label) in enumerate(_columns(d), 1):
        c = ws.cell(1, i, label)
        ws.column_dimensions[c.column_letter].width = 26
        for row in range(2, 502):
            ws.cell(row, i).number_format = "@"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"paper_records_{key}.xlsx")


def _read(d, blob):
    cols = _columns(d)
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            if sum(i.file_size for i in z.infolist()) > 20 * 1024 * 1024:
                return [], ["That workbook is too large."]
        it = load_workbook(io.BytesIO(blob), data_only=True, read_only=True).worksheets[0].iter_rows(values_only=True, max_row=502)
        head = [str(x or "").strip() for x in next(it, [])]
        missing = [label for _k, label in cols[:3] if label not in head]
        if missing:
            return [], ["Missing column headings: " + ", ".join(missing)]
        rows, errors = [], []
        for n, line in enumerate(it, 2):
            row = {}
            for k, label in cols:
                i = head.index(label) if label in head else None
                v = line[i] if i is not None and i < len(line) else None
                if isinstance(v, (date, datetime)):
                    v = v.strftime("%d/%m/%Y")
                row[k] = "" if v is None else str(v).strip()
            if not any(row.values()):
                continue
            try:
                when = datetime.strptime(row["activity_date"], "%d/%m/%Y").date()
                if when > date.today():
                    raise ValueError
                row["activity_date"] = when.isoformat()
            except ValueError:
                errors.append(f"Row {n}: date must be dd/mm/yyyy and not in the future")
            if not row["paper_ref"] or not row["done_by"]:
                errors.append(f"Row {n}: paper reference and 'Done by' are needed")
            rows.append(row)
        return rows, errors or ([] if rows else ["The sheet has no filled rows."])
    except Exception:
        return [], ["That is not a readable .xlsx file."]


@bp.route("/paper/<key>", methods=["GET", "POST"])
@login_required
def paper(key):
    db = get_db()
    d = type_or_404(db, key)
    units = _units(d)
    if not units:
        abort(404)
    may_enter, may_verify = _roles(d)
    if request.method == "POST":
        act = request.form.get("act")
        if act == "upload" and may_enter:
            unit = request.form.get("unit") if d.get("unit_scoped", True) else "OWN"
            if unit not in units:
                abort(403)
            f = request.files.get("file")
            rows, errors = _read(d, f.read() if f else b"")
            if errors:
                flash("Nothing was saved.", "err")
                for e in errors[:20]:
                    flash(e, "err")
            else:
                added = 0
                with tx() as db2:
                    for row in rows:
                        blob = json.dumps(row, sort_keys=True)
                        if db2.execute("SELECT 1 FROM paper_records WHERE doc_type=? AND unit=? AND data_json=?", (key, unit, blob)).fetchone():
                            continue
                        db2.execute("INSERT INTO paper_records(doc_type,unit,activity_date,data_json,entered_by,entered_at) VALUES(?,?,?,?,?,?)",
                                    (key, unit, row["activity_date"], blob, g.user["username"], now()))
                        added += 1
                    audit(db2, "PAPER_IMPORTED", key, f"{added} rows, {UNITS[unit]['name']}, file {f.filename[:80]}")
                flash(f"{added} paper record(s) added, waiting for verification. {len(rows) - added} already present.", "ok")
        elif act in ("verify", "discard"):
            ids = [int(x) for x in request.form.getlist("pick") if x.isdigit()]
            err = None
            if act == "verify":
                if not may_verify:
                    abort(403)
                err, _sig = _sign_check(db, request.form.get("password"))
                if not request.form.get("confirm"):
                    err = err or "Tick the confirmation."
            elif not may_enter:
                abort(403)
            if err or not ids:
                flash(err or "Tick at least one row.", "err")
            else:
                done = 0
                with tx() as db2:
                    for i in ids:
                        r = db2.execute("SELECT * FROM paper_records WHERE id=? AND doc_type=? AND verified_by IS NULL", (i, key)).fetchone()
                        if not r or r["unit"] not in units:
                            continue
                        if act == "verify" and r["entered_by"] != g.user["username"]:
                            db2.execute("UPDATE paper_records SET verified_by=?, verified_at=? WHERE id=?", (g.user["username"], now(), i))
                            audit(db2, "PAPER_VERIFIED", key, f"row {i} checked against paper")
                            done += 1
                        elif act == "discard":
                            db2.execute("DELETE FROM paper_records WHERE id=?", (i,))
                            audit(db2, "PAPER_DISCARDED", key, f"unverified row {i}: {r['data_json']}")
                            done += 1
                flash(f"{done} row(s) {'verified' if act == 'verify' else 'discarded'}." +
                      (" You cannot verify rows you typed yourself." if act == "verify" and done < len(ids) else ""), "ok")
        else:
            abort(403)
        return redirect(f"/paper/{key}")
    marks = ",".join("?" * len(units))
    only = " AND verified_by IS NOT NULL" if g.user["role"] == "unit" else ""
    rows = [dict(r=r, data=json.loads(r["data_json"])) for r in db.execute(
        f"SELECT * FROM paper_records WHERE doc_type=? AND unit IN ({marks}){only} ORDER BY activity_date, id", [key] + units)]
    return render_template("paper.html", d=d, rows=rows, cols=_columns(d), units=units, may_enter=may_enter, may_verify=may_verify)
