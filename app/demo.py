"""Demo users with signature pictures, for trying the system out. NEVER use on real data."""
import hashlib, io, os
from flask import current_app
from PIL import Image, ImageDraw, ImageFont
from werkzeug.security import generate_password_hash
from .db import audit, get_db, now, tx

DEMO_PASSWORD = "Demo@1234"
DEMO_USERS = [
    ("admin", "Admin Person", "administrator", None), ("micro", "Mira Microbiologist", "microbiologist", None),
    ("qcm", "Quincy QC-Manager", "qc_manager", None), ("analyst", "Anita Analyst", "analyst", None),
    ("unit01", "Unit-01 Requester", "unit", "UNIT01"),
    ("unit02", "Unit-02 Requester", "unit", "UNIT02"), ("own", "Own-Plant Requester", "unit", "OWN"),
]


def make_signature_png(name):
    img = Image.new("RGBA", (420, 130), (255, 255, 255, 0))
    ImageDraw.Draw(img).text((14, 40), name.split()[0], fill=(20, 40, 150, 255), font=ImageFont.load_default(size=52))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def add_signature(db, uid, png):
    sha = hashlib.sha256(png).hexdigest()
    name = sha[:24] + ".png"
    with open(os.path.join(current_app.config["SIGS_DIR"], name), "wb") as fh:
        fh.write(png)
    db.execute("INSERT INTO user_signatures(user_id,file,sha256,uploaded_at) VALUES(?,?,?,?)", (uid, name, sha, now()))


def seed_demo():
    db = get_db()
    with tx():
        for username, full, role, unit in DEMO_USERS:
            if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                continue
            cur = db.execute("INSERT INTO users(username,full_name,password_hash,role,unit,must_change,created_at) VALUES(?,?,?,?,?,0,?)",
                             (username, full, generate_password_hash(DEMO_PASSWORD), role, unit, now()))
            add_signature(db, cur.lastrowid, make_signature_png(full))
            audit(db, "USER_CREATED", username, f"demo user; role {role}", "system")
