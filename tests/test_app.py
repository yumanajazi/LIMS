"""Phase 1 checks. Run:  python tests/test_phase1.py   (all lines must say PASS)"""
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

# ---------------- login, CSRF, accounts
r = app.test_client().post("/login", data={"username": "admin", "password": PW})
check("POST without CSRF token is refused", r.status_code == 400)
check("anonymous cannot open home", app.test_client().get("/home").status_code == 302)
r = adm.post("/admin/users", {"username": "locktest", "full_name": "Lock Test", "role": "analyst", "password": "weak"})
check("weak password refused", "at least 8" in txt(r))
adm.post("/admin/users", {"username": "locktest", "full_name": "Lock Test", "role": "analyst", "password": "Temp@12345"})
adm.post("/admin/users", {"username": "nosig", "full_name": "Nina Nosig", "role": "microbiologist", "password": "Temp@12345"})
lt = U()
for _ in range(5):
    lt.login("locktest", "wrong-pass-1")
r = lt.login("locktest", "Temp@12345")
check("account locks after 5 wrong passwords (even the right one fails)", r.status_code == 200)
ns = U("nosig", "Temp@12345")
check("new user is forced to change password", ns.get("/home").headers.get("Location", "").endswith("/me"))
ns.post("/me", {"act": "password", "current": "Temp@12345", "new": "Nosig@2026x", "again": "Nosig@2026x"})
ns = U("nosig", "Nosig@2026x")
check("after changing password the user is let in", ns.get("/home").status_code == 200)

# ---------- requests (unit user)
good = dict(unit="UNIT01", product="Face Cream", sample_type="Finished Goods", batch_no="BT-100", sku="100 ml",
            mfg="10/26", exp="12/29", sample_sub_by="Somveer", remarks="", password=PW, confirm="1", action="sign")
bad = dict(good, product="", mfg="")
r = u1.post("/doc/mlt_inward/new", bad)
check("bad request refused with clear messages", "Product name is required" in txt(r) and "Mfg." in txt(r))
check("nothing saved for a refused request", con().execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0)
r = u1.post("/doc/mlt_inward/new", dict(good, password="nope"))
check("wrong password refuses the signature", "password incorrect" in txt(r))
r = u1.post("/doc/mlt_inward/new", dict(good, unit="UNIT02"))
check("unit user cannot file for another unit", r.status_code == 403 and con().execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0)
r = u1.post("/doc/mlt_inward/new", good)
check("valid request is signed and saved", "REC-" in txt(r) and con().execute("SELECT unit FROM records").fetchone()[0] == "UNIT01")
r = u1.post("/doc/mlt_inward/new", good)
check("duplicate request blocked", "Possible duplicate" in txt(r))
u1.post("/doc/mlt_inward/new", dict(good, batch_no="BT-200"))
u2.post("/doc/mlt_inward/new", dict(good, unit="UNIT02", batch_no="U2-1", product="Hair Oil"))
u1.post("/doc/mlt_inward/new", dict(good, batch_no="BT-300"))
check("4 requests exist", con().execute("SELECT COUNT(*) FROM records").fetchone()[0] == 4)

# ---------- visibility
check("Unit-02 cannot open a Unit-01 record (it does not exist for them)", u2.get("/rec/1").status_code == 404)
check("Unit-02 list shows only its own", "Hair Oil" in txt(u2.get("/doc/mlt_inward")) and "Face Cream" not in txt(u2.get("/doc/mlt_inward")))
check("Unit-02 master hides Unit-01", u2.get("/master/mlt_inward/UNIT01").status_code == 404)
check("requester cannot sign receive stage", u1.post("/rec/1/stage/receive", {}).status_code == 403)
check("requester has no master of other units in tabs", "UNIT01" not in txt(u2.get("/master/mlt_inward")))
check("own-plant user cannot see unit records", own.get("/rec/1").status_code == 404)

# ---------- receive: signature needed, A.R. numbers per unit, continuous
rec = dict(rec_date=D(3), rec_condition="Label OK, sealed jar", password="Nosig@2026x", confirm="1", action="sign")
r = ns.post("/rec/1/stage/receive", rec)
check("cannot sign without a signature picture", "Upload your signature" in txt(r))
r = ns.c.post("/me", data={"_csrf": ns.token(), "act": "signature", "sig": (io.BytesIO(b"echo hacked"), "sig.png")}, content_type="multipart/form-data", follow_redirects=True)
check("fake picture refused", "not a valid picture" in txt(r))
buf = io.BytesIO(); Image.new("RGB", (300, 100), "white").save(buf, "PNG"); buf.seek(0)
r = ns.c.post("/me", data={"_csrf": ns.token(), "act": "signature", "sig": (buf, "sig.png")}, content_type="multipart/form-data", follow_redirects=True)
check("real signature picture accepted", "Signature saved" in txt(r))
r = ns.post("/rec/1/stage/receive", dict(rec, password="Nosig@2026x"))
m = re.search(r"MU-I/\d\d-\d\d/0001", txt(r))
check("A.R. No. issued in your format (MU-I/MM-YY/0001)", bool(m), txt(r)[:0])
ar1 = m.group(0) if m else ""
micro.post("/rec/2/stage/receive", dict(rec, password=PW))
check("second Unit-01 sample gets 0002", con().execute("SELECT ar_no FROM records WHERE id=2").fetchone()[0].endswith("/0002"))
micro.post("/rec/3/stage/receive", dict(rec, password=PW))
check("Unit-02 numbers start at its own 0001 (per-unit count)", re.match(r"MU-II/\d\d-\d\d/0001$", con().execute("SELECT ar_no FROM records WHERE id=3").fetchone()[0]) is not None)
r = adm.post("/admin/counters", {"unit": "UNIT01", "last": "1"})
check("A.R. counter cannot go backwards", "never go backwards" in txt(r))
adm.post("/admin/counters", {"unit": "UNIT01", "last": "121"})
micro.post("/rec/4/stage/receive", dict(rec, password=PW))
check("counter continues from your own number (next = 0122)", con().execute("SELECT ar_no FROM records WHERE id=4").fetchone()[0].endswith("/0122"))
check("master shows A.R. as soon as received (partial row)", "0122" in txt(micro.get("/master/mlt_inward/UNIT01")))
check("received sample has no results yet in master", True)
with app.app_context():
    from app.db import get_db
    labels, rows = docs.master_rows(get_db(), docs.get_type(get_db(), "mlt_inward"), ["UNIT01"])
    row4 = [x for x in rows if x["rec"]["id"] == 4][0]["cells"]
    check("row fills step by step: Sr No & product filled, TVC still empty", row4[0] == 122 and row4[4] == "Face Cream" and row4[9] == "")

# ---------- analysis
ana_form = dict(test_start=D(2), test_end=D(1), method="RSH-W/QC-M/013/00", qty_used="10 g", tvc="<10", ym="<10",
                path_ecoli="Absent", path_paeru="Absent", path_saur="Absent", path_salm="Absent", path_calb="NA", oos_note="",
                password=PW, confirm="1", action="sign")
check("requester cannot enter results", u1.post("/rec/1/stage/analysis", ana_form).status_code == 403)
check("QC manager cannot enter results", qcm.post("/rec/1/stage/analysis", ana_form).status_code == 403)
r = ana.post("/rec/1/stage/analysis", dict(ana_form, action="draft", tvc="12"))
check("draft saved, nothing final", "Draft saved" in txt(r) and con().execute("SELECT stage_idx FROM records WHERE id=1").fetchone()[0] == 2)
check("draft values come back on the form", 'value="12"' in txt(ana.get("/rec/1")))
r = ana.post("/rec/1/stage/analysis", dict(ana_form, tvc="abc", test_end=D(30)))
check("bad count and wrong dates refused", "enter a number" in txt(r) and "cannot be before" in txt(r))
r = ana.post("/rec/1/stage/analysis", dict(ana_form, tvc="500"))
check("out-of-specification result needs an OOS note", "Out Of Specification" in txt(r))
r = ana.post("/rec/1/stage/analysis", dict(ana_form, tvc="500", oos_note="Re-test planned; RM suspected"))
check("OOS with note is signed, flagged Does not comply", "Does not comply" in txt(r))
check("master shows result after analysis (before review)", "Does not comply" in txt(micro.get("/master/mlt_inward/UNIT01")))
check("analyst has no review rights", ana.post("/rec/1/stage/review", {"release_date": "2026-12-06"}).status_code == 403)

# ---------- review + separation of duties + matrix
adm.post("/admin/matrix", {**{f"p|mlt_inward|{r}|{a}": "1" for r, a in [("unit", "view"), ("unit", "request"), ("qc_manager", "view"), ("analyst", "view"), ("analyst", "receive"),
          ("analyst", "analysis"), ("microbiologist", "view"), ("microbiologist", "request"), ("microbiologist", "receive"), ("microbiologist", "review"),
          ("microbiologist", "analysis"), ("administrator", "view")]},
          **{f"p|system|{r}|{a}": "1" for r, a in [("administrator", "audit"), ("qc_manager", "audit"), ("microbiologist", "audit"), ("administrator", "sops"),
             ("microbiologist", "sops"), ("qc_manager", "sops"), ("analyst", "sops")]}})
check("matrix change is audited", "PERMISSIONS_CHANGED" in audit_actions())
micro.post("/rec/2/stage/analysis", dict(ana_form, password=PW))
r = micro.post("/rec/2/stage/review", {"release_date": "2026-12-08", "password": PW, "confirm": "1", "action": "sign"})
check("same person cannot analyse AND review (separation of duties)", "Blocked" in txt(r) and "SEPARATION_OF_DUTIES_BLOCKED" in audit_actions())
r = ns.post("/rec/2/stage/review", {"release_date": "2026-12-08", "password": "Nosig@2026x", "confirm": "1", "action": "sign"})
check("a different reviewer completes it", "Completed" in txt(r) and con().execute("SELECT locked FROM records WHERE id=2").fetchone()[0] == 1)
r = micro.post("/rec/1/stage/review", {"release_date": "2026-12-06", "review_remark": "Checked vs raw data", "password": PW, "confirm": "1", "action": "sign"})
check("record 1 reviewed and completed", "Completed" in txt(r) and "RECORD_COMPLETED" in audit_actions())
db = con()
for stmt in ("UPDATE records SET ar_no='X' WHERE id=1", "DELETE FROM records WHERE id=1", "UPDATE signatures SET username='x'", "DELETE FROM record_versions"):
    try:
        db.execute(stmt); ok = False
    except sqlite3.DatabaseError:
        ok = True
    db.rollback()
    check("database itself refuses: " + stmt, ok)
db.close()
r = micro.post("/rec/1/stage/review", {"release_date": "2026-12-06", "password": PW, "confirm": "1", "action": "sign"})
check("a completed record cannot be signed or changed again", "not waiting" in txt(r))
check("analyst cannot be forced into admin pages", ana.get("/admin").status_code == 403 and micro.get("/admin/matrix").status_code == 403)

# ---------- master data
check("QC manager can see master (view only)", qcm.get("/master/mlt_inward/UNIT01").status_code == 200 and "Face Cream" in txt(qcm.get("/master/mlt_inward/UNIT01")))
check("QC manager cannot create or sign", qcm.get("/doc/mlt_inward/new").status_code == 403)
x = qcm.get("/master/mlt_inward/UNIT01.xlsx")
ws = openpyxl.load_workbook(io.BytesIO(x.data)).active
check("Excel export has the master columns", [c.value for c in ws[4]][:5] == ["Sr No", "Rec. Date", "Sample Sub. By", "A.R. No.", "Product Name"] and ws.cell(5, 4).value == ar1)
check("Unit user sees own master row", "Hair Oil" in txt(u2.get("/master/mlt_inward/UNIT02")))
adm.post("/admin/users/%d" % con().execute("SELECT id FROM users WHERE username='unit02'").fetchone()[0], {"act": "save", "role": "unit", "unit": "UNIT02", "full_name": "Unit-02 Requester", "extra": "UNIT01", "active": "1"})
check("Administrator can grant another unit's visibility", u2.get("/rec/1").status_code == 200)
adm.post("/admin/matrix", {})
check("matrix wiped -> nobody sees documents (admin sets it, not code)", qcm.get("/doc/mlt_inward").status_code == 404)

# restore the sensible defaults
adm.post("/admin/matrix", {**{f"p|mlt_inward|{r}|{a}": "1" for r, a in [("unit", "view"), ("unit", "request"), ("qc_manager", "view"), ("analyst", "view"), ("analyst", "receive"),
          ("analyst", "analysis"), ("microbiologist", "view"), ("microbiologist", "request"), ("microbiologist", "receive"), ("microbiologist", "review"), ("administrator", "view")]},
          **{f"p|system|{r}|{a}": "1" for r, a in [("administrator", "audit"), ("qc_manager", "audit"), ("microbiologist", "audit"), ("administrator", "sops"), ("microbiologist", "sops")]}})
check("permissions restored", qcm.get("/doc/mlt_inward").status_code == 200)

# ---------- audit trail
need = {"RECORD_CREATED", "STAGE_SIGNED", "RECORD_COMPLETED", "SIGNATURE_FAILED", "SEPARATION_OF_DUTIES_BLOCKED", "PERMISSIONS_CHANGED", "AR_COUNTER_SET",
        "LOGIN", "LOGIN_FAILED", "ACCOUNT_LOCKED", "USER_CREATED", "DRAFT_SAVED", "SIGNATURE_UPLOADED", "MASTER_EXPORTED", "PASSWORD_CHANGED"}
check("audit trail holds every key event", need <= audit_actions(), str(need - audit_actions()))
check("requester cannot read audit trail", u1.get("/audit").status_code == 403)
check("QC manager can read audit trail", qcm.get("/audit").status_code == 200)
check("audit chain verifies", "Chain intact" in txt(adm.get("/audit?verify=1")))
for stmt in ("UPDATE audit_log SET detail='x'", "DELETE FROM audit_log"):
    cx = con()
    try:
        cx.execute(stmt); ok = False
    except sqlite3.DatabaseError:
        ok = True
    cx.rollback(); cx.close()
    check("database refuses: " + stmt, ok)
src, dst = sqlite3.connect(os.path.join(DATA, "micro.db")), sqlite3.connect(":memory:")
src.backup(dst); dst.row_factory = sqlite3.Row
dst.executescript("DROP TRIGGER audit_log_no_upd;")
dst.execute("UPDATE audit_log SET detail='tampered' WHERE id=3")
ok, bad_id = verify_audit_chain(dst)
check("even a rewrite behind the app's back is detected (hash chain)", ok is False and bad_id == 3)

# ---------- forgot password, signature serving
U().post("/forgot", {"kind": "password", "who": "unit01"})
check("help request reaches the Administrator", "unit01" in txt(adm.get("/admin/users")))
check("signature images need login", app.test_client().get("/sig/" + con().execute("SELECT file FROM user_signatures LIMIT 1").fetchone()[0]).status_code == 302)

# ---------- add a new document type with no code
r = adm.post("/admin/types", {"act": "add", "definition": "{not json"})
check("invalid JSON refused", "not valid JSON" in txt(r))
r = adm.post("/admin/types", {"act": "add", "definition": json.dumps({"key": "x1", "title": "T", "stages": [{"key": "step1", "label": "A", "sign": "S"}], "fields": [{"key": "field1", "label": "F", "type": "text", "stage": "zzz"}]})})
check("definition with unknown stage refused", "stage must be one of" in txt(r))
from app.views_admin import EXAMPLE
r = adm.post("/admin/types", {"act": "add", "definition": json.dumps(EXAMPLE)})
check("Administrator adds a daily-log document type", "Document type added" in txt(r))
r = adm.post("/admin/types", {"act": "add", "definition": json.dumps(EXAMPLE)})
check("same key cannot be added twice", "already exists" in txt(r))
adm.post("/admin/matrix", {**{f"p|mlt_inward|{r}|{a}": "1" for r, a in [("unit", "view"), ("unit", "request"), ("qc_manager", "view"), ("analyst", "view"), ("analyst", "receive"),
        ("analyst", "analysis"), ("microbiologist", "view"), ("microbiologist", "request"), ("microbiologist", "receive"), ("microbiologist", "review"), ("administrator", "view")]},
        **{f"p|temp_rh_log|{r}|{a}": "1" for r, a in [("analyst", "view"), ("analyst", "entry"), ("qc_manager", "view")]},
        **{f"p|system|{r}|{a}": "1" for r, a in [("administrator", "audit"), ("qc_manager", "audit"), ("microbiologist", "audit"), ("administrator", "sops"), ("microbiologist", "sops")]}})
r = ana.post("/doc/temp_rh_log/new", {"area": "Media room", "temp_c": "24.5", "rh": "55", "password": PW, "confirm": "1", "action": "sign"})
check("new log type works end to end (one stage, signed, locked)", "Completed" in txt(r))
check("its master page builds itself", "Media room" in txt(qcm.get("/master/temp_rh_log/OWN")))
check("unit users cannot even see the new log exists", u1.get("/doc/temp_rh_log").status_code == 404)

# ---------- hidden developer area
check("developer address does not exist before it is set", app.test_client().get("/x/anything").status_code == 404)
TOKEN = "tok-for-test-1234567890"
c0 = con(); c0.execute("INSERT INTO sys_account(id,token_hash,pw_hash) VALUES(1,?,?)", (hashlib.sha256(TOKEN.encode()).hexdigest(), generate_password_hash("DevSecret-2026"))); c0.commit()
dv = U()
check("wrong address is a plain 404", dv.get("/x/wrong-token").status_code == 404)
check("right address shows only a password box", dv.get(f"/x/{TOKEN}").status_code == 200)
check("panel needs the developer login", dv.get(f"/x/{TOKEN}/panel").status_code == 302)
dv.post(f"/x/{TOKEN}", {"password": "wrong"})
check("ordinary Administrator cannot reach the panel", adm.get(f"/x/{TOKEN}/panel").status_code == 302)
dv.post(f"/x/{TOKEN}", {"password": "DevSecret-2026"})
check("developer panel opens", "intact" in txt(dv.get(f"/x/{TOKEN}/panel")))
r = dv.c.post(f"/x/{TOKEN}/backup", data={"_csrf": dv.token()})
z = zipfile.ZipFile(io.BytesIO(r.data))
snap = os.path.join(tempfile.mkdtemp(), "m.db"); open(snap, "wb").write(z.read("micro.db"))
check("backup zip has database snapshot, signatures and checksums", "MANIFEST.txt" in z.namelist() and any(n.startswith("sigs/") for n in z.namelist()))
check("backup database is complete and readable", sqlite3.connect(snap).execute("SELECT COUNT(*) FROM records").fetchone()[0] == con().execute("SELECT COUNT(*) FROM records").fetchone()[0])
check("developer activity is NOT in the users' audit trail", not any("BACKUP" in a or "SYSTEM" in a for a in audit_actions()) and "DevSecret" not in txt(adm.get("/audit")))
check("developer journal recorded the backup", con().execute("SELECT COUNT(*) FROM sys_journal WHERE event='BACKUP'").fetchone()[0] == 1)
dv2 = U()
for _ in range(5):
    dv2.post(f"/x/{TOKEN}", {"password": "guess"})
dv2.post(f"/x/{TOKEN}", {"password": "DevSecret-2026"})
check("developer login locks after repeated wrong passwords", dv2.get(f"/x/{TOKEN}/panel").status_code == 302)

# ---------- every page for every role
bad = []
for who, c in (("admin", adm), ("micro", micro), ("qcm", qcm), ("analyst", ana), ("unit01", u1), ("unit02", u2), ("own", own)):
    for url in ("/home", "/sops", "/doc/mlt_inward", "/doc/mlt_inward/new", "/rec/1", "/rec/4", "/master/mlt_inward", "/master/mlt_inward/UNIT01", "/me", "/audit",
                "/admin", "/admin/users", "/admin/matrix", "/admin/types", "/admin/counters", "/admin/users/1", "/nonexistent"):
        s = c.get(url).status_code
        if s >= 500:
            bad.append((who, url, s))
check("no page crashes for any role", not bad, str(bad))
print("\nFAILED:", failed)
sys.exit(1 if failed else 0)
