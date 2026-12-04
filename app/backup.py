"""Consistent backup: a snapshot of the database (SQLite online-backup API) + signature images + a checksum manifest."""
import hashlib, os, sqlite3, zipfile
from datetime import datetime


def make_backup(db_path, sigs_dir, out_dir):
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    snap = os.path.join(out_dir, f"_snapshot-{ts}.db")
    src, dst = sqlite3.connect(db_path), sqlite3.connect(snap)
    src.backup(dst)                       # safe even while people are working
    dst.close(); src.close()
    out = os.path.join(out_dir, f"microauto-backup-{ts}.zip")
    manifest = [f"Micro-Auto LIMS backup created {ts}"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def add(path, arc):
            with open(path, "rb") as fh:
                data = fh.read()
            z.writestr(arc, data)
            manifest.append(f"{hashlib.sha256(data).hexdigest()}  {arc}")
        add(snap, "micro.db")
        if os.path.isdir(sigs_dir):
            for n in sorted(os.listdir(sigs_dir)):
                add(os.path.join(sigs_dir, n), "sigs/" + n)
        z.writestr("MANIFEST.txt", "\n".join(manifest) + "\n")
    os.remove(snap)
    with open(out, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    return out, sha
