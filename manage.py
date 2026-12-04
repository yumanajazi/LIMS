"""Micro-Auto LIMS management commands.

  python manage.py init              create the database (+ first Administrator with a temporary password)
  python manage.py init --demo       also create demo users (password Demo@1234) -- NOT for real data
  python manage.py run [port]        start the web app (development server)
  python manage.py backup            make a backup zip now (for a scheduled task)
"""
import getpass, secrets, sys
from werkzeug.security import generate_password_hash
from app import create_app
from app.db import audit, get_db, now, tx


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    app = create_app()
    with app.app_context():
        db = get_db()
        if cmd == "init":
            if "--demo" in sys.argv:
                from app.demo import DEMO_PASSWORD, seed_demo
                seed_demo()
                print(f"Demo users created (password {DEMO_PASSWORD}): admin, micro, qcm, analyst, analyst2, unit01, unit02, own")
            elif not db.execute("SELECT 1 FROM users").fetchone():
                pw = "Tmp-" + secrets.token_urlsafe(8) + "1"
                with tx():
                    db.execute("INSERT INTO users(username,full_name,password_hash,role,must_change,created_at) VALUES('admin','Administrator',?,'administrator',1,?)",
                               (generate_password_hash(pw), now()))
                    audit(db, "USER_CREATED", "admin", "first administrator", "system")
                print(f"First Administrator created.\n  username: admin\n  temporary password: {pw}\n(you must change it at first login)")
            else:
                print("Database already has users. Nothing to do.")
        elif cmd == "run":
            app.run(host="0.0.0.0", port=int(sys.argv[2]) if len(sys.argv) > 2 else 5000, debug=False)
        elif cmd == "backup":
            from app.backup import make_backup
            path, sha = make_backup(app.config["DB_PATH"], app.config["SIGS_DIR"], app.config["BACKUP_DIR"])
            print("Backup written:", path, "\nsha256:", sha)
        elif cmd == "set-developer":
            import hashlib
            pw = getpass.getpass("Developer password (min 10 chars): ")
            if len(pw) < 10 or pw != getpass.getpass("Again: "):
                sys.exit("Too short or different. Nothing changed.")
            token = secrets.token_urlsafe(18)
            with tx():
                db.execute("INSERT OR REPLACE INTO sys_account(id,token_hash,pw_hash,failed) VALUES(1,?,?,0)",
                           (hashlib.sha256(token.encode()).hexdigest(), generate_password_hash(pw)))
                db.execute("INSERT INTO sys_journal(ts,event,detail,ip) VALUES(?,?,?,?)", (now(), "ACCOUNT_SET", "", "cli"))
            print(f"Developer address (write it down; it cannot be shown again):\n  /x/{token}")
        else:
            print(__doc__)


if __name__ == "__main__":
    main()
