"""COA section. The COAs live in the separate COA application; this program only READS them
over its API and shows each unit its own. The API key stays on this server.

The COA application must provide (header  Authorization: Bearer <key>):
  GET <base>/coas?unit=UNIT01        -> JSON list of {id, unit, ar_no, product, batch_no, date, status}
  GET <base>/coas/<id>/pdf           -> the PDF file
"""
import io, json, re, urllib.request
from flask import Blueprint, abort, g, render_template, request, send_file
from .db import audit, get_db, tx
from .defs import UNITS
from .security import login_required, visible_units

bp = Blueprint("coa", __name__)
COA_UNITS = ("UNIT01", "UNIT02")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class _NoRedirect(urllib.request.HTTPRedirectHandler):       # never send the key to another address
    def redirect_request(self, *a):
        return None


def setting(db, name):
    r = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
    return r["value"] if r else ""


def allowed_units(user):
    if user["role"] in ("unit", "qc_manager", "microbiologist", "administrator"):
        return [u for u in COA_UNITS if u in visible_units(user)]
    return []


def _get(path, limit=5 * 1024 * 1024):
    db = get_db()
    req = urllib.request.Request(setting(db, "coa_url").rstrip("/") + path, headers={"Authorization": "Bearer " + setting(db, "coa_key")})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=6) as r:
        blob = r.read(limit + 1)
    if len(blob) > limit:
        raise ValueError("too large")
    return blob


def _list(unit):
    items = json.loads(_get(f"/coas?unit={unit}"))
    # check again here: a mistake in the other application must not show one unit another unit's COA
    return [x for x in items if isinstance(x, dict) and x.get("unit") == unit and ID_RE.match(str(x.get("id", "")))]


@bp.get("/coa")
@login_required
def index():
    units = allowed_units(g.user)
    if not units:
        abort(404)
    unit = request.args.get("unit") or units[0]
    if unit not in units:
        abort(404)
    items, problem = [], None
    if not setting(get_db(), "coa_url"):
        problem = "The COA application is not connected yet. The developer sets its address and key."
    else:
        try:
            items = _list(unit)
        except Exception:
            problem = "The COA application could not be reached. Try again in a while."
    q = request.args.get("q", "").lower()
    items = [x for x in items if q in " ".join(str(v) for v in x.values()).lower()]
    return render_template("coa.html", unit=unit, units=units, items=items, problem=problem, q=q)


@bp.get("/coa/<unit>/<cid>.pdf")
@login_required
def pdf(unit, cid):
    if unit not in allowed_units(g.user) or not ID_RE.match(cid):
        abort(404)
    try:
        if cid not in {str(x["id"]) for x in _list(unit)}:
            abort(404)
        blob = _get(f"/coas/{cid}/pdf")
    except (OSError, ValueError):
        abort(404)
    if not blob.startswith(b"%PDF"):
        abort(404)
    with tx() as db:
        audit(db, "COA_DOWNLOADED", cid, UNITS[unit]["name"])
    return send_file(io.BytesIO(blob), mimetype="application/pdf", as_attachment=True, download_name=f"COA_{cid}.pdf")
