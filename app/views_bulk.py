"""Bulk sample requests from Excel. The unit downloads the sheet, fills one row per sample and uploads it.
The Administrator may replace the sheet with their own design; the column headings in row 1 of the
sheet named 'Samples' (or the first sheet) must stay the same, because the program reads by heading."""
import io, os, zipfile
from datetime import date, datetime
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from . import docs
from .db import audit, get_db, tx
from .defs import UNITS
from .security import admin_required, can, login_required
from .views_auth import current_signature
from .views_docs import _sign_check, type_or_404

bp = Blueprint("bulk", __name__)
MAX_ROWS = 200


def _fields(d):
    return docs.fields_of(d, d["stages"][0]["key"])


def _custom_path(key):
    return os.path.join(current_app.config["DATA_DIR"], f"template_{key}.xlsx")


def _check(d):
    if d.get("log"):
        abort(404)


def make_template(d):
    wb = Workbook()
    ws = wb.active
    ws.title = "Samples"
    for i, f in enumerate(_fields(d), 1):
        c = ws.cell(1, i, f["label"] + (" *" if f.get("required") else ""))
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B6E8A")
        c.alignment = Alignment(wrap_text=True, vertical="center")
        col = c.column_letter
        ws.column_dimensions[col].width = 24
        for row in range(2, MAX_ROWS + 2):
            ws.cell(row, i).number_format = "@"             # keep 10/26 exactly as typed
        if f["type"] == "select":
            dv = DataValidation(type="list", formula1='"%s"' % ",".join(f["options"]), allow_blank=True, showErrorMessage=True)
            ws.add_data_validation(dv)
            dv.add(f"{col}2:{col}{MAX_ROWS + 1}")
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _norm(s):
    return str(s or "").replace("*", "").strip().lower()


def read_rows(d, blob):
    """Return (rows, error). Each row is {field_key: text}."""
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            if sum(i.file_size for i in z.infolist()) > 20 * 1024 * 1024:
                return [], "That workbook is too large."
        wb = load_workbook(io.BytesIO(blob), data_only=True, read_only=True)
        ws = wb["Samples"] if "Samples" in wb.sheetnames else wb.worksheets[0]
        it = ws.iter_rows(values_only=True, max_row=MAX_ROWS + 2)
        head = [_norm(x) for x in next(it, [])]
        pos = {f["key"]: head.index(_norm(f["label"])) for f in _fields(d) if _norm(f["label"]) in head}
        missing = [f["label"] for f in _fields(d) if f.get("required") and f["key"] not in pos]
        if missing:
            return [], "These column headings are missing in row 1: " + ", ".join(missing)
        rows = []
        for line in it:
            row = {}
            for k, i in pos.items():
                v = line[i] if i < len(line) else None
                if isinstance(v, (datetime, date)):
                    v = v.strftime("%d/%m/%Y")
                row[k] = "" if v is None else str(v).strip()
            if any(row.values()):
                rows.append(row)
        if len(rows) > MAX_ROWS:
            return [], f"At most {MAX_ROWS} samples in one upload."
        return rows, None if rows else "The sheet has no filled rows."
    except Exception:
        return [], "That is not a readable .xlsx file."


@bp.get("/doc/<key>/template.xlsx")
@login_required
def template(key):
    d = type_or_404(get_db(), key)
    _check(d)
    p = _custom_path(key)
    return send_file(p if os.path.exists(p) else make_template(d), as_attachment=True, download_name=f"sample_request_{key}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.post("/doc/<key>/template")
@admin_required
def replace_template(key):
    db = get_db()
    d = docs.get_type(db, key)
    if not d:
        abort(404)
    _check(d)
    f = request.files.get("file")
    blob = f.read() if f else b""
    _, err = read_rows(d, blob)
    if err and err != "The sheet has no filled rows.":
        flash(err, "err")
    else:
        with open(_custom_path(key), "wb") as fh:
            fh.write(blob)
        with tx() as db2:
            audit(db2, "TEMPLATE_REPLACED", key, f.filename[:80])
        flash("New request sheet saved. Units will download this one now. (Upload it empty, without sample rows.)", "ok")
    return redirect(f"/doc/{key}/upload")


@bp.route("/doc/<key>/upload", methods=["GET", "POST"])
@login_required
def upload(key):
    db = get_db()
    u = g.user
    d = docs.get_type(db, key)
    if not d or not (can(u, key, "view") or u["role"] == "administrator"):
        abort(404)
    _check(d)
    st = d["stages"][0]
    may = can(u, key, st["key"])
    units = [u["unit"]] if u["role"] == "unit" else list(UNITS)
    if request.method == "POST":
        if not may:
            abort(403)
        unit = request.form.get("unit") or units[0]
        if unit not in units:
            abort(403)
        f = request.files.get("file")
        rows, err = read_rows(d, f.read() if f else b"")
        serr, sig = _sign_check(db, request.form.get("password"))
        errors = [e for e in (err, serr) if e]
        if not request.form.get("confirm"):
            errors.append("Tick the confirmation to sign.")
        cleaned, seen = [], set()
        for n, row in enumerate(rows, 2):
            clean, errs = docs.validate_stage(d, st, row, {}, db)
            dup = docs.find_duplicate(db, d, unit, clean) if not errs else None
            mark = tuple(clean.get(k, "").upper() for k in d.get("unique", []))
            if dup:
                errs.append(f"already requested as {dup}")
            elif mark and mark in seen:
                errs.append("same sample twice in this sheet")
            seen.add(mark)
            errors += [f"Excel row {n}: {e}" for e in errs]
            cleaned.append(clean)
        if not errors:
            with tx() as db2:                                   # all rows are saved, or none
                for clean in cleaned:
                    rid, _ref = docs.create_record(db2, d, unit, u["username"])
                    e = docs.sign_stage(db2, d, rid, st["key"], clean, u, sig)
                    if e:
                        raise RuntimeError(e)
                audit(db2, "BULK_REQUEST", key, f"{len(cleaned)} samples; file {f.filename[:80]}")
            flash(f"{len(cleaned)} sample(s) requested and signed. Waiting for acceptance.", "ok")
            return redirect(f"/doc/{key}")
        flash("Nothing was saved. Correct the sheet and upload it again.", "err")
        for e in errors[:30]:
            flash(e, "err")
    return render_template("upload.html", d=d, st=st, units=units, may=may, my_sig=current_signature(db, u["id"]),
                           custom=os.path.exists(_custom_path(key)))
