"""Database layer: schema, protections (triggers), transactions, audit trail, counters."""
import hashlib, json, sqlite3
from contextlib import contextmanager
from datetime import datetime
from flask import g, current_app

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT NOT NULL,
  password_hash TEXT NOT NULL, role TEXT NOT NULL, unit TEXT, active INTEGER NOT NULL DEFAULT 1,
  failed_count INTEGER NOT NULL DEFAULT 0, locked_until TEXT, must_change INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_unit_access(user_id INTEGER NOT NULL, unit TEXT NOT NULL, PRIMARY KEY(user_id, unit));
CREATE TABLE IF NOT EXISTS user_signatures(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, file TEXT NOT NULL, sha256 TEXT NOT NULL, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS perms(
  role TEXT NOT NULL, resource TEXT NOT NULL, action TEXT NOT NULL, allowed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(role, resource, action));
CREATE TABLE IF NOT EXISTS sops(no INTEGER PRIMARY KEY, title TEXT NOT NULL, doc_no TEXT);
CREATE TABLE IF NOT EXISTS doc_types(
  key TEXT PRIMARY KEY, sop_no INTEGER, title TEXT NOT NULL, definition TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, created_by TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS records(
  id INTEGER PRIMARY KEY, doc_type TEXT NOT NULL, unit TEXT NOT NULL, ref_no TEXT UNIQUE NOT NULL,
  ar_no TEXT, ar_serial INTEGER, stage_idx INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL DEFAULT '{}', draft_json TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
  locked INTEGER NOT NULL DEFAULT 0,
  UNIQUE(unit, ar_no), UNIQUE(unit, ar_serial));
CREATE TABLE IF NOT EXISTS record_versions(
  id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL, version INTEGER NOT NULL, snapshot TEXT NOT NULL,
  changed_by TEXT NOT NULL, changed_at TEXT NOT NULL, label TEXT NOT NULL, UNIQUE(record_id, version));
CREATE TABLE IF NOT EXISTS signatures(
  id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL, record_version INTEGER NOT NULL, stage TEXT NOT NULL,
  username TEXT NOT NULL, full_name TEXT NOT NULL, meaning TEXT NOT NULL, sig_file TEXT, sig_sha256 TEXT,
  signed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, last INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, username TEXT NOT NULL, action TEXT NOT NULL, ref TEXT, detail TEXT,
  prev_hash TEXT NOT NULL, row_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reset_requests(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, who TEXT NOT NULL, note TEXT, requested_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN', handled_by TEXT, handled_at TEXT);
CREATE TABLE IF NOT EXISTS sys_account(
  id INTEGER PRIMARY KEY CHECK(id=1), token_hash TEXT NOT NULL, pw_hash TEXT NOT NULL,
  failed INTEGER NOT NULL DEFAULT 0, locked_until TEXT);
CREATE TABLE IF NOT EXISTS sys_journal(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, event TEXT NOT NULL, detail TEXT, ip TEXT);
"""

# History tables can only be added to. Finished records are locked by the database itself.
_TRIGGERS = ["CREATE TRIGGER IF NOT EXISTS {t}_no_upd BEFORE UPDATE ON {t} BEGIN "
             "SELECT RAISE(ABORT,'{t} is append-only: UPDATE not allowed'); END;"
             "CREATE TRIGGER IF NOT EXISTS {t}_no_del BEFORE DELETE ON {t} BEGIN "
             "SELECT RAISE(ABORT,'{t} is append-only: DELETE not allowed'); END;".format(t=t)
             for t in ("audit_log", "record_versions", "signatures", "user_signatures", "sys_journal")]
_TRIGGERS.append(
    "CREATE TRIGGER IF NOT EXISTS rec_locked BEFORE UPDATE ON records WHEN OLD.locked=1 BEGIN "
    "SELECT RAISE(ABORT,'record is complete and locked: it cannot be edited'); END;"
    "CREATE TRIGGER IF NOT EXISTS rec_no_del BEFORE DELETE ON records BEGIN "
    "SELECT RAISE(ABORT,'records cannot be deleted'); END;")


def connect(path):
    con = sqlite3.connect(path, timeout=20)
    con.row_factory = sqlite3.Row
    con.isolation_level = None            # transactions are explicit (tx())
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    return con


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def tx():
    """All-or-nothing block: the action and its audit line succeed together, or neither does."""
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today():
    return datetime.now().date()


def _h(prev, ts, user, action, ref, detail):
    return hashlib.sha256("|".join((prev, ts, user, action, ref or "", detail or "")).encode()).hexdigest()


def audit(db, action, ref="", detail="", username=None):
    """Append one line to the audit trail. Each line carries the hash of the previous one (a chain)."""
    if username is None:
        u = g.get("user")
        username = u["username"] if u else "system"
    row = db.execute("SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev, ts = (row[0] if row else "GENESIS"), now()
    db.execute("INSERT INTO audit_log(ts,username,action,ref,detail,prev_hash,row_hash) VALUES(?,?,?,?,?,?,?)",
               (ts, username, action, ref, detail, prev, _h(prev, ts, username, action, ref, detail)))


def verify_audit_chain(db):
    """Returns (ok, first_bad_id). Detects any edited, removed or re-ordered audit line."""
    prev = "GENESIS"
    for r in db.execute("SELECT * FROM audit_log ORDER BY id"):
        if r["prev_hash"] != prev or r["row_hash"] != _h(prev, r["ts"], r["username"], r["action"], r["ref"], r["detail"]):
            return False, r["id"]
        prev = r["row_hash"]
    return True, None


def next_counter(db, name):
    """Gap-free counter; call only inside tx()."""
    db.execute("INSERT OR IGNORE INTO counters(name,last) VALUES(?,0)", (name,))
    db.execute("UPDATE counters SET last=last+1 WHERE name=?", (name,))
    return db.execute("SELECT last FROM counters WHERE name=?", (name,)).fetchone()[0]


def commit_version(db, rid, label, username):
    """Store a numbered snapshot of the record. Caller has already raised records.version by one."""
    row = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    db.execute("INSERT INTO record_versions(record_id,version,snapshot,changed_by,changed_at,label) VALUES(?,?,?,?,?,?)",
               (rid, row["version"], json.dumps(dict(row)), username, now(), label))
    return row["version"]


def init_db():
    """Create tables/triggers and load the built-in settings (SOP list, document types, permissions)."""
    from . import docs
    from .sops_data import SOPS
    con = connect(current_app.config["DB_PATH"])
    con.executescript(SCHEMA + "\n".join(_TRIGGERS))
    con.close()
    db = get_db()
    if "voided" not in [c[1] for c in db.execute("PRAGMA table_info(records)")]:
        db.execute("ALTER TABLE records ADD COLUMN voided INTEGER NOT NULL DEFAULT 0")
    db.execute("CREATE TABLE IF NOT EXISTS paper_records(id INTEGER PRIMARY KEY, doc_type TEXT NOT NULL, unit TEXT NOT NULL, "
               "activity_date TEXT NOT NULL, data_json TEXT NOT NULL, entered_by TEXT NOT NULL, entered_at TEXT NOT NULL, "
               "verified_by TEXT, verified_at TEXT)")
    for op in ("UPDATE", "DELETE"):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS paper_locked_{op} BEFORE {op} ON paper_records WHEN OLD.verified_by IS NOT NULL "
                   "BEGIN SELECT RAISE(ABORT,'verified paper record cannot be changed'); END")
    for sql in (
        "CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY, ref_no TEXT NOT NULL, obs_date TEXT NOT NULL, kind TEXT NOT NULL, "
        "tbc TEXT NOT NULL, tymc TEXT NOT NULL, reason TEXT NOT NULL, by_user TEXT NOT NULL, at TEXT NOT NULL)",
        "CREATE TRIGGER IF NOT EXISTS obs_no_update BEFORE UPDATE ON observations BEGIN SELECT RAISE(ABORT,'readings are permanent'); END",
        "CREATE TRIGGER IF NOT EXISTS obs_no_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT,'readings are permanent'); END",
        "CREATE TABLE IF NOT EXISTS chat_groups(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_by INTEGER NOT NULL, created_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS chat_members(group_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(group_id,user_id))",
        "CREATE TABLE IF NOT EXISTS chat_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "body TEXT NOT NULL, file TEXT, file_name TEXT, at TEXT NOT NULL)"):
        db.execute(sql)
    db.execute("CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT)")
    if "last_read" not in [c[1] for c in db.execute("PRAGMA table_info(chat_members)")]:
        db.execute("ALTER TABLE chat_members ADD COLUMN last_read INTEGER NOT NULL DEFAULT 0")
    with tx():
        for no, title, doc_no in SOPS:
            db.execute("INSERT OR IGNORE INTO sops(no,title,doc_no) VALUES(?,?,?)", (no, title, doc_no))
        docs.seed_builtin_types(db)
        docs.seed_system_perms(db)
        if not db.execute("SELECT 1 FROM settings WHERE name='phase2'").fetchone():
            # one-time: only the Microbiologist accepts samples, only the Analyst records results
            for act, role in (("receive", "microbiologist"), ("analysis", "analyst")):
                db.execute("UPDATE perms SET allowed=(role=?) WHERE resource='mlt_inward' AND action=?", (role, act))
            db.execute("INSERT INTO settings(name,value) VALUES('phase2','1')")
