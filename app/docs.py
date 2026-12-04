"""The document engine. Every annexure is a *definition* (fields + stages); this module runs them.

A document moves through ordered stages. Each stage: some role fills fields, then signs
(password re-entry + signature image). When the last stage is signed the record is locked by
the database itself and appears, read-only, in the master data page.
"""
import json, re
from datetime import datetime
from .db import audit, commit_version, next_counter, now, today
from .defs import DOC_TYPES, ROLES, SYSTEM_ACTIONS, SYSTEM_DEFAULTS, UNITS

FIELD_TYPES = {"text", "textarea", "number", "date", "select", "count", "link"}
SLUG = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
COUNT_RE = re.compile(r"^(<\s*\d+(\.\d+)?|\d+(\.\d+)?|No growth|Nil|NA|TNTC|TMTC)$", re.I)


# ---------- definitions ----------
def validate_definition(d):
    errs = []
    if not isinstance(d, dict):
        return ["Definition must be a JSON object."]
    if not SLUG.match(str(d.get("key", ""))):
        errs.append("key must be lowercase letters, digits and _ (2-40 chars, starting with a letter)")
    if not str(d.get("title", "")).strip():
        errs.append("title is required")
    stages = d.get("stages")
    if not isinstance(stages, list) or not stages:
        return errs + ["at least one stage is required"]
    skeys = []
    for s in stages:
        if not isinstance(s, dict) or not SLUG.match(str(s.get("key", ""))) or not s.get("label") or not s.get("sign"):
            errs.append("every stage needs key, label and sign")
        else:
            skeys.append(s["key"])
    if len(set(skeys)) != len(skeys) or "view" in skeys:
        errs.append("stage keys must be unique and not 'view'")
    fkeys = set()
    for f in d.get("fields") or []:
        if not isinstance(f, dict) or not SLUG.match(str(f.get("key", ""))) or not f.get("label"):
            errs.append("every field needs key and label"); continue
        if f["key"] in fkeys:
            errs.append(f"duplicate field {f['key']}")
        fkeys.add(f["key"])
        if f.get("type") not in FIELD_TYPES:
            errs.append(f"field {f['key']}: type must be one of {sorted(FIELD_TYPES)}")
        if f.get("stage") not in skeys:
            errs.append(f"field {f['key']}: stage must be one of {skeys}")
        if f.get("type") == "select" and not f.get("options"):
            errs.append(f"field {f['key']}: select needs options")
    if not d.get("fields"):
        errs.append("at least one field is required")
    return errs


def get_type(db, key, active_only=True):
    r = db.execute("SELECT * FROM doc_types WHERE key=?", (key,)).fetchone()
    if not r or (active_only and not r["active"]):
        return None
    d = json.loads(r["definition"])
    d["_active"] = r["active"]
    return d


def all_types(db, active_only=True):
    q = "SELECT key FROM doc_types" + (" WHERE active=1" if active_only else "") + " ORDER BY sop_no, title"
    return [get_type(db, r["key"], active_only) for r in db.execute(q)]


def stage_index(d, skey):
    return [s["key"] for s in d["stages"]].index(skey)


def stage_of(d, skey):
    return next((s for s in d["stages"] if s["key"] == skey), None)


def fields_of(d, skey, include_computed=False):
    return [f for f in d["fields"] if f["stage"] == skey and (include_computed or not f.get("computed"))]


def status_text(d, rec):
    if rec["stage_idx"] >= len(d["stages"]):
        return "Completed"
    return "Waiting: " + d["stages"][rec["stage_idx"]]["label"]


def ensure_perms(db, d, overwrite=False):
    """Create matrix rows for a document type (existing choices of the Administrator are never overwritten)."""
    dp = d.get("default_perms", {"administrator": ["view"]})
    for role in ROLES:
        for action in ["view"] + [s["key"] for s in d["stages"]]:
            db.execute("INSERT OR IGNORE INTO perms(role,resource,action,allowed) VALUES(?,?,?,?)",
                       (role, d["key"], action, 1 if action in dp.get(role, []) else 0))


def seed_builtin_types(db):
    """Add new built-in forms and refresh old built-in ones (never ones a person has changed)."""
    for d in DOC_TYPES:
        row = db.execute("SELECT created_by, definition FROM doc_types WHERE key=?", (d["key"],)).fetchone()
        if not row:
            add_type(db, d, "system")
        elif row["created_by"] == "system" and row["definition"] != json.dumps(d):
            db.execute("UPDATE doc_types SET title=?, definition=? WHERE key=?", (d["title"], json.dumps(d), d["key"]))
            ensure_perms(db, d)


def add_type(db, d, by):
    db.execute("INSERT INTO doc_types(key,sop_no,title,definition,active,created_by,created_at) VALUES(?,?,?,?,1,?,?)",
               (d["key"], d.get("sop"), d["title"], json.dumps(d), by, now()))
    ensure_perms(db, d)


def seed_system_perms(db):
    for action, _ in SYSTEM_ACTIONS:
        for role in ROLES:
            db.execute("INSERT OR IGNORE INTO perms(role,resource,action,allowed) VALUES(?,?,?,?)",
                       (role, "system", action, 1 if role in SYSTEM_DEFAULTS[action] else 0))


# ---------- validation ----------
def _num(v):
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def parse_date(s):
    try:
        return datetime.strptime(str(s).strip(), "%Y-%m-%d").date()
    except Exception:
        return None


def default_value(f):
    v = f.get("default", "")
    return today().isoformat() if v == "today" else v


def validate_stage(d, st, form, data, db=None):
    """Check the submitted fields of one stage. Returns (clean_values, errors). Nothing is saved here."""
    errs, clean = [], {}
    for f in fields_of(d, st["key"]):
        raw = (form.get(f["key"]) or "").strip()
        lab = f["label"]
        if not raw:
            if f.get("required"):
                errs.append(f"{lab} is required")
            clean[f["key"]] = ""
            continue
        t = f["type"]
        if len(raw) > 1000:
            errs.append(f"{lab} is too long")
        if t == "number":
            try:
                if not 0 <= float(raw) < float("inf"):
                    raise ValueError
            except ValueError:
                errs.append(f"{lab} must be a number (0 or more)")
        elif t == "count":
            if not COUNT_RE.match(raw):
                errs.append(f"{lab}: enter a number, a '<10' style value, TNTC or 'No growth'")
        elif t == "link":
            if db is None or not db.execute("SELECT 1 FROM records WHERE ref_no=? AND doc_type=? AND locked=1 AND voided=0",
                                            (raw, f["link"])).fetchone():
                errs.append(f"{lab}: choose an entry that is already checked")
        elif t == "select":
            if raw not in f["options"]:
                errs.append(f"{lab} must be one of: " + ", ".join(f["options"]))
        elif t == "date":
            dt = parse_date(raw)
            if not dt:
                errs.append(f"{lab} must be a valid date")
            else:
                if dt > today() and not f.get("allow_future"):
                    errs.append(f"{lab} cannot be in the future")
                ref = f.get("after")
                other = parse_date(clean.get(ref) or data.get(ref) or "") if ref else None
                if other and dt < other:
                    lab2 = next((x["label"] for x in d["fields"] if x["key"] == ref), ref)
                    errs.append(f"{lab} cannot be before {lab2}")
        clean[f["key"]] = raw
    ev = st.get("evaluate")
    if ev and not errs:
        merged, reasons = {**data, **clean}, []
        for f in d["fields"]:
            v = str(merged.get(f["key"], "")).strip()
            if not v or f.get("computed"):
                continue
            name = f.get("short", f["label"])
            if f["type"] == "count" and ("limit" in f or "limit_field" in f):
                limit = f.get("limit")
                if "limit_by" in f:
                    limit = f["limit_by"]["map"].get(merged.get(f["limit_by"]["field"]), limit)
                if "limit_field" in f:
                    limit = _num(merged.get(f["limit_field"]))
                if v.upper() in ("TNTC", "TMTC"):
                    reasons.append(f"{name} is {v}")
                elif limit is not None and _num(v.lstrip("< ")) is not None and _num(v.lstrip("< ")) > limit:
                    reasons.append(f"{name} {v} is above the limit {limit:g}")
            if "min" in f and _num(v) is not None and not f["min"] <= _num(v) <= f["max"]:
                reasons.append(f"{name} {v} is outside {f['spec']}")
            if f.get("fail_value") and v == f["fail_value"]:
                reasons.append(f"{name} is {v}")
        if reasons and not clean.get(st.get("oos_note", ""), "").strip():
            errs.append("Out Of Specification (" + "; ".join(reasons) + "). Record the OOS note before signing "
                        "and follow the OOS procedure.")
        clean[ev] = "Does not comply" if reasons else "Complies"
    return clean, errs


# ---------- records ----------
def find_duplicate(db, d, unit, clean):
    keys = d.get("unique")
    if not keys:
        return None
    want = tuple(str(clean.get(k, "")).strip().upper() for k in keys)
    for r in db.execute("SELECT ref_no,data_json FROM records WHERE doc_type=? AND unit=? AND stage_idx>=1 AND voided=0", (d["key"], unit)):
        data = json.loads(r["data_json"])
        if tuple(str(data.get(k, "")).strip().upper() for k in keys) == want:
            return r["ref_no"]
    return None



def create_record(db, d, unit, username, draft=None):
    y = today().year
    ref = f"REC-{y}-{next_counter(db, 'ref:%d' % y):05d}"
    cur = db.execute("INSERT INTO records(doc_type,unit,ref_no,created_by,created_at,version,draft_json) "
                     "VALUES(?,?,?,?,?,1,?)", (d["key"], unit, ref, username, now(), json.dumps(draft) if draft else ""))
    commit_version(db, cur.lastrowid, "Record created", username)
    audit(db, "RECORD_CREATED", ref, f"{d['title']}; {UNITS[unit]['name']}", username)
    return cur.lastrowid, ref


def sign_stage(db, d, rid, skey, clean, user, sig):
    """Sign one stage (call inside tx()). Returns an error text or None."""
    rec = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    idx, st = stage_index(d, skey), stage_of(d, skey)
    if rec["locked"] or rec["stage_idx"] != idx:
        return f"This record is not waiting at '{st['label']}' any more."
    for other in st.get("distinct_from", []):
        if db.execute("SELECT 1 FROM signatures WHERE record_id=? AND stage=? AND username=?",
                      (rid, other, user["username"])).fetchone():
            audit(db, "SEPARATION_OF_DUTIES_BLOCKED", rec["ref_no"], f"{user['username']} tried '{skey}' after '{other}'")
            return "Blocked: the person who signed an earlier stage of this record cannot sign this stage."
    data = json.loads(rec["data_json"])
    data.update(clean)
    source = rec["ref_no"] if rec["doc_type"] == "mlt_inward" and skey == "analysis" else \
        data.get("sampling") if rec["doc_type"] == "water_analysis" and skey == "entry" else None
    if source:
        from .views_obs import high_readings
        note = clean.get("oos_note") or clean.get("remarks")
        n = high_readings(db, source, "mlt_inward" if rec["doc_type"] == "mlt_inward" else "water_sampling",
                          data if rec["doc_type"] == "mlt_inward" else {"water_type": data.get("water_type")})
        if n and not note:
            return f"{n} observation reading(s) for this sample are above the limit. Explain them in the remarks / deviation field."
    ar_no = ar_serial = None
    if st.get("issue_ar"):
        ar_serial = next_counter(db, "ar:" + rec["unit"])      # continuous per unit, never resets
        ar_no = f"{UNITS[rec['unit']]['ar']}/{today():%m-%y}/{ar_serial:04d}"
    new_idx = idx + 1
    done = new_idx >= len(d["stages"])
    db.execute("UPDATE records SET data_json=?, stage_idx=?, draft_json='', version=version+1, locked=?, "
               "ar_no=COALESCE(?,ar_no), ar_serial=COALESCE(?,ar_serial) WHERE id=?",
               (json.dumps(data), new_idx, 1 if done else 0, ar_no, ar_serial, rid))
    v = commit_version(db, rid, f"{st['label']} signed", user["username"])
    db.execute("INSERT INTO signatures(record_id,record_version,stage,username,full_name,meaning,sig_file,sig_sha256,signed_at) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (rid, v, skey, user["username"], user["full_name"], st["meaning"],
                                              sig["file"], sig["sha256"], now()))
    audit(db, "STAGE_SIGNED", rec["ref_no"], f"{st['label']} (version {v})" + (f"; A.R. {ar_no}" if ar_no else ""))
    if done:
        audit(db, "RECORD_COMPLETED", rec["ref_no"], "record locked; now part of master data")
    return None


# ---------- master data ----------
def default_master(d):
    first, last = d["stages"][0]["key"], d["stages"][-1]["key"]
    cols = [{"label": "Ref", "src": "ref", "stage": first}]
    cols += [{"label": f["label"].split(" (required")[0], "src": "f:" + f["key"], "stage": f["stage"]} for f in d["fields"]]
    cols += [{"label": s["sign"], "src": "signer:" + s["key"], "stage": s["key"]} for s in d["stages"]]
    return cols


def link_options(db, key, limit=200):
    """Checked entries of another logbook, for a drop-down: (ref, readable summary)."""
    out = []
    for r in db.execute("SELECT ref_no, data_json FROM records WHERE doc_type=? AND locked=1 AND voided=0 ORDER BY id DESC LIMIT ?", (key, limit)):
        vals = [str(v) for k, v in json.loads(r["data_json"]).items() if v and k not in ("remarks", "result")]
        out.append((r["ref_no"], " · ".join(vals[:4])))
    return out


def master_rows(db, d, units):
    """Read-only master rows. A value appears as soon as the stage that produced it has been signed."""
    cols = d.get("master") or default_master(d)
    recs = db.execute("SELECT * FROM records WHERE doc_type=? AND voided=0 AND stage_idx>=1 AND unit IN (%s) "
                      "ORDER BY unit, ar_serial IS NULL, ar_serial, id" % ",".join("?" * len(units)),
                      [d["key"]] + list(units)).fetchall() if units else []
    out = []
    for r in recs:
        data = json.loads(r["data_json"])
        sig = {s["stage"]: s["full_name"] for s in db.execute("SELECT stage, full_name FROM signatures WHERE record_id=?", (r["id"],))}
        row = []
        for c in cols:
            if r["stage_idx"] <= stage_index(d, c["stage"]):
                row.append("")
                continue
            src = c["src"]
            if src.startswith("f:"):
                v = data.get(src[2:], "")
            elif src == "ar_no":
                v = r["ar_no"] or ""
            elif src == "sr_no":
                v = r["ar_serial"] or ""
            elif src == "ref":
                v = r["ref_no"]
            elif src.startswith("signer:"):
                v = sig.get(src[7:], "")
            elif src.startswith("summary:"):
                names = {f["key"]: f.get("short", f["label"]) for f in d["fields"]}
                vals = {k: data.get(k, "") for k in src[8:].split(",")}
                present = [names[k] + " Present" for k, v2 in vals.items() if v2 == "Present"]
                v = ", ".join(present) if present else ("Absent" if "Absent" in vals.values() else "")
            else:
                v = ""
            row.append(v)
        out.append({"rec": r, "cells": row, "status": status_text(d, r)})
    return [c["label"] for c in cols], out
