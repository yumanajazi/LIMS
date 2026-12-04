"""Developer control: change anything in the working data from the screen, for genuine mistakes.

Three rules are built in and cannot be switched off:
  1. a written reason is required,
  2. a backup is made automatically BEFORE the change,
  3. the change (old -> new) goes into the normal audit trail that QA and auditors can read.
Removing a record hides it everywhere but keeps it, so it can be restored. The audit trail,
signatures and version history themselves are never edited."""
import json
from contextlib import contextmanager
from flask import abort, current_app, flash, redirect, render_template, request
from werkzeug.security import generate_password_hash
from . import docs
from .backup import make_backup
from .db import _TRIGGERS, audit, commit_version, get_db, now, tx
from .defs import ROLES, UNITS
from .security import pw_problem
from .views_sys import _account, _journal, _session_ok, bp


def _guard(token):
    db = get_db()
    if not _account(db, token):
        abort(404)
    if not _session_ok():
        abort(redirect(f"/x/{token}"))
    return db


class Refuse(Exception):
    pass


@contextmanager
def change(action, ref):
    """Wrap one developer change: reason -> backup -> unlock -> change -> log -> lock again."""
    reason = request.form.get("reason", "").strip()
    if len(reason) < 10:
        raise Refuse("Write the reason for this change (at least 10 characters).")
    path, _sha = make_backup(current_app.config["DB_PATH"], current_app.config["SIGS_DIR"], current_app.config["BACKUP_DIR"])
    detail = []
    with tx() as db:
        db.execute("DROP TRIGGER IF EXISTS rec_locked")       # inside the transaction: a failure puts it back
        yield db, detail
        db.execute("CREATE TRIGGER rec_locked BEFORE UPDATE ON records WHEN OLD.locked=1 BEGIN "
                   "SELECT RAISE(ABORT,'record is complete and locked: it cannot be edited'); END")
        text = f"{'; '.join(detail) or 'no field changed'} | reason: {reason}"
        audit(db, action, ref, text, "developer")
        _journal(db, action, f"{ref}: {text} | backup {path}")
    flash("Done and recorded in the audit trail. A backup was made first.", "ok")


def _snapshot(db, rid, label):
    db.execute("UPDATE records SET version=version+1 WHERE id=?", (rid,))
    commit_version(db, rid, label, "developer")


@bp.get("/x/<token>/data")
def data_home(token):
    db = _guard(token)
    q = request.args.get("q", "").strip().lower()
    recs = [r for r in db.execute("SELECT * FROM records ORDER BY id DESC")
            if not q or q in f"{r['ref_no']} {r['ar_no']} {r['doc_type']} {r['data_json']}".lower()]
    counters = [(k, v["name"], (db.execute("SELECT last FROM counters WHERE name=?", ("ar:" + k,)).fetchone() or [0])[0]) for k, v in UNITS.items()]
    return render_template("dev_home.html", token=token, recs=recs[:300], q=q, counters=counters,
                           users=db.execute("SELECT * FROM users ORDER BY username").fetchall(),
                           types=docs.all_types(db, active_only=False))


@bp.route("/x/<token>/rec/<int:rid>", methods=["GET", "POST"])
def dev_record(token, rid):
    db = _guard(token)
    rec = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    if not rec:
        abort(404)
    d = docs.get_type(db, rec["doc_type"], False)
    data = json.loads(rec["data_json"])
    done = d["stages"][:rec["stage_idx"]]
    if request.method == "POST":
        act, ref = request.form.get("act"), rec["ref_no"]
        try:
            if act == "edit":
                new, errors = dict(data), []
                for st in done:
                    form = {f["key"]: request.form.get(f["key"], "") for f in docs.fields_of(d, st["key"])}
                    clean, errs = docs.validate_stage(d, st, form, new, db)
                    new.update(clean)
                    errors += errs
                if errors:
                    raise Refuse(" ".join(errors))
                with change("DEVELOPER_EDIT", ref) as (d2, detail):
                    detail += [f"{k}: '{data.get(k, '')}' -> '{v}'" for k, v in new.items() if str(data.get(k, "")) != str(v)]
                    d2.execute("UPDATE records SET data_json=? WHERE id=?", (json.dumps(new), rid))
                    _snapshot(d2, rid, "Developer edit")
            elif act == "reopen":
                idx = int(request.form.get("stage", -1))
                if not 0 <= idx < rec["stage_idx"]:
                    raise Refuse("Pick a completed step to reopen.")
                later = {f["key"] for f in d["fields"] if docs.stage_index(d, f["stage"]) >= idx}
                with change("DEVELOPER_REOPEN", ref) as (d2, detail):
                    detail.append(f"reopened at '{d['stages'][idx]['label']}'; values cleared: " +
                                  (", ".join(f"{k}='{v}'" for k, v in data.items() if k in later and v) or "none"))
                    d2.execute("UPDATE records SET stage_idx=?, locked=0, draft_json=?, data_json=? WHERE id=?",
                               (idx, json.dumps({k: v for k, v in data.items() if k in later}),
                                json.dumps({k: v for k, v in data.items() if k not in later}), rid))
                    _snapshot(d2, rid, "Reopened by developer")
            elif act == "remove" and not rec["voided"]:
                free = bool(request.form.get("free_ar")) and rec["ar_no"]
                with change("DEVELOPER_REMOVE", ref) as (d2, detail):
                    detail.append("record removed from all screens" + (f"; A.R. {rec['ar_no']} released" if free else ""))
                    d2.execute("UPDATE records SET voided=1 WHERE id=?", (rid,))
                    if free:
                        d2.execute("UPDATE records SET ar_no=NULL, ar_serial=NULL WHERE id=?", (rid,))
                    _snapshot(d2, rid, "Removed by developer")
            elif act == "restore" and rec["voided"]:
                with change("DEVELOPER_RESTORE", ref) as (d2, detail):
                    detail.append("record restored")
                    d2.execute("UPDATE records SET voided=0 WHERE id=?", (rid,))
                    _snapshot(d2, rid, "Restored by developer")
        except Refuse as e:
            flash(str(e), "err")
        return redirect(f"/x/{token}/rec/{rid}")
    fields = [f for st in done for f in docs.fields_of(d, st["key"])]
    options = {f["key"]: docs.link_options(db, f["link"]) for f in fields if f["type"] == "link"}
    return render_template("dev_record.html", token=token, rec=rec, d=d, data=data, fields=fields, done=done, options=options)


@bp.route("/x/<token>/user/<int:uid>", methods=["GET", "POST"])
def dev_user(token, uid):
    db = _guard(token)
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not u:
        abort(404)
    if request.method == "POST":
        f = request.form
        new = dict(username=f.get("username", "").strip().lower(), full_name=f.get("full_name", "").strip(), role=f.get("role"),
                   unit=(f.get("unit") or None) if f.get("role") == "unit" else None, active=1 if f.get("active") else 0)
        pw = f.get("password", "")
        try:
            if not new["username"] or not new["full_name"] or new["role"] not in ROLES or (new["role"] == "unit" and new["unit"] not in UNITS):
                raise Refuse("Username, name and role (and unit for Unit users) are needed.")
            if db.execute("SELECT 1 FROM users WHERE username=? AND id!=?", (new["username"], uid)).fetchone():
                raise Refuse("That username already exists.")
            if pw and pw_problem(pw):
                raise Refuse(pw_problem(pw))
            with change("DEVELOPER_USER", u["username"]) as (d2, detail):
                detail += [f"{k}: '{u[k]}' -> '{v}'" for k, v in new.items() if u[k] != v]
                d2.execute("UPDATE users SET username=?, full_name=?, role=?, unit=?, active=?, failed_count=0, locked_until=NULL WHERE id=?",
                           (*new.values(), uid))
                if pw:
                    detail.append("temporary password set")
                    d2.execute("UPDATE users SET password_hash=?, must_change=1 WHERE id=?", (generate_password_hash(pw), uid))
        except Refuse as e:
            flash(str(e), "err")
        return redirect(f"/x/{token}/user/{uid}")
    return render_template("dev_user.html", token=token, u=u)


@bp.post("/x/<token>/counter")
def dev_counter(token):
    db = _guard(token)
    unit = request.form.get("unit")
    try:
        val = int(request.form.get("last", ""))
        used = db.execute("SELECT COALESCE(MAX(ar_serial),0) FROM records WHERE unit=?", (unit,)).fetchone()[0]
        if unit not in UNITS or not used <= val <= 99999:
            raise Refuse(f"The number cannot be lower than {used}, which a record still holds. Remove that record and release its number first.")
        old = (db.execute("SELECT last FROM counters WHERE name=?", ("ar:" + unit,)).fetchone() or [0])[0]
        with change("DEVELOPER_COUNTER", unit) as (d2, detail):
            detail.append(f"last A.R. serial {old} -> {val}")
            d2.execute("INSERT OR REPLACE INTO counters(name,last) VALUES(?,?)", ("ar:" + unit, val))
    except ValueError:
        flash("Enter a whole number.", "err")
    except Refuse as e:
        flash(str(e), "err")
    return redirect(f"/x/{token}/data")


@bp.route("/x/<token>/form/<key>", methods=["GET", "POST"])
def dev_form(token, key):
    db = _guard(token)
    row = db.execute("SELECT * FROM doc_types WHERE key=?", (key,)).fetchone()
    if not row:
        abort(404)
    text = json.dumps(json.loads(row["definition"]), indent=2, ensure_ascii=False)
    if request.method == "POST":
        text = request.form.get("definition", "")
        active = 1 if request.form.get("active") else 0
        try:
            d = json.loads(text)
            errs = docs.validate_definition(d)
            if errs or d.get("key") != key:
                raise Refuse("; ".join(errs) or "The key cannot be changed.")
            with change("DEVELOPER_FORM", key) as (d2, detail):
                detail.append(f"form definition changed; active {row['active']} -> {active}; previous definition: {row['definition']}")
                d2.execute("UPDATE doc_types SET title=?, sop_no=?, definition=?, active=?, created_by='developer' WHERE key=?",
                           (d["title"], d.get("sop"), json.dumps(d), active, key))
                docs.ensure_perms(d2, d)
            return redirect(f"/x/{token}/form/{key}")
        except (ValueError, Refuse) as e:
            flash(str(e), "err")
    return render_template("dev_form.html", token=token, key=key, text=text, active=row["active"])


# ---------- no-code editor and data viewer ----------
TYPES = {"text": "Short text", "textarea": "Long text", "number": "Number", "date": "Date", "select": "Choice list"}


def _used_keys(d):
    """Fields the program's rules depend on: they can be renamed but not removed."""
    used = set(d.get("unique", []))
    for s in d["stages"]:
        used |= {s.get("evaluate"), s.get("oos_note")}
    for c in d.get("master") or []:
        if c["src"].startswith("f:"):
            used.add(c["src"][2:])
    for f in d["fields"]:
        used |= {f.get("limit_field"), (f.get("limit_by") or {}).get("field")}
    return used


@bp.route("/x/<token>/edit/<key>", methods=["GET", "POST"])
def dev_edit(token, key):
    db = _guard(token)
    d = docs.get_type(db, key, False)
    if not d:
        abort(404)
    row = db.execute("SELECT active, definition FROM doc_types WHERE key=?", (key,)).fetchone()
    used = _used_keys(d)
    if request.method == "POST":
        f = request.form
        new = json.loads(row["definition"])
        try:
            new["title"] = f.get("title", "").strip() or d["title"]
            new["doc_no"] = f.get("doc_no", "").strip()
            new["effective"] = f.get("effective", "").strip()
            fields = []
            for n, old in enumerate(new["fields"]):
                k = old["key"]
                if f.get(f"del__{k}") and k not in used and not old.get("computed"):
                    continue
                x = dict(old, label=f.get(f"label__{k}", "").strip() or old["label"])
                if not old.get("computed"):
                    x["required"] = bool(f.get(f"req__{k}"))
                if old["type"] == "select":
                    x["options"] = [o.strip() for o in f.get(f"opt__{k}", "").split(",") if o.strip()] or old["options"]
                if old["type"] == "number":
                    lo, hi = f.get(f"min__{k}", "").strip(), f.get(f"max__{k}", "").strip()
                    for name in ("min", "max", "spec"):
                        x.pop(name, None)
                    if lo or hi:
                        x.update(min=float(lo), max=float(hi), spec=f"{lo} to {hi}")
                fields.append((float(f.get(f"order__{k}") or n + 1), n, x))
            new["fields"] = [x for _o, _n, x in sorted(fields, key=lambda t: t[:2])]
            label = f.get("new_label", "").strip()
            if label:
                base = "".join(c if c.isascii() and c.isalnum() else "_" for c in label.lower()).strip("_")[:24] or "field"
                if not base[0].isalpha():
                    base = "f_" + base
                nk, i = base, 2
                while any(x["key"] == nk for x in d["fields"]):
                    nk, i = f"{base}_{i}", i + 1
                stage = f.get("new_stage")
                if stage not in [s["key"] for s in new["stages"]]:
                    raise Refuse("Pick the step for the new column.")
                typ = f.get("new_type") if f.get("new_type") in TYPES else "text"
                x = {"key": nk, "label": label, "type": typ, "stage": stage, "required": bool(f.get("new_req"))}
                if typ == "select":
                    x["options"] = [o.strip() for o in f.get("new_opt", "").split(",") if o.strip()]
                new["fields"].append(x)
                if new.get("master"):
                    new["master"].append({"label": label, "src": "f:" + nk, "stage": stage})
            errs = docs.validate_definition(new)
            if errs:
                raise Refuse("; ".join(errs))
            active = 1 if f.get("active") else 0
            with change("DEVELOPER_FORM", key) as (d2, detail):
                detail.append(f"shown {row['active']} -> {active}; previous definition: {row['definition']}; "
                              f"new definition: {json.dumps(new)}")
                d2.execute("UPDATE doc_types SET title=?, definition=?, active=?, created_by='developer' WHERE key=?",
                           (new["title"], json.dumps(new), active, key))
        except ValueError:
            flash("Limits need both a lowest and a highest number; order must be a number.", "err")
        except Refuse as e:
            flash(str(e), "err")
        return redirect(f"/x/{token}/edit/{key}")
    return render_template("dev_edit.html", token=token, key=key, d=d, used=used, active=row["active"], TYPES=TYPES)


@bp.get("/x/<token>/tables")
def dev_tables(token):
    db = _guard(token)
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    name = request.args.get("t") if request.args.get("t") in names else names[0]
    cur = db.execute(f'SELECT * FROM "{name}" ORDER BY rowid DESC LIMIT 500')
    cols = [c[0] for c in cur.description]
    secret = {"password_hash", "pw_hash", "token_hash"}
    rows = [["hidden" if c in secret or (c == "value" and "coa_key" in tuple(r)) else v for c, v in zip(cols, r)] for r in cur.fetchall()]
    return render_template("dev_tables.html", token=token, names=names, name=name, cols=cols, rows=rows)


@bp.route("/x/<token>/coa", methods=["GET", "POST"])
def dev_coa(token):
    db = _guard(token)
    from .views_coa import setting
    if request.method == "POST":
        url, key = request.form.get("url", "").strip(), request.form.get("key", "").strip()
        try:
            if url and not url.startswith(("http://", "https://")):
                raise Refuse("The address must start with http:// or https://")
            old = setting(db, "coa_url")
            with change("DEVELOPER_COA_LINK", "coa") as (d2, detail):
                detail.append(f"address '{old}' -> '{url}'" + ("; key replaced" if key else ""))
                d2.execute("INSERT OR REPLACE INTO settings(name,value) VALUES('coa_url',?)", (url,))
                if key:
                    d2.execute("INSERT OR REPLACE INTO settings(name,value) VALUES('coa_key',?)", (key,))
        except Refuse as e:
            flash(str(e), "err")
        return redirect(f"/x/{token}/coa")
    return render_template("dev_coa.html", token=token, url=setting(db, "coa_url"), has_key=bool(setting(db, "coa_key")))
