exec(open("tests/test_phase2.py").read().split("# ---------------- Phase 2")[0])
def sheet(rows):
    wb = openpyxl.load_workbook(io.BytesIO(ana.get("/paper/temp_rh/template.xlsx").data))
    wb.active.delete_rows(2, 500)
    for r in rows: wb.active.append(r)
    b = io.BytesIO(); wb.save(b); b.seek(0); return b
def up(rows):
    return ana.c.post("/paper/temp_rh", data={"_csrf": ana.token(), "act": "upload", "file": (sheet(rows), "a.xlsx")}, content_type="multipart/form-data", follow_redirects=True)
q = lambda s: con().execute(s).fetchone()
r = up([["01/07/2026", "File 1 p2", "A. Name", "B. Name", "01/07/2026", "AM", "24", "50"]])
check("paper row imported", q("select count(*) from paper_records")[0] == 1, txt(r)[-500:])
check("no electronic signature created", q("select count(*) from signatures where record_id not in (select id from records)")[0] == 0)
i = q("select id from paper_records")[0]
ana.post("/paper/temp_rh", {"act": "verify", "pick": str(i), "password": PW, "confirm": "1"})
check("typist cannot verify (analyst has no check right)", q("select verified_by from paper_records")[0] is None)
r = micro.post("/paper/temp_rh", {"act": "verify", "pick": str(i), "password": PW, "confirm": "1"})
check("second person verifies", q("select verified_by from paper_records")[0] == "micro", txt(r)[-500:])
micro.post("/paper/temp_rh", {"act": "discard", "pick": str(i)})
check("verified row cannot be discarded", q("select count(*) from paper_records")[0] == 1)
check("pages open", all(micro.get(p).status_code == 200 for p in ("/paper/temp_rh", "/paper/mlt_inward", "/doc/mlt_inward", "/master/mlt_inward/UNIT01")))
print("FAILED:", failed)
