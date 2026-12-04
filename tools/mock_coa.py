"""PRACTICE ONLY: a pretend COA application with made-up data.  Run:  python tools/mock_coa.py
Then in the developer screen set address http://127.0.0.1:5055 and key practice-key."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

DATA = [{"id": f"SAMPLE-{n}", "unit": u, "ar_no": f"SAMPLE-AR-{n}", "product": "PRACTICE PRODUCT", "batch_no": f"TEST-{n}",
         "date": "2026-01-01", "status": "PRACTICE"} for n, u in ((1, "UNIT01"), (2, "UNIT02"))]


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if self.headers.get("Authorization") != "Bearer practice-key":
            return self.send_error(401)
        if u.path == "/coas":
            body, kind = json.dumps([x for x in DATA if x["unit"] in parse_qs(u.query).get("unit", [])]).encode(), "application/json"
        else:
            body, kind = b"%PDF-1.4\n% practice file, not a certificate\n", "application/pdf"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 5055), H).serve_forever()
