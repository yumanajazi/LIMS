"""Alerts, home blocks, chat links and the COA section.  Run:  python tests/test_ui.py"""
exec(open(__file__.replace("test_ui.py", "test_phase2.py")).read().split("# ---------------- Phase 2")[0])
import json, threading, sys, os
from http.server import HTTPServer
sys.path.insert(0, "tools")
import mock_coa
from app.db import get_db, tx
srv = HTTPServer(("127.0.0.1", 0), mock_coa.H)
mock_coa.H.log_message = lambda *a: None
threading.Thread(target=srv.serve_forever, daemon=True).start()
u2 = U("unit02")
check("micro sees an alert for the waiting sample", micro.get("/alerts.json").get_json()["n"] >= 1 and "acceptance" in txt(micro.get("/alerts")))
check("background refresh sends no login cookie", "Set-Cookie" not in micro.c.get("/alerts.json", headers={"X-Background": "1"}).headers)
check("home and COA pages open", all(w.get("/home").status_code == 200 for w in (micro, u1, u2, ana, adm, qcm)))
check("COA says when not connected", "not connected" in txt(u1.get("/coa")))
with app.app_context():
    with tx() as d:
        d.execute("INSERT OR REPLACE INTO settings VALUES('coa_url',?)", (f"http://127.0.0.1:{srv.server_port}",))
        d.execute("INSERT OR REPLACE INTO settings VALUES('coa_key','practice-key')")
a, b = txt(u1.get("/coa")), txt(u2.get("/coa"))
check("each unit sees only its own COA", "SAMPLE-AR-1" in a and "SAMPLE-AR-2" not in a and "SAMPLE-AR-2" in b and "SAMPLE-AR-1" not in b)
check("unit cannot open the other unit's list or file", u1.get("/coa?unit=UNIT02").status_code == 404 and u1.get("/coa/UNIT02/SAMPLE-2.pdf").status_code == 404 and u1.get("/coa/UNIT01/SAMPLE-2.pdf").status_code == 404)
check("unit downloads its own PDF", u1.get("/coa/UNIT01/SAMPLE-1.pdf").data.startswith(b"%PDF"))
check("own plant user and analyst have no COA", U("own").get("/coa").status_code == 404 and ana.get("/coa").status_code == 404)
srv.shutdown(); srv.server_close()
check("COA application down is handled", "could not be reached" in txt(u1.get("/coa")))
micro.post("/chat", {"name": "Task"})
q = lambda s: con().execute(s).fetchone()
gid = q("SELECT id FROM chat_groups")[0]
micro.post(f"/chat/{gid}", {"act": "add", "user": str(q("SELECT id FROM users WHERE username='analyst'")[0])})
ref = q("SELECT ref_no FROM records")[0]
micro.post(f"/chat/{gid}", {"act": "send", "body": f"@analyst check {ref} <script>x</script> #temp_rh"})
check("mention raises an alert", "mention you" in txt(ana.get("/alerts")))
page = txt(ana.get(f"/chat/{gid}"))
check("mention, record and logbook become links, HTML is escaped", 'class="mention"' in page and 'href="/rec/' in page and 'href="/doc/temp_rh"' in page and "<script>x" not in page)
check("reading clears the alert", "mention you" not in txt(ana.get("/alerts")))
check("chat feed only for members", ana.get(f"/chat/{gid}/feed").status_code == 200 and u1.get(f"/chat/{gid}/feed").status_code == 404)
print("\nFAILED:", failed)
sys.exit(1 if failed else 0)
