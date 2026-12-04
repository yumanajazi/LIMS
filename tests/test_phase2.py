"""Phase 2 checks. Run:  python tests/test_phase2.py"""
import hashlib, io, json, os, re, sqlite3, sys, tempfile, zipfile
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from PIL import Image
from werkzeug.security import generate_password_hash
from app import create_app, docs
from app.db import connect, now, verify_audit_chain
from app.demo import DEMO_PASSWORD as PW, seed_demo

D = lambda n: (date.today() - timedelta(days=n)).isoformat()
DATA = tempfile.mkdtemp()
app = create_app(DATA)
with app.app_context():
    seed_demo()
failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"   [{extra}]" if (extra and not cond) else ""))
    failed += 0 if cond else 1


class U:
    def __init__(self, name=None, pw=PW):
        self.c = app.test_client()
        self.t = None
        if name:
            self.login(name, pw)

    def token(self):
        if not self.t:
            r = self.c.get("/me")
            if r.status_code == 302:
                r = self.c.get("/login")
            self.t = re.search(r'name="_csrf" value="([^"]+)"', r.get_data(as_text=True)).group(1)
        return self.t

    def login(self, name, pw=PW):
        r = self.c.post("/login", data={"_csrf": self.token(), "username": name, "password": pw})
        self.t = None
        return r

    def get(self, url):
        return self.c.get(url)

    def post(self, url, data=None, **kw):
        d = dict(data or {})
        d["_csrf"] = self.token()
        return self.c.post(url, data=d, follow_redirects=kw.pop("follow", True), **kw)


def txt(r):
    return r.get_data(as_text=True).replace("&#39;", "'")


def con():
    return sqlite3.connect(os.path.join(DATA, "micro.db"))


def audit_actions():
    return {r[0] for r in con().execute("SELECT action FROM audit_log")}


with app.app_context():
    from app.db import get_db as _g, tx as _tx
    from app.demo import add_signature, make_signature_png
    with _tx() as _d:
        _c = _d.execute("INSERT INTO users(username,full_name,password_hash,role,created_at) VALUES('analyst2','Ravi Analyst',?,'analyst',?)", (generate_password_hash(PW), now()))
        add_signature(_d, _c.lastrowid, make_signature_png("Ravi"))
adm, micro, qcm, ana, ana2 = U("admin"), U("micro"), U("qcm"), U("analyst"), U("analyst2")
u1, u2, own = U("unit01"), U("unit02"), U("own")

good = dict(unit="UNIT01", product="Face Cream", sample_type="Finished Goods", batch_no="BT-100", sku="100 ml", mfg="10/26", exp="12/29",
            sample_sub_by="Somveer", remarks="", password=PW, confirm="1", action="sign")
u1.post("/doc/mlt_inward/new", good)

# ---------------- Phase 2
with app.app_context():
    keys = [t["key"] for t in docs.all_types(_g())]
    bad_defs = [k for k in keys if docs.validate_definition(docs.get_type(_g(), k))]
check("all forms and logbooks have valid definitions", not bad_defs and len(keys) > 50, f"{len(keys)} {bad_defs}")
pages = [f"/doc/{k}{x}" for k in keys for x in ("", "/new")] + [f"/master/{k}" for k in keys]
broken = [p for p in pages if micro.get(p).status_code >= 500]
check("every logbook page opens", not broken, str(broken[:3]))

from app.views_bulk import make_template
def sheet(rows):
    with app.app_context():
        wb = openpyxl.load_workbook(make_template(docs.get_type(_g(), "mlt_inward")))
    for r in rows:
        wb.active.append(r)
    # append() writes after the pre-formatted rows, so move the data to the top
    wb.active.delete_rows(2, 200)
    b = io.BytesIO(); wb.save(b); b.seek(0); return b
def up(user, blob, **extra):
    return user.c.post("/doc/mlt_inward/upload", data={"_csrf": user.token(), "password": PW, "confirm": "1", "file": (blob, "r.xlsx"), **extra},
                       content_type="multipart/form-data", follow_redirects=True)
def count():
    return con().execute("SELECT COUNT(*) FROM records WHERE doc_type='mlt_inward'").fetchone()[0]
row = lambda b: ["Lotion", "Finished Goods", b, "100 ml", "10/26", "12/29", "Somveer", ""]
n = count()
r = up(u1, sheet([row("X1"), ["", "Finished Goods", "X2", "1", "10/26", "12/29", "S", ""]]))
check("one bad Excel row saves nothing", count() == n and "Excel row 3" in txt(r), txt(r)[-600:])
r = up(u1, sheet([row("X1"), row("X2"), row("X3")]))
check("Excel upload creates one signed request per row", count() == n + 3 and "3 sample(s)" in txt(r), txt(r)[-600:])
ids = [x[0] for x in con().execute("SELECT id FROM records WHERE doc_type='mlt_inward' AND stage_idx=1 AND locked=0")]
for who, label in ((adm, "admin"), (qcm, "QC manager"), (ana, "analyst")):
    check(f"{label} cannot accept samples", who.get("/doc/mlt_inward/bulk/receive").status_code == 404)
check("micro cannot record results (analyst only)", micro.post(f"/rec/{ids[0]}/stage/analysis", {}).status_code == 403)
form = {"pick": [str(i) for i in ids], "password": PW, "confirm": "1"}
for i in ids:
    form[f"rec_date__{i}"], form[f"rec_condition__{i}"] = D(0), "Satisfactory"
r = micro.post("/doc/mlt_inward/bulk/receive", form)
check("micro accepts many rows with one signature", f"{len(ids)} row(s) signed" in txt(r), txt(r)[-800:])
res = dict(test_start=D(0), test_end=D(0), method="m", qty_used="10 g", tvc="<10", ym="TNTC", tvc_p1="<10", password=PW, confirm="1", action="sign")
r = ana.post(f"/rec/{ids[0]}/stage/analysis", res)
check("TNTC is treated as out of specification", "Out Of Specification" in txt(r))
r = ana.post(f"/rec/{ids[0]}/stage/analysis", dict(res, ym="<10"))
check("<10 plates accepted and pathogens optional", "signed" in txt(r), txt(r)[-500:])
check("unit user gets no stage or unit filter", 'name="stage"' not in txt(u1.get("/doc/mlt_inward")) and "waiting for you" not in txt(u1.get("/home")))

# logbook chain
def last(key):
    return con().execute("SELECT id, ref_no, locked FROM records WHERE doc_type=? ORDER BY id DESC", (key,)).fetchone()
sig = dict(password=PW, confirm="1", action="sign")
ana.post("/doc/autoclave_use/new", dict(date=D(0), load="Media", cycle="1", start="9", end="10", hold="15m", set="121", indicator="Pass", **sig))
rid, ac, _ = last("autoclave_use")
mp = dict(date=D(0), media="SCDA", maker="H", batch="B1", expiry="2030-01-01", qty="500", autoclave=ac, **sig)
r = ana.post("/doc/media_prep/new", mp)
check("cannot link an unchecked entry", "already checked" in txt(r))
r = micro.post("/doc/autoclave_use/bulk/check", {"pick": [str(rid)], "password": PW, "confirm": "1"})
check("logbook entry checked by a second person", last("autoclave_use")[2] == 1, txt(r)[-500:])
ana.post("/doc/media_prep/new", mp)
mid = last("media_prep")[0]
check("linked records show both ways", "Used by" in txt(micro.get(f"/rec/{rid}")) and ac in txt(micro.get(f"/rec/{mid}")))
r = ana.post("/doc/temp_rh/new", dict(date=D(0), shift="AM", temp="27", rh="50", **sig))
check("temperature above SOP limit needs a remark", "Out Of Specification" in txt(r))

# user change audit
uid = con().execute("SELECT id FROM users WHERE username='analyst2'").fetchone()[0]
adm.post(f"/admin/users/{uid}", {"act": "save", "role": "analyst", "full_name": "Ravi Kumar", "active": "1"})
check("name change is in the audit trail (old -> new)", con().execute("SELECT 1 FROM audit_log WHERE detail LIKE ?", ("%'Ravi Analyst' -> 'Ravi Kumar'%",)).fetchone() is not None)

# developer corrections
import hashlib as _h
with app.app_context():
    with _tx() as _d:
        _d.execute("INSERT OR REPLACE INTO sys_account(id,token_hash,pw_hash,failed) VALUES(1,?,?,0)", (_h.sha256(b"tok").hexdigest(), generate_password_hash("DevPass@12345")))
dev = U()
check("developer data needs developer login", dev.get("/x/tok/data").status_code == 302 and adm.get("/x/tok/data").status_code == 302)
dev.post("/x/tok", {"password": "DevPass@12345"})
locked = last("autoclave_use")[0]
q = lambda sql: con().execute(sql).fetchone()
dev.post(f"/x/tok/rec/{locked}", {"act": "remove", "reason": ""})
check("no reason, no change", q(f"SELECT voided FROM records WHERE id={locked}")[0] == 0)
fields = dict(date=D(0), load="Glassware", cycle="1", start="9", end="10", hold="15m", set="121", indicator="Pass", remarks="")
dev.post(f"/x/tok/rec/{locked}", dict(fields, act="edit", reason="Wrong load was typed"))
check("developer can correct a locked record, logged old -> new", "Glassware" in q(f"SELECT data_json FROM records WHERE id={locked}")[0] and q("SELECT 1 FROM audit_log WHERE action='DEVELOPER_EDIT' AND detail LIKE '%Media%Glassware%'") is not None)
c0 = con()
try:
    c0.execute(f"UPDATE records SET data_json='{{}}' WHERE id={locked}"); still = False
except sqlite3.DatabaseError:
    still = True
c0.rollback(); c0.close()
check("record lock is back on after the developer change", still)
dev.post(f"/x/tok/rec/{ids[0]}", {"act": "reopen", "stage": "2", "reason": "Results typed in wrong sample"})
check("developer can reopen a step", q(f"SELECT stage_idx, locked FROM records WHERE id={ids[0]}") == (2, 0))
dev.post(f"/x/tok/rec/{ids[-1]}", {"act": "remove", "free_ar": "1", "reason": "Test entry made by mistake"})
check("removed record is hidden everywhere", micro.get(f"/rec/{ids[-1]}").status_code == 404 and q(f"SELECT voided, ar_no FROM records WHERE id={ids[-1]}") == (1, None))
dev.post(f"/x/tok/rec/{ids[-1]}", {"act": "restore", "reason": "Removed the wrong one"})
check("removed record can be restored", micro.get(f"/rec/{ids[-1]}").status_code == 200)
dev.post(f"/x/tok/user/{uid}", {"username": "ravi", "full_name": "Ravi K", "role": "analyst", "active": "1", "reason": "Username was typed wrong"})
check("developer can change a username", q(f"SELECT username FROM users WHERE id={uid}")[0] == "ravi")
check("developer pages open", all(dev.get(p).status_code == 200 for p in ("/x/tok/data", f"/x/tok/rec/{locked}", f"/x/tok/user/{uid}", "/x/tok/form/temp_rh")))
check("report page opens", micro.get(f"/rec/{locked}/report").status_code == 200)
with app.app_context():
    check("audit chain still intact", verify_audit_chain(_g())[0])
dev.get("/x/tok/data")
import json as _j
defn = lambda: _j.loads(q("SELECT definition FROM doc_types WHERE key='temp_rh'")[0])
dev.post("/x/tok/edit/temp_rh", {"title": "Temp and RH", "effective": "01/06/2026", "new_label": "Observed by", "new_type": "text", "new_stage": "entry", "active": "1", "min__temp": "0", "max__temp": "25", "min__rh": "40", "max__rh": "60", "reason": "Match the paper columns"})
check("form edited without code", defn()["title"] == "Temp and RH" and any(f["key"] == "observed_by" for f in defn()["fields"]), str(defn()["title"]))
check("new column appears for users", "Observed by" in txt(ana.get("/doc/temp_rh/new")))
check("data viewer hides password hashes", "scrypt:" not in txt(dev.get("/x/tok/tables?t=users")))
check("editor and viewer need developer login", adm.get("/x/tok/edit/temp_rh").status_code == 302 and adm.get("/x/tok/tables").status_code == 302)
rid3 = ids[1]
ref3 = q(f"SELECT ref_no FROM records WHERE id={rid3}")[0]
for who in (u1, ana, adm):
    check("observations hidden from others", who.get("/observations").status_code == 404)
ob = dict(ref=ref3, obs_date=D(0), kind="Initial", tbc="250", tymc="<10", reason="")
micro.post("/observations", ob)
micro.post("/observations", dict(ob, kind="Re-test", tbc="<10"))
check("re-test needs a reason", q("SELECT COUNT(*) FROM observations")[0] == 1)
check("observation page opens for QC", "Above limit" in txt(qcm.get("/observations")))
r = ana.post(f"/rec/{rid3}/stage/analysis", dict(res, ym="<10"))
check("high reading must be explained before the result is signed", "above the limit" in txt(r))
r = ana.post(f"/rec/{rid3}/stage/analysis", dict(res, ym="<10", oos_note="Initial count high; investigation DEV-1"))
check("signed once explained", "signed" in txt(r), txt(r)[-400:])
micro.post("/chat", {"name": "Retest task"})
gid = q("SELECT id FROM chat_groups")[0]
check("non-member cannot open a group", ana.get(f"/chat/{gid}").status_code == 404)
micro.post(f"/chat/{gid}", {"act": "add", "user": str(q("SELECT id FROM users WHERE username='analyst'")[0])})
ana.c.post(f"/chat/{gid}", data={"_csrf": ana.token(), "act": "send", "body": "photo", "file": (io.BytesIO(b"x"), "a.png")}, content_type="multipart/form-data")
mid = q("SELECT id FROM chat_messages")[0]
check("member can send and download a file", micro.get(f"/chat/{gid}/file/{mid}").data == b"x")
check("member cannot delete the group", ana.post(f"/chat/{gid}", {"act": "delete"}).status_code == 403)
micro.post(f"/chat/{gid}", {"act": "delete"})
check("creator deletes group with messages", q("SELECT COUNT(*) FROM chat_messages")[0] == 0)
print("\nFAILED:", failed)
sys.exit(1 if failed else 0)
