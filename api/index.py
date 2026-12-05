"""Crayon Roofings - Sales to Dispatch app (app.crayonroofings.com)
FastAPI + Neon Postgres, deployed on Vercel.
Flow: Enquiry -> Quotation -> Sales Order (approval) -> Cutting Program -> Dispatch
"""
import os, re, math, base64, hmac, urllib.error, hashlib, time, json, secrets, datetime as dt, html, urllib.request, urllib.parse
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, Request, HTTPException, Depends, Response
from fastapi.responses import HTMLResponse, JSONResponse

BUILD = "C26"
DB_URL = os.environ.get("DATABASE_URL", "")
SECRET = os.environ.get("SECRET_KEY", "change-me-in-vercel")
COOKIE = "crs_session"

app = FastAPI(title="Crayon Sales", docs_url=None, redoc_url=None)

# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, mobile TEXT,
  roles TEXT NOT NULL DEFAULT 'sales', pw_hash TEXT NOT NULL, active BOOLEAN DEFAULT TRUE,
  created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS password_resets (
  id SERIAL PRIMARY KEY, user_id INT REFERENCES users(id) ON DELETE CASCADE, code_hash TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL, attempts INT DEFAULT 0, used BOOLEAN DEFAULT FALSE, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS counters (key TEXT PRIMARY KEY, val INT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, val TEXT);
CREATE TABLE IF NOT EXISTS customers (
  id SERIAL PRIMARY KEY, name TEXT NOT NULL, gstin TEXT, contact_person TEXT, mobile TEXT, email TEXT,
  address TEXT, city TEXT, state TEXT DEFAULT 'Tamil Nadu', credit_limit NUMERIC(14,2) DEFAULT 0,
  active BOOLEAN DEFAULT TRUE, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS products (
  id SERIAL PRIMARY KEY, code TEXT UNIQUE, name TEXT NOT NULL, category TEXT DEFAULT 'Sheet',
  uom TEXT DEFAULT 'rft', rate NUMERIC(12,2) DEFAULT 0, gst_pct NUMERIC(5,2) DEFAULT 18,
  kg_per_rft NUMERIC(10,4) DEFAULT 0, cover_width_ft NUMERIC(8,3) DEFAULT 0, hsn TEXT,
  active BOOLEAN DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS enquiries (
  id SERIAL PRIMARY KEY, enq_no TEXT UNIQUE, enq_date DATE DEFAULT CURRENT_DATE, source TEXT,
  customer_id INT REFERENCES customers(id), contact_name TEXT, mobile TEXT, site_location TEXT,
  requirement TEXT, owner_id INT REFERENCES users(id), status TEXT DEFAULT 'Open',
  follow_up DATE, lost_reason TEXT, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS quotes (
  id SERIAL PRIMARY KEY, quote_no TEXT NOT NULL, rev INT DEFAULT 0, enquiry_id INT REFERENCES enquiries(id),
  customer_id INT REFERENCES customers(id) NOT NULL, quote_date DATE DEFAULT CURRENT_DATE,
  valid_till DATE, discount_pct NUMERIC(5,2) DEFAULT 0, freight NUMERIC(12,2) DEFAULT 0,
  subtotal NUMERIC(14,2) DEFAULT 0, discount_amt NUMERIC(14,2) DEFAULT 0, gst_amt NUMERIC(14,2) DEFAULT 0,
  total NUMERIC(14,2) DEFAULT 0, terms TEXT, notes TEXT, status TEXT DEFAULT 'Draft',
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now(), UNIQUE(quote_no, rev));
CREATE TABLE IF NOT EXISTS quote_items (
  id SERIAL PRIMARY KEY, quote_id INT REFERENCES quotes(id) ON DELETE CASCADE, product_id INT REFERENCES products(id),
  description TEXT, colour TEXT, length_ft NUMERIC(10,3) DEFAULT 0, pcs NUMERIC(10,2) DEFAULT 0,
  qty NUMERIC(14,3) DEFAULT 0, uom TEXT, rate NUMERIC(12,2) DEFAULT 0, gst_pct NUMERIC(5,2) DEFAULT 18,
  amount NUMERIC(14,2) DEFAULT 0, sort INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders (
  id SERIAL PRIMARY KEY, so_no TEXT UNIQUE, quote_id INT REFERENCES quotes(id), customer_id INT REFERENCES customers(id),
  so_date DATE DEFAULT CURRENT_DATE, delivery_date DATE, customer_po TEXT, total NUMERIC(14,2) DEFAULT 0,
  advance NUMERIC(14,2) DEFAULT 0, status TEXT DEFAULT 'Pending Approval', approval_reason TEXT,
  approved_by INT REFERENCES users(id), approved_at TIMESTAMPTZ, approval_note TEXT, site_address TEXT,
  notes TEXT, created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS order_items (
  id SERIAL PRIMARY KEY, order_id INT REFERENCES orders(id) ON DELETE CASCADE, product_id INT REFERENCES products(id),
  description TEXT, colour TEXT, length_ft NUMERIC(10,3), pcs NUMERIC(10,2), qty NUMERIC(14,3), uom TEXT,
  rate NUMERIC(12,2), gst_pct NUMERIC(5,2), amount NUMERIC(14,2), sort INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS cutting (
  id SERIAL PRIMARY KEY, order_id INT REFERENCES orders(id) ON DELETE CASCADE, order_item_id INT REFERENCES order_items(id),
  length_ft NUMERIC(10,3), pcs NUMERIC(10,2), coil_no TEXT, machine TEXT, plan_date DATE DEFAULT CURRENT_DATE,
  status TEXT DEFAULT 'Planned', done_pcs NUMERIC(10,2) DEFAULT 0, remarks TEXT, updated_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS dispatches (
  id SERIAL PRIMARY KEY, dc_no TEXT UNIQUE, order_id INT REFERENCES orders(id), dc_date DATE DEFAULT CURRENT_DATE,
  vehicle_no TEXT, driver_name TEXT, driver_mobile TEXT, transporter TEXT, invoice_no TEXT, eway_bill_no TEXT,
  status TEXT DEFAULT 'Loading', delivered_on DATE, pod_note TEXT, remarks TEXT,
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS dispatch_items (
  id SERIAL PRIMARY KEY, dispatch_id INT REFERENCES dispatches(id) ON DELETE CASCADE,
  order_item_id INT REFERENCES order_items(id), pcs NUMERIC(10,2), qty NUMERIC(14,3));
CREATE TABLE IF NOT EXISTS leads (
  id SERIAL PRIMARY KEY, lead_no TEXT UNIQUE, lead_date DATE DEFAULT CURRENT_DATE, company TEXT NOT NULL,
  contact_person TEXT, designation TEXT, mobile TEXT, alt_mobile TEXT, email TEXT, gstin TEXT,
  address TEXT, area TEXT, city TEXT, district TEXT, pincode TEXT,
  customer_type TEXT, source TEXT, referred_by TEXT, products TEXT, requirement TEXT, application TEXT,
  approx_qty TEXT, expected_value NUMERIC(14,2) DEFAULT 0, expected_close DATE, competitor TEXT,
  priority TEXT DEFAULT 'Warm', status TEXT DEFAULT 'New', owner_id INT REFERENCES users(id), next_follow_up DATE,
  lost_reason TEXT, remarks TEXT, customer_id INT REFERENCES customers(id), enquiry_id INT REFERENCES enquiries(id),
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS visits (
  id SERIAL PRIMARY KEY, visit_no TEXT UNIQUE, visit_date DATE DEFAULT CURRENT_DATE, check_in TIMESTAMPTZ DEFAULT now(),
  lead_id INT REFERENCES leads(id), customer_id INT REFERENCES customers(id), party_name TEXT,
  visit_type TEXT, purpose TEXT, location TEXT, latitude NUMERIC(10,6), longitude NUMERIC(10,6),
  person_met TEXT, person_designation TEXT, person_mobile TEXT, discussion TEXT, outcome TEXT,
  order_potential NUMERIC(14,2) DEFAULT 0, next_action TEXT, next_follow_up DATE, photo TEXT,
  user_id INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS trips (
  id SERIAL PRIMARY KEY, trip_no TEXT UNIQUE, user_id INT REFERENCES users(id), trip_date DATE DEFAULT CURRENT_DATE,
  started_at TIMESTAMPTZ DEFAULT now(), start_lat NUMERIC(10,6), start_lng NUMERIC(10,6), start_place TEXT, start_odo NUMERIC(10,1),
  ended_at TIMESTAMPTZ, end_lat NUMERIC(10,6), end_lng NUMERIC(10,6), end_place TEXT, end_odo NUMERIC(10,1),
  gps_km NUMERIC(10,2) DEFAULT 0, vehicle TEXT, status TEXT DEFAULT 'Active', remarks TEXT);
CREATE TABLE IF NOT EXISTS trip_points (
  id SERIAL PRIMARY KEY, trip_id INT REFERENCES trips(id) ON DELETE CASCADE, ts TIMESTAMPTZ DEFAULT now(),
  lat NUMERIC(10,6) NOT NULL, lng NUMERIC(10,6) NOT NULL, accuracy NUMERIC(8,1), kind TEXT DEFAULT 'track',
  visit_id INT REFERENCES visits(id), label TEXT);
CREATE INDEX IF NOT EXISTS trip_points_trip ON trip_points(trip_id, ts);
ALTER TABLE users ADD COLUMN IF NOT EXISTS track_token TEXT;
ALTER TABLE trips ADD COLUMN IF NOT EXISTS road_km NUMERIC(10,2);
ALTER TABLE trips ADD COLUMN IF NOT EXISTS road_km_at TIMESTAMPTZ;
ALTER TABLE trips ADD COLUMN IF NOT EXISTS source TEXT DEFAULT 'app';
ALTER TABLE customers ADD COLUMN IF NOT EXISTS customer_type TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS area TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS dsr_name TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS birthday DATE;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS anniversary DATE;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS programme TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS source TEXT;
ALTER TABLE products ADD COLUMN IF NOT EXISTS coil_sw NUMERIC(10,3) DEFAULT 0;
ALTER TABLE quote_items ADD COLUMN IF NOT EXISTS length_in NUMERIC(6,2) DEFAULT 0;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS length_in NUMERIC(6,2) DEFAULT 0;
CREATE TABLE IF NOT EXISTS list_items (id SERIAL PRIMARY KEY, list TEXT NOT NULL, value TEXT NOT NULL, sort INT DEFAULT 0,
  active BOOLEAN DEFAULT TRUE, UNIQUE(list, value));
CREATE TABLE IF NOT EXISTS purlin_sections (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, ptype TEXT DEFAULT 'Z',
  thickness NUMERIC(6,2), gsm INT, kg_per_m NUMERIC(8,3) NOT NULL, active BOOLEAN DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS files (id SERIAL PRIMARY KEY, owner_type TEXT, owner_id INT, name TEXT, mime TEXT, size INT,
  data BYTEA, uploaded_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS files_owner ON files(owner_type, owner_id);
CREATE TABLE IF NOT EXISTS coils (id SERIAL PRIMARY KEY, coil_no TEXT UNIQUE NOT NULL, supplier TEXT, works TEXT,
  invoice_no TEXT, invoice_date DATE, product TEXT, brand TEXT, thickness NUMERIC(6,3), width_mm NUMERIC(8,1), colour TEXT,
  grade TEXT, coating_gsm INT, heat_no TEXT, tc_no TEXT, weight_mt NUMERIC(10,3) NOT NULL, rate_pmt NUMERIC(12,2),
  truck_no TEXT, location TEXT, closed BOOLEAN DEFAULT FALSE, remarks TEXT, file_id INT REFERENCES files(id),
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS job_cards (id SERIAL PRIMARY KEY, jc_no TEXT UNIQUE NOT NULL, jc_date DATE DEFAULT CURRENT_DATE,
  jc_time TEXT, kind TEXT DEFAULT 'sheet', order_id INT REFERENCES orders(id), customer_id INT REFERENCES customers(id),
  customer_name TEXT, section_id INT REFERENCES purlin_sections(id), dsr_name TEXT, prepared_by TEXT, checked_by TEXT,
  operator TEXT, status TEXT DEFAULT 'Open', remarks TEXT, source TEXT DEFAULT 'app', created_by INT REFERENCES users(id),
  created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS job_cards_date ON job_cards(jc_date);
CREATE TABLE IF NOT EXISTS job_card_lines (id SERIAL PRIMARY KEY, job_card_id INT REFERENCES job_cards(id) ON DELETE CASCADE,
  sl INT, brand TEXT, thickness NUMERIC(6,3), colour TEXT, type TEXT, sheet_width NUMERIC(8,3), length_ft NUMERIC(10,3),
  length_in NUMERIC(6,2), coil_sw NUMERIC(10,3), nos NUMERIC(10,2), qty NUMERIC(14,3), unit TEXT, remarks TEXT,
  coil_id INT REFERENCES coils(id), coil_in_wt NUMERIC(10,2), coil_out_wt NUMERIC(10,2), mark TEXT, length_mm NUMERIC(10,1),
  order_item_id INT REFERENCES order_items(id), sort INT DEFAULT 0);
CREATE INDEX IF NOT EXISTS jcl_card ON job_card_lines(job_card_id);
CREATE INDEX IF NOT EXISTS jcl_coil ON job_card_lines(coil_id);
CREATE TABLE IF NOT EXISTS import_log (key TEXT PRIMARY KEY, info TEXT, done_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS petty_cash (id SERIAL PRIMARY KEY, entry_date DATE NOT NULL DEFAULT CURRENT_DATE, given_to TEXT,
  account_head TEXT, receipt NUMERIC(12,2) DEFAULT 0, expense NUMERIC(12,2) DEFAULT 0, remarks TEXT, source TEXT DEFAULT 'app',
  import_key TEXT UNIQUE, created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS petty_cash_date ON petty_cash(entry_date);
CREATE TABLE IF NOT EXISTS order_payments (id SERIAL PRIMARY KEY, order_id INT REFERENCES orders(id) ON DELETE CASCADE,
  pay_date DATE NOT NULL DEFAULT CURRENT_DATE, amount NUMERIC(14,2) NOT NULL, mode TEXT, reference TEXT, note TEXT,
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS order_payments_order ON order_payments(order_id);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS source TEXT DEFAULT 'app';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS doc_type TEXT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS gstin TEXT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS subtotal NUMERIC(14,2);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS tax NUMERIC(14,2);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS charges JSONB;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS terms TEXT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS file_id INT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS consignee TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS brand TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS thickness NUMERIC(6,3);
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS item_type TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS hsn TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS cuts JSONB;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS length_m NUMERIC(10,4);
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS needs_prod BOOLEAN DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS jsw_purchases (id SERIAL PRIMARY KEY, plant TEXT, product TEXT, coil_no TEXT UNIQUE, invoice_no TEXT,
  invoice_date DATE, category TEXT, qty_mt NUMERIC(10,3), price_pmt NUMERIC(12,2), coating TEXT, thickness NUMERIC(6,3),
  length_m NUMERIC(10,1), colour TEXT, hsn TEXT, transporter TEXT, vehicle_no TEXT, remarks TEXT, source TEXT DEFAULT 'import',
  created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS jswp_date ON jsw_purchases(invoice_date);
CREATE INDEX IF NOT EXISTS jswp_inv ON jsw_purchases(invoice_no);
CREATE TABLE IF NOT EXISTS jsw_credit_notes (id SERIAL PRIMARY KEY, fy TEXT, scheme TEXT, category TEXT, qty_mt NUMERIC(10,3),
  rate_pmt NUMERIC(12,2), rate_note TEXT, expected NUMERIC(14,2), received NUMERIC(14,2), received_on TEXT, cn_refs TEXT, remarks TEXT,
  import_key TEXT UNIQUE, created_by INT REFERENCES users(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS jsw_prices (id SERIAL PRIMARY KEY, title TEXT, thickness TEXT, width NUMERIC(8,1), gsm NUMERIC(6,1),
  landed NUMERIC(12,2), mop NUMERIC(12,2), gst NUMERIC(12,2), delivered NUMERIC(12,2), import_key TEXT UNIQUE, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS jsw_pvs (month TEXT PRIMARY KEY, purchase_mt NUMERIC(10,3), sheet_sales_mt NUMERIC(10,3),
  purlin_sales_mt NUMERIC(10,3), total_sales_mt NUMERIC(10,3));
CREATE TABLE IF NOT EXISTS jobwork_coils (id SERIAL PRIMARY KEY, received_on DATE, dc_ref TEXT, party TEXT, vehicle_no TEXT,
  description TEXT, colour TEXT, batch_no TEXT, qty_mt NUMERIC(10,3), meters NUMERIC(10,1), despatch_date TEXT, despatch_ref TEXT,
  crs_invoice TEXT, remarks TEXT, import_key TEXT UNIQUE, created_at TIMESTAMPTZ DEFAULT now());
ALTER TABLE users ADD COLUMN IF NOT EXISTS department TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS designation TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS manager_id INT REFERENCES users(id);
ALTER TABLE users ADD COLUMN IF NOT EXISTS emp_no TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS expense_category TEXT;
CREATE TABLE IF NOT EXISTS gatepasses (id SERIAL PRIMARY KEY, ref_no TEXT UNIQUE, type TEXT NOT NULL DEFAULT 'gatepass',
  on_duty BOOLEAN DEFAULT FALSE, req_date DATE NOT NULL DEFAULT CURRENT_DATE, requester_id INT REFERENCES users(id), purpose TEXT,
  out_time TEXT, in_time TEXT, approver_id INT REFERENCES users(id), status TEXT NOT NULL DEFAULT 'Pending',
  actioned_by INT REFERENCES users(id), actioned_at TIMESTAMPTZ, reject_reason TEXT, action_token TEXT, returned_at TIMESTAMPTZ,
  return_note TEXT, created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS gatepass_req ON gatepasses(requester_id);
CREATE TABLE IF NOT EXISTS expense_claims (id SERIAL PRIMARY KEY, ref_no TEXT UNIQUE, user_id INT REFERENCES users(id),
  form_type TEXT NOT NULL DEFAULT 'conveyance', period TEXT, lines JSONB NOT NULL DEFAULT '[]', total NUMERIC(12,2) DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'Draft', approver_id INT REFERENCES users(id), approved_by INT REFERENCES users(id), approved_at TIMESTAMPTZ,
  review_note TEXT, flags JSONB, paid_at TIMESTAMPTZ, paid_by INT REFERENCES users(id), paid_mode TEXT, paid_ref TEXT,
  petty_cash_id INT, action_token TEXT, submitted_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS claims_user ON expense_claims(user_id);
CREATE TABLE IF NOT EXISTS lead_events (id SERIAL PRIMARY KEY, channel TEXT, ext_id TEXT UNIQUE, phone TEXT, name TEXT, text TEXT,
  result TEXT, lead_id INT, payload JSONB, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS wa_contacts (phone TEXT PRIMARY KEY, name TEXT, status TEXT NOT NULL DEFAULT 'pending', how TEXT, note TEXT,
  conv TEXT, lead_id INT, decided_at TIMESTAMPTZ, last_at TIMESTAMPTZ DEFAULT now());
ALTER TABLE leads ADD COLUMN IF NOT EXISTS channel TEXT;
ALTER TABLE leads ADD COLUMN IF NOT EXISTS last_inbound_at TIMESTAMPTZ;
"""

DEFAULT_SETTINGS = {
    "max_discount_pct": "3",
    "quote_validity_days": "7",
    "company_name": "Crayon Roofings & Structures",
    "company_gstin": "",
    "company_address": "",
    "company_phone": "74012 33000",
    "company_email": "info@crayonroofings.com",
    "rate_bike": "3.5", "rate_car": "5", "food_limit_day": "500", "accom_limit_day": "1000",
    "gatepass_max_hours": "4", "requests_fallback_approver": "",
    "wa_tpl_gatepass_request": "crayon_gatepass_request", "wa_tpl_gatepass_result": "crayon_gatepass_result",
    "wa_tpl_claim_request": "crayon_claim_request", "wa_tpl_claim_result": "crayon_claim_result",
    "wa_tpl_lead_assigned": "crayon_lead_assigned", "wa_tpl_followup": "crayon_followup_reminder",
    "lead_owner_id": "", "lead_capture": "on", "web_origins": "https://crayonroofings.com, https://www.crayonroofings.com",
    "lead_words_crayon": "roofing, roof, roof sheet, roofing sheet, colour coated, color coated, profile sheet, crimp, polycarbonate, screw, "
                         "screws, self drilling, sds, electrode, electrodes, welding rod, grinding wheel, cutting wheel, turbo ventilator, "
                         "ventilator, air vent, purlin, purlins, agrico, colouron, pragati, radiance, silveron, deck sheet, decking, gutter, "
                         "ridge, flashing, crayon",
    "lead_words_other": "tmt, rebar, fe500, fe550, saria, binding wire, hr plate, ms plate, chequered, ismb, ismc, beam, beams, channel, angle, "
                        "joist, structural, hr coil, cr coil, crca, pipe, pipes, sail, peb, pre engineered, pre-engineered, steel building, "
                        "warehouse, factory shed, industrial shed, godown, mezzanine, turnkey, metfraa, bharat steel",
    "lead_ignore_words": "job, vacancy, resume, cv, salary, internship",
    "quote_terms": "1. Prices are ex-works unless freight is shown.\n2. GST as applicable.\n3. 100% payment before dispatch unless credit is approved.\n4. Lengths are cut to order; cut sheets are not returnable.\n5. Quote valid till the date shown.",
}

SAMPLE_PRODUCTS = [  # placeholders - replace with the real rate list
    ("JSW-CC-050", "JSW Colour Coated Sheet 0.50 mm (Trapezoidal)", "Sheet", "rft", 0, 18, 1.35, 3.5, "7210"),
    ("JSW-CC-045", "JSW Colour Coated Sheet 0.45 mm (Trapezoidal)", "Sheet", "rft", 0, 18, 1.22, 3.5, "7210"),
    ("JSW-GL-050", "JSW Galvalume Sheet 0.50 mm", "Sheet", "rft", 0, 18, 1.35, 3.5, "7210"),
    ("RIDGE-CC", "Ridge Cover (Colour Coated)", "Accessory", "rft", 0, 18, 0, 0, "7308"),
    ("FLASH-CC", "Flashing (Colour Coated)", "Accessory", "rft", 0, 18, 0, 0, "7308"),
    ("TATA-SDS-55", "Tata Agrico Self Drilling Screw 5.5x25", "Screw", "nos", 0, 18, 0, 0, "7318"),
    ("TATA-E6013-315", "Tata E6013 Welding Electrode 3.15 mm", "Consumable", "kg", 0, 18, 0, 0, "8311"),
]

_ready = False
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def today_ist():
    return dt.datetime.now(IST).date()


def db():
    if not DB_URL:
        raise HTTPException(500, "DATABASE_URL is not set")
    c = psycopg.connect(DB_URL, row_factory=dict_row, autocommit=True)
    try:
        c.execute("SET TIME ZONE 'Asia/Kolkata'")   # CURRENT_DATE / now() in India time, not UTC
        yield c
    finally:
        c.close()


def ensure_schema(c):
    global _ready
    if _ready:
        return
    c.execute(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        c.execute("INSERT INTO settings(key,val) VALUES(%s,%s) ON CONFLICT DO NOTHING", (k, v))
    if c.execute("SELECT count(*) n FROM products").fetchone()["n"] == 0:
        for p in SAMPLE_PRODUCTS:
            c.execute("INSERT INTO products(code,name,category,uom,rate,gst_pct,kg_per_rft,cover_width_ft,hsn)"
                      " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)", p)
    if c.execute("SELECT count(*) n FROM users").fetchone()["n"] == 0:
        em, pw = os.environ.get("ADMIN_EMAIL"), os.environ.get("ADMIN_PASSWORD")
        if em and pw:
            c.execute("INSERT INTO users(name,email,roles,pw_hash) VALUES('Admin',%s,'admin',%s)", (em.lower(), hash_pw(pw)))
    _ready = True
    auto_import(c)


def fy_code(d=None):
    d = d or today_ist()
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


def next_no(c, prefix):
    fy = fy_code()
    key = f"{prefix}/{fy}"
    n = c.execute("INSERT INTO counters(key,val) VALUES(%s,1) ON CONFLICT(key) DO UPDATE SET val=counters.val+1 RETURNING val",
                  (key,)).fetchone()["val"]
    return f"CRS/{prefix}/{fy}/{n:04d}"


def settings(c):
    return {r["key"]: r["val"] for r in c.execute("SELECT key,val FROM settings")}


# ---------------------------------------------------------------- auth
def hash_pw(pw, salt=None):
    salt = salt or os.urandom(16).hex()
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()


def check_pw(pw, stored):
    try:
        salt = stored.split("$", 1)[0]
        return hmac.compare_digest(hash_pw(pw, salt), stored)
    except Exception:
        return False


def _sig(uid, exp, pw_hash):
    # the password hash is part of the signature -> changing / resetting a password logs out every other device
    return hmac.new(SECRET.encode(), f"{uid}.{exp}.{(pw_hash or '')[-16:]}".encode(), "sha256").hexdigest()


def make_token(uid, pw_hash):
    exp = int(time.time()) + 7 * 86400
    return f"{uid}.{exp}.{_sig(uid, exp, pw_hash)}"


def read_token(tok):
    try:
        uid, exp, sig = tok.split(".")
        if int(exp) > time.time():
            return int(uid), int(exp), sig
    except Exception:
        pass
    return None


def roles_of(u):
    return {r.strip() for r in (u.get("roles") or "").split(",") if r.strip()}


def user(request: Request, c=Depends(db)):
    ensure_schema(c)
    t = read_token(request.cookies.get(COOKIE, ""))
    u = t and c.execute("SELECT id,name,email,mobile,roles,active,pw_hash FROM users WHERE id=%s", (t[0],)).fetchone()
    if not u or not u["active"] or not hmac.compare_digest(_sig(t[0], t[1], u["pw_hash"]), t[2]):
        raise HTTPException(401, "Please log in")
    u.pop("pw_hash")
    u["role_set"] = roles_of(u)
    return u


def need(u, *roles):
    if "admin" in u["role_set"] or u["role_set"] & set(roles):
        return
    raise HTTPException(403, "You do not have access to this action")


def D(x):
    try:
        return Decimal(str(x if x not in (None, "") else 0))
    except Exception:
        return Decimal(0)


def r2(x):
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


def clean(body, fields):
    return {k: (body.get(k) if body.get(k) != "" else None) for k in fields if k in body}


def upsert(c, table, fields, body, rid=None):
    data = clean(body, fields)
    if not data:
        raise HTTPException(400, "Nothing to save")
    if rid:
        sets = ", ".join(f"{k}=%s" for k in data)
        row = c.execute(f"UPDATE {table} SET {sets} WHERE id=%s RETURNING *", (*data.values(), rid)).fetchone()
        if not row:
            raise HTTPException(404, "Not found")
        return row
    cols = ", ".join(data)
    ph = ", ".join(["%s"] * len(data))
    return c.execute(f"INSERT INTO {table}({cols}) VALUES({ph}) RETURNING *", tuple(data.values())).fetchone()


# ---------------------------------------------------------------- auth routes
@app.post("/api/login")
async def login(request: Request, c=Depends(db)):
    ensure_schema(c)
    b = await request.json()
    u = c.execute("SELECT * FROM users WHERE email=%s AND active", ((b.get("email") or "").strip().lower(),)).fetchone()
    if not u or not check_pw(b.get("password") or "", u["pw_hash"]):
        raise HTTPException(401, "Wrong email or password")
    r = JSONResponse({"ok": True, "name": u["name"]})
    r.set_cookie(COOKIE, make_token(u["id"], u["pw_hash"]), max_age=7 * 86400, httponly=True, samesite="lax",
                 secure=request.url.scheme == "https")
    return r



# ---------------------------------------------------------------- forgot password (6-digit code on WhatsApp via WATI)
WATI_URL = re.sub(r"/api/v1/?$", "", os.environ.get("WATI_API_URL", "").strip().rstrip("/"))
WATI_TOKEN = os.environ.get("WATI_TOKEN", "").strip()
WATI_OTP_TEMPLATE = os.environ.get("WATI_OTP_TEMPLATE", "").strip() or "otp_password2"
WA_READY = bool(WATI_URL and WATI_TOKEN)
NOT_SET = "Password reset on WhatsApp is not set up yet. Ask your admin to reset your password in Admin > Users."


def wa_number(mobile):
    d = re.sub(r"\D", "", mobile or "")
    if len(d) == 10:
        d = "91" + d
    elif len(d) == 11 and d.startswith("0"):
        d = "91" + d[1:]
    return d if len(d) == 12 and d.startswith("91") else ""


def send_wa_code(number, code):
    if not WA_READY:
        raise HTTPException(503, NOT_SET)
    tok = WATI_TOKEN if WATI_TOKEN.lower().startswith("bearer ") else "Bearer " + WATI_TOKEN
    body = json.dumps({"template_name": WATI_OTP_TEMPLATE, "broadcast_name": "crayon_app_reset",
                       "parameters": [{"name": "1", "value": code}]}).encode()
    req = urllib.request.Request(f"{WATI_URL}/api/v1/sendTemplateMessage?whatsappNumber={number}", data=body,
                                 method="POST", headers={"Authorization": tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = (e.read() or b"").decode("utf-8", "ignore").strip()[:200]
        hint = {401: "WATI_TOKEN is wrong or expired", 403: "WATI_TOKEN is wrong or expired",
                404: "WATI_API_URL is wrong (use the API Endpoint from WATI > API Docs)"}.get(e.code, "")
        raise HTTPException(502, f"WhatsApp code not sent - WATI replied {e.code}" + (f" ({hint})" if hint else "")
                            + (f": {detail}" if detail else ""))
    except Exception as e:
        raise HTTPException(502, f"Could not reach WATI ({type(e).__name__}: {str(e)[:120]}). Check WATI_API_URL.")
    if j.get("result") is False and j.get("validWhatsAppNumber") is not False:
        raise HTTPException(502, "WATI did not send the code: " + str(j.get("info") or j.get("message") or j)[:200])
    if j.get("validWhatsAppNumber") is False:
        raise HTTPException(502, "WhatsApp could not deliver to the mobile number on your account. Ask your admin to check it.")


APP_URL = os.environ.get("APP_URL", "https://app.crayonroofings.com").rstrip("/")


def wa_template(mobile, template, params):
    """Best-effort WhatsApp template message (notifications). Never raises; returns True when WATI accepted it."""
    num = wa_number(mobile)
    if not (WA_READY and num and template):
        return False
    tok = WATI_TOKEN if WATI_TOKEN.lower().startswith("bearer ") else "Bearer " + WATI_TOKEN
    body = json.dumps({"template_name": template, "broadcast_name": template,
                       "parameters": [{"name": k, "value": (str(v) if v not in (None, "") else "-")[:900]} for k, v in params.items()]}).encode()
    try:
        req = urllib.request.Request(f"{WATI_URL}/api/v1/sendTemplateMessage?whatsappNumber={num}", data=body, method="POST",
                                     headers={"Authorization": tok, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            j = json.loads(r.read() or b"{}")
        return j.get("result") is not False
    except Exception as e:
        print("WATI send failed", template, e)
        return False


def _code_hash(uid, code):
    return hmac.new(SECRET.encode(), f"reset:{uid}:{code}".encode(), "sha256").hexdigest()


@app.post("/api/forgot")
async def forgot(request: Request, c=Depends(db)):
    ensure_schema(c)
    email = ((await request.json()).get("email") or "").strip().lower()
    if not email:
        raise HTTPException(400, "Enter your email")
    if not WA_READY:
        raise HTTPException(503, NOT_SET)
    u = c.execute("SELECT id,name,mobile FROM users WHERE email=%s AND active", (email,)).fetchone()
    generic = {"ok": True, "message": "If this email is registered with a WhatsApp number, a 6-digit code has been sent to it."}
    if not u:
        return generic
    num = wa_number(u["mobile"])
    if not num:
        return generic
    recent = c.execute("SELECT count(*) n FROM password_resets WHERE user_id=%s AND created_at > now() - interval '15 minutes'",
                       (u["id"],)).fetchone()["n"]
    if recent >= 3:
        raise HTTPException(429, "Too many requests. Please wait 15 minutes and try again.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    send_wa_code(num, code)
    c.execute("UPDATE password_resets SET used=TRUE WHERE user_id=%s AND NOT used", (u["id"],))
    c.execute("INSERT INTO password_resets(user_id,code_hash,expires_at) VALUES(%s,%s,now()+interval '10 minutes')",
              (u["id"], _code_hash(u["id"], code)))
    return {"ok": True, "message": f"A 6-digit code has been sent to your WhatsApp (******{num[-4:]})."}


@app.post("/api/reset")
async def reset_pw(request: Request, c=Depends(db)):
    ensure_schema(c)
    b = await request.json()
    email, code, new = (b.get("email") or "").strip().lower(), (b.get("code") or "").strip(), b.get("password") or ""
    if len(new) < 6:
        raise HTTPException(400, "New password must be at least 6 characters")
    u = c.execute("SELECT id FROM users WHERE email=%s AND active", (email,)).fetchone()
    r = u and c.execute("SELECT * FROM password_resets WHERE user_id=%s AND NOT used AND expires_at>now() "
                        "ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    if not r or r["attempts"] >= 5:
        raise HTTPException(400, "Code expired or not valid. Request a new code.")
    if not hmac.compare_digest(r["code_hash"], _code_hash(u["id"], code)):
        c.execute("UPDATE password_resets SET attempts=attempts+1 WHERE id=%s", (r["id"],))
        raise HTTPException(400, "Wrong code. Please check the WhatsApp message and try again.")
    c.execute("UPDATE password_resets SET used=TRUE WHERE id=%s", (r["id"],))
    c.execute("UPDATE users SET pw_hash=%s WHERE id=%s", (hash_pw(new), u["id"]))
    return {"ok": True}


@app.post("/api/logout")
def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE)
    return r


@app.get("/api/me")
def me(u=Depends(user)):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "roles": sorted(u["role_set"]), "build": BUILD}


@app.post("/api/me/password")
async def change_pw(request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json()
    row = c.execute("SELECT pw_hash FROM users WHERE id=%s", (u["id"],)).fetchone()
    if not check_pw(b.get("old") or "", row["pw_hash"]):
        raise HTTPException(400, "Current password is wrong")
    if len(b.get("new") or "") < 6:
        raise HTTPException(400, "New password must be at least 6 characters")
    h = hash_pw(b["new"])
    c.execute("UPDATE users SET pw_hash=%s WHERE id=%s", (h, u["id"]))
    r = JSONResponse({"ok": True})   # keep this device logged in, other devices are logged out
    r.set_cookie(COOKIE, make_token(u["id"], h), max_age=7 * 86400, httponly=True, samesite="lax",
                 secure=request.url.scheme == "https")
    return r


# ---------------------------------------------------------------- masters
CUST_F = ["name", "gstin", "contact_person", "mobile", "email", "address", "city", "state", "credit_limit", "active",
          "customer_type", "area", "dsr_name", "birthday", "anniversary", "programme"]
PROD_F = ["code", "name", "category", "uom", "rate", "gst_pct", "kg_per_rft", "cover_width_ft", "coil_sw", "hsn", "active"]


@app.get("/api/customers")
def customers(u=Depends(user), c=Depends(db)):
    return c.execute("SELECT * FROM customers ORDER BY name").fetchall()


@app.post("/api/customers")
@app.put("/api/customers/{rid}")
async def save_customer(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    if not rid and not (b.get("name") or "").strip():
        raise HTTPException(400, "Customer name is required")
    if (b.get("name") or "").strip():
        b["name"] = " ".join(b["name"].split())
        dup = c.execute("SELECT id FROM customers WHERE lower(name)=lower(%s) AND id<>%s", (b["name"], rid or 0)).fetchone()
        if dup:
            raise HTTPException(400, f"Customer '{b['name']}' already exists - pick it from the list, or add the area/city to the name")
    return upsert(c, "customers", CUST_F, b, rid)


@app.get("/api/products")
def products(u=Depends(user), c=Depends(db)):
    return c.execute("SELECT * FROM products ORDER BY category, name").fetchall()


@app.post("/api/products")
@app.put("/api/products/{rid}")
async def save_product(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    return upsert(c, "products", PROD_F, await request.json(), rid)


@app.get("/api/users")
def users(u=Depends(user), c=Depends(db)):
    return c.execute("SELECT u.id,u.name,u.email,u.mobile,u.roles,u.active,u.department,u.designation,u.manager_id,u.emp_no,"
                     "u.expense_category,m.name manager FROM users u LEFT JOIN users m ON m.id=u.manager_id ORDER BY u.name").fetchall()


@app.post("/api/users")
@app.put("/api/users/{rid}")
async def save_user(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    b = await request.json()
    if b.get("email"):
        b["email"] = b["email"].strip().lower()
    if b.get("password"):
        b["pw_hash"] = hash_pw(b["password"])
    elif not rid:
        raise HTTPException(400, "Password is required for a new user")
    if rid and str(b.get("manager_id") or "") == str(rid):
        raise HTTPException(400, "A person cannot be their own reporting manager")
    b["manager_id"] = int(b["manager_id"]) if str(b.get("manager_id") or "").isdigit() else None
    row = upsert(c, "users", ["name", "email", "mobile", "roles", "active", "pw_hash", "department", "designation", "manager_id",
                              "emp_no", "expense_category"], b, rid)
    row.pop("pw_hash", None)
    return row


@app.get("/api/settings")
def get_settings(u=Depends(user), c=Depends(db)):
    return settings(c)


@app.put("/api/settings")
async def put_settings(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    for k, v in (await request.json()).items():
        c.execute("INSERT INTO settings(key,val) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET val=EXCLUDED.val", (k, str(v)))
    return settings(c)


# ---------------------------------------------------------------- enquiries
ENQ_F = ["enq_date", "source", "customer_id", "contact_name", "mobile", "site_location", "requirement",
         "owner_id", "status", "follow_up", "lost_reason"]


@app.get("/api/enquiries")
def enquiries(status: str = "", u=Depends(user), c=Depends(db)):
    q = ("SELECT e.*, cu.name customer, us.name owner FROM enquiries e LEFT JOIN customers cu ON cu.id=e.customer_id "
         "LEFT JOIN users us ON us.id=e.owner_id")
    args = ()
    if status:
        q += " WHERE e.status=%s"
        args = (status,)
    return c.execute(q + " ORDER BY e.id DESC LIMIT 500", args).fetchall()


@app.post("/api/enquiries")
@app.put("/api/enquiries/{rid}")
async def save_enquiry(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    if not rid:
        b["enq_no"] = next_no(c, "ENQ")
        b.setdefault("owner_id", u["id"])
        return upsert(c, "enquiries", ENQ_F + ["enq_no"], b)
    return upsert(c, "enquiries", ENQ_F, b, rid)


# ---------------------------------------------------------------- quotations
def calc_line(it, prod):
    ft, inch, pcs = D(it.get("length_ft")), D(it.get("length_in")), D(it.get("pcs"))
    L = ft + inch / 12
    uom = it.get("uom") or (prod or {}).get("uom") or "nos"
    csw = D((prod or {}).get("coil_sw"))
    if uom == "sqm" and L > 0:
        qty = L * Decimal("0.305") * (csw if csw > 0 else Decimal(4)) * pcs   # same as the job card: ft x 0.305 x 4 x nos
    elif uom == "kg" and L > 0 and csw > 0:
        qty = L * Decimal("0.305") * csw * pcs                                # coil_sw = kg per running metre
    elif uom == "rft" and L > 0:
        qty = L * pcs
    elif uom == "kg" and L > 0 and prod and D(prod["kg_per_rft"]) > 0:
        qty = L * pcs * D(prod["kg_per_rft"])
    elif uom == "sqft" and L > 0 and prod and D(prod["cover_width_ft"]) > 0:
        qty = L * pcs * D(prod["cover_width_ft"])
    else:
        qty = D(it.get("qty")) if D(it.get("qty")) > 0 else pcs
    rate = D(it.get("rate")) if it.get("rate") not in (None, "") else D((prod or {}).get("rate"))
    gst = D(it.get("gst_pct")) if it.get("gst_pct") not in (None, "") else D((prod or {}).get("gst_pct", 18))
    qty = qty.quantize(Decimal("0.001"), ROUND_HALF_UP)
    if pcs <= 0 and qty > 0:   # quantity-only line (screws, electrodes, kg items): give it pcs so it can be dispatched
        pcs = qty if uom in ("nos", "box") else Decimal(1)
    return {"product_id": it.get("product_id") or None, "description": it.get("description") or (prod or {}).get("name"),
            "colour": it.get("colour"), "length_ft": ft, "length_in": inch, "pcs": pcs, "qty": qty, "uom": uom,
            "rate": rate, "gst_pct": gst, "amount": r2(qty * rate)}


def totals(lines, disc_pct, freight):
    sub = sum((l["amount"] for l in lines), Decimal(0))
    disc_pct = D(disc_pct)
    disc = r2(sub * disc_pct / 100)
    gst = r2(sum((l["amount"] * (1 - disc_pct / 100) * l["gst_pct"] / 100 for l in lines), Decimal(0)))
    total = r2(sub - disc + gst + D(freight))
    return {"subtotal": r2(sub), "discount_amt": disc, "gst_amt": gst, "total": total}


def write_items(c, table, fk, pid, lines):
    c.execute(f"DELETE FROM {table} WHERE {fk}=%s", (pid,))
    for i, l in enumerate(lines):
        c.execute(f"INSERT INTO {table}({fk},product_id,description,colour,length_ft,length_in,pcs,qty,uom,rate,gst_pct,amount,sort)"
                  " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (pid, l["product_id"], l["description"], l["colour"], l["length_ft"], l["length_in"], l["pcs"], l["qty"], l["uom"],
                   l["rate"], l["gst_pct"], l["amount"], i))


def build_lines(c, items):
    prods = {p["id"]: p for p in c.execute("SELECT * FROM products")}
    lines = [calc_line(it, prods.get(int(it["product_id"])) if it.get("product_id") else None) for it in items or []]
    lines = [l for l in lines if l["qty"] > 0 or l["description"]]
    if not lines:
        raise HTTPException(400, "Add at least one item")
    return lines


@app.get("/api/quotes")
def quotes(status: str = "", u=Depends(user), c=Depends(db)):
    q = ("SELECT q.*, cu.name customer, e.enq_no FROM quotes q JOIN customers cu ON cu.id=q.customer_id "
         "LEFT JOIN enquiries e ON e.id=q.enquiry_id")
    args = ()
    if status:
        q += " WHERE q.status=%s"
        args = (status,)
    return c.execute(q + " ORDER BY q.id DESC LIMIT 500", args).fetchall()


@app.get("/api/quotes/{rid}")
def quote(rid: int, u=Depends(user), c=Depends(db)):
    q = c.execute("SELECT q.*, cu.name customer FROM quotes q JOIN customers cu ON cu.id=q.customer_id WHERE q.id=%s",
                  (rid,)).fetchone()
    if not q:
        raise HTTPException(404, "Quote not found")
    q["items"] = c.execute("SELECT * FROM quote_items WHERE quote_id=%s ORDER BY sort", (rid,)).fetchall()
    return q


@app.post("/api/quotes")
@app.put("/api/quotes/{rid}")
async def save_quote(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    if not b.get("customer_id"):
        raise HTTPException(400, "Select a customer")
    with c.transaction():
        lines = build_lines(c, b.get("items"))
        t = totals(lines, b.get("discount_pct"), b.get("freight"))
        head = {**clean(b, ["customer_id", "enquiry_id", "quote_date", "valid_till", "discount_pct", "freight", "terms", "notes"]), **t}
        if rid:
            cur = c.execute("SELECT status FROM quotes WHERE id=%s", (rid,)).fetchone()
            if not cur:
                raise HTTPException(404, "Quote not found")
            if cur["status"] != "Draft":
                raise HTTPException(400, f"This quote is {cur['status']} - it cannot be changed. Click 'New revision' to change prices or items.")
            row = upsert(c, "quotes", list(head), head, rid)
        else:
            s = settings(c)
            if not head.get("valid_till"):
                head["valid_till"] = str(today_ist() + dt.timedelta(days=int(s.get("quote_validity_days") or 7)))
            if not head.get("terms"):
                head["terms"] = s.get("quote_terms")
            head.update(quote_no=next_no(c, "QT"), rev=0, created_by=u["id"])
            row = upsert(c, "quotes", list(head), head)
            if b.get("enquiry_id"):
                c.execute("UPDATE enquiries SET status='Quoted' WHERE id=%s AND status='Open'", (b["enquiry_id"],))
        write_items(c, "quote_items", "quote_id", row["id"], lines)
    return quote(row["id"], u, c)


@app.post("/api/quotes/{rid}/revise")
def revise_quote(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    with c.transaction():
        q = quote(rid, u, c)
        if c.execute("SELECT 1 FROM quotes WHERE quote_no=%s AND status='Accepted'", (q["quote_no"],)).fetchone():
            raise HTTPException(400, "This quotation is already converted to a sales order - it cannot be revised")
        maxrev = c.execute("SELECT max(rev) m FROM quotes WHERE quote_no=%s", (q["quote_no"],)).fetchone()["m"]
        days = int(settings(c).get("quote_validity_days") or 7)
        new = c.execute(
            "INSERT INTO quotes(quote_no,rev,enquiry_id,customer_id,valid_till,discount_pct,freight,subtotal,discount_amt,"
            "gst_amt,total,terms,notes,status,created_by) SELECT quote_no,%s,enquiry_id,customer_id,%s,discount_pct,"
            "freight,subtotal,discount_amt,gst_amt,total,terms,notes,'Draft',%s FROM quotes WHERE id=%s RETURNING id",
            (maxrev + 1, today_ist() + dt.timedelta(days=days), u["id"], rid)).fetchone()["id"]
        c.execute("INSERT INTO quote_items(quote_id,product_id,description,colour,length_ft,length_in,pcs,qty,uom,rate,gst_pct,amount,sort)"
                  " SELECT %s,product_id,description,colour,length_ft,length_in,pcs,qty,uom,rate,gst_pct,amount,sort FROM quote_items"
                  " WHERE quote_id=%s", (new, rid))
        c.execute("UPDATE quotes SET status='Revised' WHERE id=%s AND status IN ('Draft','Sent')", (rid,))
    return quote(new, u, c)


@app.post("/api/quotes/{rid}/status")
async def quote_status(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    st = (await request.json()).get("status")
    allowed = {"Sent": ("Draft",), "Rejected": ("Draft", "Sent")}
    if st not in allowed:
        raise HTTPException(400, "Invalid status")
    cur = c.execute("SELECT status FROM quotes WHERE id=%s", (rid,)).fetchone()
    if not cur:
        raise HTTPException(404, "Quote not found")
    if cur["status"] not in allowed[st]:
        raise HTTPException(400, f"Quote is {cur['status']} - cannot mark it {st}")
    c.execute("UPDATE quotes SET status=%s WHERE id=%s", (st, rid))
    if st == "Rejected":
        c.execute("UPDATE enquiries SET status='Lost' WHERE id=(SELECT enquiry_id FROM quotes WHERE id=%s)", (rid,))
    return {"ok": True}


# ---------------------------------------------------------------- sales orders
def approval_reasons(c, q, advance, exclude_order=None, items=None):
    s = settings(c)
    why = []
    zero = [i.get("description") or "item" for i in (items or []) if D(i.get("rate")) <= 0]
    if zero or D(q["total"]) <= 0:
        why.append("Rate is 0 for: " + (", ".join(zero[:5]) or "the whole order"))
    if D(q["discount_pct"]) > D(s.get("max_discount_pct") or 0):
        why.append(f"Discount {q['discount_pct']}% is above the {s.get('max_discount_pct')}% limit")
    cust = c.execute("SELECT credit_limit FROM customers WHERE id=%s", (q["customer_id"],)).fetchone()
    # unpaid = every order not Rejected/Closed (Dispatched counts until the order is Closed after payment)
    open_bal = c.execute("SELECT coalesce(sum(o.total-o.advance-coalesce((SELECT sum(p.amount) FROM order_payments p WHERE p.order_id=o.id),0)),0) b"
                         " FROM orders o WHERE o.customer_id=%s AND o.status NOT IN ('Rejected','Closed') AND o.id<>%s"
                         " AND coalesce(o.source,'app')<>'tally'",
                         (q["customer_id"], exclude_order or 0)).fetchone()["b"]
    exposure = D(open_bal) + D(q["total"]) - D(advance)
    limit = D(cust["credit_limit"])
    if exposure > limit:
        why.append(f"Credit exposure Rs {exposure:,.0f} is above the credit limit Rs {limit:,.0f}")
    return why


@app.post("/api/quotes/{rid}/convert")
async def convert(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    with c.transaction():
        q = quote(rid, u, c)
        if q["status"] not in ("Draft", "Sent"):
            raise HTTPException(400, f"This quote is {q['status']} and cannot be converted")
        if q["valid_till"] and q["valid_till"] < today_ist():
            raise HTTPException(400, f"This quote expired on {q['valid_till']:%d-%m-%Y}. Click 'New revision' to confirm today's prices.")
        dup = c.execute("SELECT o.so_no FROM orders o JOIN quotes x ON x.id=o.quote_id WHERE o.status<>'Rejected' AND "
                        "(x.quote_no=%s OR (%s::int IS NOT NULL AND x.enquiry_id=%s)) LIMIT 1",
                        (q["quote_no"], q["enquiry_id"], q["enquiry_id"])).fetchone()
        if dup:
            raise HTTPException(400, f"Sales order {dup['so_no']} already exists for this quotation / enquiry")
        if D(b.get("advance")) < 0 or D(b.get("advance")) > D(q["total"]):
            raise HTTPException(400, f"Advance must be between 0 and the order total Rs {D(q['total']):,.2f}")
        why = approval_reasons(c, q, b.get("advance"), items=q.get("items"))
        st = "Pending Approval" if why else "Approved"
        o = c.execute("INSERT INTO orders(so_no,quote_id,customer_id,delivery_date,customer_po,total,advance,status,"
                      "approval_reason,site_address,notes,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (next_no(c, "SO"), rid, q["customer_id"], b.get("delivery_date") or None, b.get("customer_po"),
                       q["total"], D(b.get("advance")), st, "; ".join(why) or None, b.get("site_address"), b.get("notes"),
                       u["id"])).fetchone()["id"]
        c.execute("INSERT INTO order_items(order_id,product_id,description,colour,length_ft,length_in,pcs,qty,uom,rate,gst_pct,amount,sort)"
                  " SELECT %s,product_id,description,colour,length_ft,length_in,pcs,qty,uom,rate,gst_pct,amount,sort FROM quote_items"
                  " WHERE quote_id=%s", (o, rid))
        c.execute("UPDATE quotes SET status='Accepted' WHERE id=%s", (rid,))
        if q["enquiry_id"]:
            c.execute("UPDATE enquiries SET status='Won' WHERE id=%s", (q["enquiry_id"],))
    return order(o, u, c)


@app.get("/api/orders")
def orders(status: str = "", u=Depends(user), c=Depends(db)):
    q = ("SELECT o.*, cu.name customer, qt.quote_no, qt.rev, o.total-o.advance-coalesce((SELECT sum(p.amount) FROM order_payments p"
         " WHERE p.order_id=o.id),0) balance FROM orders o JOIN customers cu ON cu.id=o.customer_id LEFT JOIN quotes qt ON qt.id=o.quote_id")
    args = ()
    if status:
        q += " WHERE o.status=%s"
        args = (status,)
    return c.execute(q + " ORDER BY o.id DESC LIMIT 500", args).fetchall()


@app.get("/api/orders/{rid}")
def order(rid: int, u=Depends(user), c=Depends(db)):
    o = c.execute("SELECT o.*, cu.name customer, cu.mobile customer_mobile, ap.name approved_by_name FROM orders o "
                  "JOIN customers cu ON cu.id=o.customer_id LEFT JOIN users ap ON ap.id=o.approved_by WHERE o.id=%s",
                  (rid,)).fetchone()
    if not o:
        raise HTTPException(404, "Order not found")
    o["items"] = c.execute(
        "SELECT oi.*, coalesce((SELECT sum(done_pcs) FROM cutting WHERE order_item_id=oi.id),0) cut_pcs,"
        " coalesce((SELECT sum(di.pcs) FROM dispatch_items di WHERE di.order_item_id=oi.id),0) dispatched_pcs,"
        " coalesce((SELECT sum(di.qty) FROM dispatch_items di WHERE di.order_item_id=oi.id),0) dispatched_qty,"
        " coalesce((SELECT sum(CASE WHEN upper(l.unit)='KG' AND oi.uom='mt' THEN l.qty/1000 ELSE l.qty END) FROM job_card_lines l"
        "  JOIN job_cards j ON j.id=l.job_card_id WHERE l.order_item_id=oi.id AND j.status='Done'),0) produced_qty,"
        " coalesce((SELECT sum(l.nos) FROM job_card_lines l JOIN job_cards j ON j.id=l.job_card_id"
        "  WHERE l.order_item_id=oi.id AND j.status='Done'),0) produced_pcs,"
        " (coalesce(oi.needs_prod,FALSE) OR coalesce(oi.length_ft,0)>0) prod_item"
        " FROM order_items oi WHERE order_id=%s ORDER BY sort", (rid,)).fetchall()
    for it in o["items"]:
        it.update(dispatch_check(it))
    o["cutting"] = c.execute("SELECT * FROM cutting WHERE order_id=%s ORDER BY id", (rid,)).fetchall()
    o["dispatches"] = c.execute("SELECT * FROM dispatches WHERE order_id=%s ORDER BY id", (rid,)).fetchall()
    o["payments"] = c.execute("SELECT p.*, us.name by_name FROM order_payments p LEFT JOIN users us ON us.id=p.created_by"
                              " WHERE p.order_id=%s ORDER BY p.pay_date, p.id", (rid,)).fetchall() if o.get("source") != "tally" else []
    o["paid"] = D(o["advance"]) + sum((D(p["amount"]) for p in o["payments"]), Decimal(0))
    o["balance"] = D(o["total"]) - o["paid"]
    o["needs_production"] = any(i["prod_item"] for i in o["items"])
    o["tolerance_pct"] = float(TOL * 100)
    return o


TOL = Decimal("0.02")   # +-2% between SO qty, production and dispatch


def dispatch_check(it):
    """SO qty vs produced vs dispatched for one item, in the SO unit."""
    so, made, sent = D(it["qty"]), D(it["produced_qty"]), D(it["dispatched_qty"])
    can = (made if it["prod_item"] else so) * (1 + TOL) - sent
    can = min(can, so * (1 + TOL) - sent)
    flags = []
    if it["prod_item"] and made > 0 and so > 0 and abs(made - so) > so * TOL:
        flags.append(f"Produced {made:,.3f} is {(made - so) / so * 100:+.1f}% vs SO")
    if so > 0 and sent > so * (1 + TOL):
        flags.append(f"Dispatched {sent:,.3f} is more than SO +{TOL * 100:.0f}%")
    done = so > 0 and sent >= so * (1 - TOL)
    return {"can_dispatch": max(can, Decimal(0)).quantize(Decimal("0.001")),
            "balance_qty": max(so - sent, Decimal(0)).quantize(Decimal("0.001")), "fully_dispatched": done, "flags": flags}


def close_if_paid(c, oid):
    """A fully dispatched order whose balance is paid is Closed automatically."""
    c.execute("UPDATE orders o SET status='Closed' WHERE o.id=%s AND o.status='Dispatched' AND o.total-o.advance-"
              "coalesce((SELECT sum(p.amount) FROM order_payments p WHERE p.order_id=o.id),0) <= 0.5", (oid,))


# ================================================================ SALES ORDERS FROM TALLY (PDF upload)
@app.post("/api/orders/tally-upload")
async def tally_upload(request: Request, name: str = "sales-order.pdf", u=Depends(user), c=Depends(db)):
    """Body = the PDF printed from Tally (Sales Order / Proforma Invoice / Job Work)."""
    need(u, "sales", "production", "dispatch")
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > MAX_FILE:
        raise HTTPException(400, "File is larger than 4 MB")
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import tally_so
    try:
        d = tally_so.parse(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not read this PDF ({e.__class__.__name__}). Is it a Tally sales order print?")
    buyer = d["buyer"] or d["consignee"] or {}
    if not buyer.get("name"):
        raise HTTPException(400, "Could not find the buyer name in this PDF")
    with c.transaction():
        cu = None
        if buyer.get("gstin"):
            cu = c.execute("SELECT id FROM customers WHERE upper(gstin)=%s ORDER BY id LIMIT 1", (buyer["gstin"],)).fetchone()
        if not cu:
            cu = c.execute("SELECT id FROM customers WHERE lower(name)=lower(%s) ORDER BY id LIMIT 1", (buyer["name"],)).fetchone()
        new_customer = not cu
        if cu:
            c.execute("UPDATE customers SET gstin=coalesce(nullif(gstin,''),%s), address=coalesce(nullif(address,''),%s) WHERE id=%s",
                      (buyer.get("gstin"), buyer.get("address") or None, cu["id"]))
        else:
            cu = c.execute("INSERT INTO customers(name,gstin,address,state) VALUES(%s,%s,%s,%s) RETURNING id",
                           (buyer["name"], buyer.get("gstin"), buyer.get("address") or None, buyer.get("state") or "Tamil Nadu")).fetchone()
        old = c.execute("SELECT id, status FROM orders WHERE so_no=%s", (d["so_no"],)).fetchone()
        replaced = False
        if old:
            busy = c.execute("SELECT (SELECT count(*) FROM job_cards WHERE order_id=%s) jc,"
                             " (SELECT count(*) FROM dispatches WHERE order_id=%s) dc", (old["id"], old["id"])).fetchone()
            if busy["jc"] or busy["dc"]:
                raise HTTPException(400, f"{d['so_no']} is already in the app with {busy['jc']} job card(s) and {busy['dc']} dispatch(es)"
                                         " - it cannot be replaced. Delete those first or ask admin.")
            c.execute("DELETE FROM order_items WHERE order_id=%s", (old["id"],))
            c.execute("DELETE FROM files WHERE owner_type='order' AND owner_id=%s AND name LIKE 'Tally %%'", (old["id"],))
            oid, replaced = old["id"], True
            c.execute("UPDATE orders SET customer_id=%s, so_date=%s, total=%s, subtotal=%s, tax=%s, charges=%s, terms=%s, doc_type=%s,"
                      " gstin=%s, consignee=%s WHERE id=%s",
                      (cu["id"], d["so_date"], d["total"] or 0, d["subtotal"], d["tax"], json.dumps(d["charges"]), d.get("terms"),
                       d["doc_type"], buyer.get("gstin"), (d["consignee"] or {}).get("name"), oid))
        else:
            q = c.execute("SELECT id, enquiry_id FROM quotes WHERE customer_id=%s AND status IN ('Draft','Sent') "
                          "AND quote_date >= %s::date - 45 ORDER BY id DESC LIMIT 1", (cu["id"], d["so_date"] or today_ist())).fetchone()
            oid = c.execute(
                "INSERT INTO orders(so_no,quote_id,customer_id,so_date,total,subtotal,tax,charges,terms,doc_type,gstin,consignee,status,"
                "approval_reason,approved_by,approved_at,source,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Approved',"
                "'Raised in Tally',%s,now(),'tally',%s) RETURNING id",
                (d["so_no"], q and q["id"], cu["id"], d["so_date"], d["total"] or 0, d["subtotal"], d["tax"], json.dumps(d["charges"]),
                 d.get("terms"), d["doc_type"], buyer.get("gstin"), (d["consignee"] or {}).get("name"), u["id"], u["id"])).fetchone()["id"]
            if q:
                c.execute("UPDATE quotes SET status='Accepted' WHERE id=%s", (q["id"],))
                if q["enquiry_id"]:
                    c.execute("UPDATE enquiries SET status='Won' WHERE id=%s", (q["enquiry_id"],))
        for i, it in enumerate(d["items"]):
            L = D(it.get("length_m")) / Decimal("0.3048") if it.get("length_m") else None
            c.execute("INSERT INTO order_items(order_id,description,colour,length_ft,pcs,qty,uom,rate,gst_pct,amount,sort,brand,thickness,"
                      "item_type,hsn,cuts,notes,length_m,needs_prod) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (oid, it["description"], it.get("colour"), L and L.quantize(Decimal("0.001")), it.get("pcs") or 0, it["qty"] or 0,
                       it["uom"], it["rate"] or 0, 18, it["amount"] or 0, i, it.get("brand"), it.get("thickness"), it.get("type"),
                       it.get("hsn"), json.dumps(it["cuts"]), it.get("notes") or None, it.get("length_m"), it["needs_prod"]))
        c.execute("INSERT INTO files(owner_type,owner_id,name,mime,size,data,uploaded_by) VALUES('order',%s,%s,'application/pdf',%s,%s,%s)",
                  (oid, ("Tally " + name)[:200], len(data), data, u["id"]))
        c.execute("UPDATE orders SET file_id=(SELECT max(id) FROM files WHERE owner_type='order' AND owner_id=%s) WHERE id=%s", (oid, oid))
    return {"id": oid, "so_no": d["so_no"], "doc_type": d["doc_type"], "customer": buyer["name"], "new_customer": new_customer,
            "replaced": replaced, "items": len(d["items"]), "total": d["total"], "warnings": d["warnings"]}


@app.post("/api/orders/{rid}/payments")
async def add_payment(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales", "accounts")
    b = await request.json()
    amt = D(b.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "Enter the amount received")
    with c.transaction():
        o = order(rid, u, c)
        if o["status"] in ("Rejected", "Pending Approval"):
            raise HTTPException(400, f"Order is {o['status']}")
        if amt > o["balance"] + Decimal("0.5"):
            raise HTTPException(400, f"Amount is more than the balance Rs {o['balance']:,.2f}")
        c.execute("INSERT INTO order_payments(order_id,pay_date,amount,mode,reference,note,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                  (rid, b.get("pay_date") or today_ist(), amt, b.get("mode"), b.get("reference"), b.get("note"), u["id"]))
        close_if_paid(c, rid)
    return order(rid, u, c)


@app.delete("/api/payments/{pid}")
def del_payment(pid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    with c.transaction():
        p = c.execute("DELETE FROM order_payments WHERE id=%s RETURNING order_id", (pid,)).fetchone()
        if p:   # reopen a Closed order if money is now due again
            c.execute("UPDATE orders o SET status='Dispatched' WHERE o.id=%s AND o.status='Closed' AND o.total-o.advance-"
                      "coalesce((SELECT sum(x.amount) FROM order_payments x WHERE x.order_id=o.id),0) > 0.5", (p["order_id"],))
    return {"ok": True}


@app.post("/api/orders/{rid}/approve")
async def approve(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "approver")
    b = await request.json()
    st = "Approved" if b.get("decision") == "approve" else "Rejected"
    row = c.execute("UPDATE orders SET status=%s, approved_by=%s, approved_at=now(), approval_note=%s "
                    "WHERE id=%s AND status='Pending Approval' RETURNING id", (st, u["id"], b.get("note"), rid)).fetchone()
    if not row:
        raise HTTPException(400, "This order is not waiting for approval")
    return order(rid, u, c)


@app.put("/api/orders/{rid}")
async def update_order(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    with c.transaction():
        o = c.execute("SELECT o.*, coalesce(q.discount_pct,0) discount_pct FROM orders o LEFT JOIN quotes q ON q.id=o.quote_id"
                      " WHERE o.id=%s FOR UPDATE OF o", (rid,)).fetchone()
        if not o:
            raise HTTPException(404, "Order not found")
        if "advance" in b:
            paid = c.execute("SELECT coalesce(sum(amount),0) v FROM order_payments WHERE order_id=%s", (rid,)).fetchone()["v"]
            if D(b.get("advance")) < 0 or D(b.get("advance")) + D(paid) > D(o["total"]):
                raise HTTPException(400, f"Advance + payments cannot be more than the order total Rs {D(o['total']):,.2f}")
        row = upsert(c, "orders", ["delivery_date", "customer_po", "advance", "site_address", "notes"], b, rid)
        if "advance" in b and D(b.get("advance")) < D(o["advance"]) and o["status"] not in ("Pending Approval", "Rejected"):
            # advance reduced after approval -> check again; no way around the approval by editing the advance
            items = c.execute("SELECT description, rate FROM order_items WHERE order_id=%s", (rid,)).fetchall()
            why = approval_reasons(c, {**o, "total": o["total"]}, b.get("advance"), exclude_order=rid, items=items)
            if why:
                if o["status"] != "Approved":
                    raise HTTPException(400, "Advance cannot be reduced now (" + "; ".join(why) + "). Ask the approver.")
                c.execute("UPDATE orders SET status='Pending Approval', approval_reason=%s, approved_by=NULL, approved_at=NULL"
                          " WHERE id=%s", ("Advance reduced: " + "; ".join(why), rid))
    return row


@app.post("/api/orders/{rid}/status")
async def order_status(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales", "production", "dispatch")
    st = (await request.json()).get("status")
    # Dispatched is set only by creating delivery challans; Closed (payment received) only after dispatch
    allowed = {"In Production": ("Approved",), "Ready": ("Approved", "In Production"), "Closed": ("Dispatched",)}
    if st not in allowed:
        raise HTTPException(400, "This status is set automatically (approval / dispatch) - it cannot be changed by hand")
    cur = c.execute("SELECT status FROM orders WHERE id=%s", (rid,)).fetchone()
    if not cur:
        raise HTTPException(404, "Order not found")
    if cur["status"] not in allowed[st]:
        raise HTTPException(400, f"Order is {cur['status']} - cannot move to {st}")
    if st == "Closed":
        o = order(rid, u, c)
        if o.get("source") != "tally" and o["balance"] > Decimal("0.5"):
            raise HTTPException(400, f"Rs {o['balance']:,.2f} is still due - record the payment first")
    if st == "Ready":
        o = order(rid, u, c)
        if c.execute("SELECT 1 FROM job_cards WHERE order_id=%s AND status<>'Done'", (rid,)).fetchone():
            raise HTTPException(400, "Some job cards of this order are not Done yet")
    c.execute("UPDATE orders SET status=%s WHERE id=%s", (st, rid))
    return {"ok": True}


# ---------------------------------------------------------------- cutting program
@app.get("/api/cutting")
def cutting_board(status: str = "", u=Depends(user), c=Depends(db)):
    q = ("SELECT ct.*, o.so_no, cu.name customer, oi.description, oi.colour FROM cutting ct JOIN orders o ON o.id=ct.order_id "
         "JOIN customers cu ON cu.id=o.customer_id LEFT JOIN order_items oi ON oi.id=ct.order_item_id")
    args = ()
    if status:
        q += " WHERE ct.status=%s"
        args = (status,)
    return c.execute(q + " ORDER BY ct.plan_date, ct.id LIMIT 1000", args).fetchall()


@app.post("/api/orders/{rid}/cutting")
async def plan_cutting(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    """Create cutting lines. Body {lines:[{order_item_id,length_ft,pcs,coil_no,machine,plan_date}]} or {auto:true}."""
    need(u, "production")
    b = await request.json()
    o = c.execute("SELECT status FROM orders WHERE id=%s", (rid,)).fetchone()
    if not o or o["status"] in ("Pending Approval", "Rejected"):
        raise HTTPException(400, "Order must be approved before planning")
    with c.transaction():
        lines = b.get("lines") or []
        if b.get("auto"):
            lines = [{"order_item_id": r["id"], "length_ft": r["length_ft"], "pcs": r["pcs"]} for r in c.execute(
                "SELECT oi.* FROM order_items oi LEFT JOIN products p ON p.id=oi.product_id WHERE oi.order_id=%s "
                "AND coalesce(oi.length_ft,0)>0 AND NOT EXISTS (SELECT 1 FROM cutting ct WHERE ct.order_item_id=oi.id)",
                (rid,))]
        for l in lines:
            c.execute("INSERT INTO cutting(order_id,order_item_id,length_ft,pcs,coil_no,machine,plan_date) "
                      "VALUES(%s,%s,%s,%s,%s,%s,coalesce(%s,CURRENT_DATE))",
                      (rid, l.get("order_item_id"), D(l.get("length_ft")), D(l.get("pcs")), l.get("coil_no"),
                       l.get("machine"), l.get("plan_date") or None))
        if lines:
            c.execute("UPDATE orders SET status='In Production' WHERE id=%s AND status='Approved'", (rid,))
    return order(rid, u, c)


@app.put("/api/cutting/{cid}")
async def update_cutting(cid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "production")
    b = await request.json()
    if b.get("status") == "Done" and "done_pcs" not in b:
        b["done_pcs"] = c.execute("SELECT pcs FROM cutting WHERE id=%s", (cid,)).fetchone()["pcs"]
    row = upsert(c, "cutting", ["length_ft", "pcs", "coil_no", "machine", "plan_date", "status", "done_pcs", "remarks"], b, cid)
    c.execute("UPDATE cutting SET updated_at=now() WHERE id=%s", (cid,))
    pend = c.execute("SELECT count(*) n FROM cutting WHERE order_id=%s AND status<>'Done'", (row["order_id"],)).fetchone()["n"]
    if pend == 0:
        c.execute("UPDATE orders SET status='Ready' WHERE id=%s AND status='In Production'", (row["order_id"],))
    return row


@app.delete("/api/cutting/{cid}")
def delete_cutting(cid: int, u=Depends(user), c=Depends(db)):
    need(u, "production")
    c.execute("DELETE FROM cutting WHERE id=%s AND status='Planned'", (cid,))
    return {"ok": True}


# ---------------------------------------------------------------- dispatch
DISP_F = ["dc_date", "vehicle_no", "driver_name", "driver_mobile", "transporter", "invoice_no", "eway_bill_no",
          "status", "delivered_on", "pod_note", "remarks"]


@app.get("/api/dispatches")
def dispatches(status: str = "", u=Depends(user), c=Depends(db)):
    q = ("SELECT d.*, o.so_no, cu.name customer FROM dispatches d JOIN orders o ON o.id=d.order_id "
         "JOIN customers cu ON cu.id=o.customer_id")
    args = ()
    if status:
        q += " WHERE d.status=%s"
        args = (status,)
    return c.execute(q + " ORDER BY d.id DESC LIMIT 500", args).fetchall()


@app.get("/api/dispatches/{rid}")
def dispatch(rid: int, u=Depends(user), c=Depends(db)):
    d = c.execute("SELECT d.*, o.so_no, o.customer_po, o.site_address, cu.name customer, cu.gstin, cu.address, cu.city, "
                  "cu.mobile customer_mobile FROM dispatches d JOIN orders o ON o.id=d.order_id "
                  "JOIN customers cu ON cu.id=o.customer_id WHERE d.id=%s", (rid,)).fetchone()
    if not d:
        raise HTTPException(404, "Dispatch not found")
    d["items"] = c.execute("SELECT di.*, oi.description, oi.colour, oi.length_ft, oi.uom FROM dispatch_items di "
                           "JOIN order_items oi ON oi.id=di.order_item_id WHERE di.dispatch_id=%s ORDER BY oi.sort",
                           (rid,)).fetchall()
    return d


@app.post("/api/orders/{rid}/dispatch")
async def create_dispatch(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    """Body: header fields + items:[{order_item_id, pcs}] (pcs omitted = full balance)."""
    need(u, "dispatch")
    b = await request.json()
    with c.transaction():
        o = order(rid, u, c)
        if o["status"] in ("Pending Approval", "Rejected", "Closed"):
            raise HTTPException(400, f"Order is {o['status']} - cannot dispatch")
        if not (b.get("vehicle_no") or "").strip():
            raise HTTPException(400, "Vehicle number is required")
        want = {int(i["order_item_id"]): i for i in b.get("items") or []}
        lines = []
        for it in o["items"]:
            if want and it["id"] not in want:
                continue
            w = want.get(it["id"]) or {}
            if w.get("qty") not in (None, ""):
                qty = D(w["qty"])
            else:   # default: what is produced (or ordered, for trading items) and not yet sent
                qty = min(it["can_dispatch"], (D(it["produced_qty"]) if it["prod_item"] else D(it["qty"])) - D(it["dispatched_qty"]))
            if qty <= 0:
                continue
            if qty > it["can_dispatch"] + Decimal("0.0005"):
                why = "produced" if it["prod_item"] and D(it["produced_qty"]) * (1 + TOL) < D(it["qty"]) * (1 + TOL) else "ordered"
                raise HTTPException(400, f"{it['description']}: only {it['can_dispatch']:,.3f} {it['uom'] or ''} can go "
                                         f"({why} qty +{TOL * 100:.0f}% minus already dispatched)")
            pcs = D(w.get("pcs")) if w.get("pcs") not in (None, "") else (
                (D(it["pcs"]) * qty / D(it["qty"])).quantize(Decimal("1")) if D(it["qty"]) > 0 and D(it["pcs"]) > 0 else Decimal(0))
            lines.append((it["id"], pcs, qty.quantize(Decimal("0.001"))))
        if not lines:
            raise HTTPException(400, "Nothing ready to dispatch - production items need a Done job card first")
        b["dc_no"] = next_no(c, "DC")
        b["order_id"] = rid
        b["created_by"] = u["id"]
        d = upsert(c, "dispatches", DISP_F + ["dc_no", "order_id", "created_by"], b)
        for oid, pcs, qty in lines:
            c.execute("INSERT INTO dispatch_items(dispatch_id,order_item_id,pcs,qty) VALUES(%s,%s,%s,%s)", (d["id"], oid, pcs, qty))
        if all(i["fully_dispatched"] for i in order(rid, u, c)["items"]):
            c.execute("UPDATE orders SET status='Dispatched' WHERE id=%s", (rid,))
            close_if_paid(c, rid)
    return dispatch(d["id"], u, c)


@app.put("/api/dispatches/{rid}")
async def update_dispatch(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "dispatch")
    return upsert(c, "dispatches", DISP_F, await request.json(), rid)


# ---------------------------------------------------------------- dashboard
# ---------------------------------------------------------------- sales: leads & visits
LEAD_F = ["lead_date", "company", "contact_person", "designation", "mobile", "alt_mobile", "email", "gstin", "address",
          "area", "city", "district", "pincode", "customer_type", "source", "referred_by", "products", "requirement",
          "application", "approx_qty", "expected_value", "expected_close", "competitor", "priority", "status",
          "owner_id", "next_follow_up", "lost_reason", "remarks"]
VISIT_F = ["visit_date", "lead_id", "customer_id", "party_name", "visit_type", "purpose", "location", "latitude",
           "longitude", "person_met", "person_designation", "person_mobile", "discussion", "outcome", "order_potential",
           "next_action", "next_follow_up", "photo"]


@app.get("/api/leads")
def leads(status: str = "", mine: int = 0, u=Depends(user), c=Depends(db)):
    q = ("SELECT l.*, us.name owner, (SELECT count(*) FROM visits v WHERE v.lead_id=l.id) visits, "
         "(SELECT max(visit_date) FROM visits v WHERE v.lead_id=l.id) last_visit, e.enq_no "
         "FROM leads l LEFT JOIN users us ON us.id=l.owner_id LEFT JOIN enquiries e ON e.id=l.enquiry_id WHERE TRUE")
    args = []
    if status:
        q += " AND l.status=%s"
        args.append(status)
    if mine:
        q += " AND l.owner_id=%s"
        args.append(u["id"])
    return c.execute(q + " ORDER BY l.id DESC LIMIT 1000", args).fetchall()


@app.post("/api/leads")
@app.put("/api/leads/{rid}")
async def save_lead(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    if not rid and not (b.get("company") or "").strip():
        raise HTTPException(400, "Company / customer name is required")
    if not rid and not (b.get("mobile") or "").strip():
        raise HTTPException(400, "Mobile number is required")
    if not rid:
        b.update(lead_no=next_no(c, "LD"), created_by=u["id"])
        b.setdefault("owner_id", u["id"])
        return upsert(c, "leads", LEAD_F + ["lead_no", "created_by"], b)
    row = upsert(c, "leads", LEAD_F, b, rid)
    c.execute("UPDATE leads SET updated_at=now() WHERE id=%s", (rid,))
    return row


@app.post("/api/leads/{rid}/convert")
def convert_lead(rid: int, u=Depends(user), c=Depends(db)):
    """Lead -> customer (created if needed) + enquiry."""
    need(u, "sales")
    with c.transaction():
        l = c.execute("SELECT * FROM leads WHERE id=%s", (rid,)).fetchone()
        if not l:
            raise HTTPException(404, "Lead not found")
        if l["enquiry_id"]:
            raise HTTPException(400, "This lead is already converted")
        cid = l["customer_id"]
        if not cid:
            hit = c.execute("SELECT id FROM customers WHERE lower(name)=lower(%s) LIMIT 1", (l["company"],)).fetchone()
            cid = hit["id"] if hit else c.execute(
                "INSERT INTO customers(name,gstin,contact_person,mobile,email,address,city) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (l["company"], l["gstin"], l["contact_person"], l["mobile"], l["email"],
                 ", ".join(x for x in [l["address"], l["area"], l["district"], l["pincode"]] if x), l["city"])).fetchone()["id"]
        req = "; ".join(x for x in [l["products"] and "Products: " + l["products"], l["requirement"],
                                    l["approx_qty"] and "Qty: " + l["approx_qty"], l["application"] and "Use: " + l["application"]] if x)
        e = c.execute("INSERT INTO enquiries(enq_no,source,customer_id,contact_name,mobile,site_location,requirement,owner_id,"
                      "follow_up) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, enq_no",
                      (next_no(c, "ENQ"), l["source"], cid, l["contact_person"], l["mobile"],
                       l["area"] or l["city"], req or None, l["owner_id"] or u["id"], l["next_follow_up"])).fetchone()
        c.execute("UPDATE leads SET status='Converted', customer_id=%s, enquiry_id=%s, updated_at=now() WHERE id=%s",
                  (cid, e["id"], rid))
    return {"ok": True, "enq_no": e["enq_no"], "enquiry_id": e["id"], "customer_id": cid}


@app.delete("/api/leads/{rid}")
def delete_lead(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    l = c.execute("SELECT l.*, e.enq_no FROM leads l LEFT JOIN enquiries e ON e.id=l.enquiry_id WHERE l.id=%s", (rid,)).fetchone()
    if not l:
        raise HTTPException(404, "Lead not found")
    if "admin" not in u["role_set"] and u["id"] not in (l["created_by"], l["owner_id"]):
        raise HTTPException(403, "Only an admin or the lead's owner can delete it")
    if l["enquiry_id"]:
        raise HTTPException(400, f"This lead is already converted to enquiry {l['enq_no']} and cannot be deleted")
    with c.transaction():
        # keep the visit history: detach visits and keep the company name on them
        c.execute("UPDATE visits SET party_name=coalesce(party_name,%s), lead_id=NULL WHERE lead_id=%s", (l["company"], rid))
        c.execute("DELETE FROM leads WHERE id=%s", (rid,))
    return {"ok": True}


@app.get("/api/visits")
def visits(mine: int = 0, lead_id: int = 0, days: int = 0, u=Depends(user), c=Depends(db)):
    q = ("SELECT v.id, v.visit_no, v.visit_date, v.check_in, v.lead_id, v.customer_id, v.party_name, v.visit_type, v.purpose,"
         " v.location, v.latitude, v.longitude, v.person_met, v.person_designation, v.person_mobile, v.discussion, v.outcome,"
         " v.order_potential, v.next_action, v.next_follow_up, (v.photo IS NOT NULL) has_photo, v.user_id,"
         " us.name salesperson, coalesce(l.company, cu.name, v.party_name) party, l.lead_no "
         "FROM visits v LEFT JOIN users us ON us.id=v.user_id LEFT JOIN leads l ON l.id=v.lead_id "
         "LEFT JOIN customers cu ON cu.id=v.customer_id WHERE TRUE")
    args = []
    if mine:
        q += " AND v.user_id=%s"
        args.append(u["id"])
    if lead_id:
        q += " AND v.lead_id=%s"
        args.append(lead_id)
    if days:
        q += " AND v.visit_date >= CURRENT_DATE - (%s - 1)"
        args.append(days)
    return c.execute(q + " ORDER BY v.check_in DESC LIMIT 1000", args).fetchall()


@app.get("/api/visits/{rid}/photo")
def visit_photo(rid: int, u=Depends(user), c=Depends(db)):
    r = c.execute("SELECT photo FROM visits WHERE id=%s", (rid,)).fetchone()
    if not r or not r["photo"]:
        raise HTTPException(404, "No photo")
    return {"photo": r["photo"]}


@app.post("/api/visits")
async def save_visit(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    for k in ("lead_id", "customer_id"):
        b[k] = int(b[k]) if str(b.get(k) or "").isdigit() else None
    if not (b["lead_id"] or b["customer_id"] or (b.get("party_name") or "").strip()):
        raise HTTPException(400, "Choose a lead or customer, or type the party name")
    if not (b.get("discussion") or "").strip():
        raise HTTPException(400, "Enter what was discussed")
    if b.get("photo") and len(b["photo"]) > 700_000:
        raise HTTPException(400, "Photo is too large")
    with c.transaction():
        b.update(visit_no=next_no(c, "VS"), user_id=u["id"])
        row = upsert(c, "visits", VISIT_F + ["visit_no", "user_id"], b)
        if b["lead_id"]:
            st = {"Order confirmed": "Qualified", "Quote requested": "Qualified", "Not interested": "Lost"}.get(b.get("outcome"))
            c.execute("UPDATE leads SET next_follow_up=coalesce(%s, next_follow_up), updated_at=now(), "
                      "status=CASE WHEN status IN ('Converted','Lost') THEN status WHEN %s::text IS NOT NULL THEN %s "
                      "WHEN status='New' THEN 'Contacted' ELSE status END WHERE id=%s",
                      (b.get("next_follow_up") or None, st, st, b["lead_id"]))
    if b.get("latitude") and b.get("longitude"):
        t = active_trip(c, u["id"])
        if t:
            add_point(c, t["id"], b["latitude"], b["longitude"], b.get("accuracy"), "visit", row["id"],
                      (b.get("party_name") or "").strip() or None, force=True)
    row.pop("photo", None)
    return row


# ---------------------------------------------------------------- sales: travel / distance tracking
def km_between(a1, o1, a2, o2):
    a1, o1, a2, o2 = map(lambda x: math.radians(float(x)), (a1, o1, a2, o2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((o2 - o1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def active_trip(c, uid):
    return c.execute("SELECT * FROM trips WHERE user_id=%s AND status='Active' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()


def recalc_km(c, tid):
    pts = c.execute("SELECT lat,lng FROM trip_points WHERE trip_id=%s ORDER BY ts, id", (tid,)).fetchall()
    km = sum(km_between(p["lat"], p["lng"], q["lat"], q["lng"]) for p, q in zip(pts, pts[1:]))
    c.execute("UPDATE trips SET gps_km=%s WHERE id=%s", (round(km, 2), tid))
    return round(km, 2)


def add_point(c, tid, lat, lng, acc=None, kind="track", visit_id=None, label=None, force=False, ts=None, recalc=True):
    """Store a GPS point. Track pings are skipped when inaccurate (>150 m), too close to the previous point (<80 m),
    or an impossible jump (>150 km/h) so GPS noise doesn't inflate the distance. ts = device time (default now)."""
    lat, lng = float(lat), float(lng)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        raise HTTPException(400, "Bad GPS position")
    ts = ts or dt.datetime.now(dt.timezone.utc)
    if not force:
        if acc not in (None, "") and float(acc) > 150:
            return {"skipped": "low accuracy"}
        last = c.execute("SELECT lat,lng,ts FROM trip_points WHERE trip_id=%s AND ts<=%s ORDER BY ts DESC, id DESC LIMIT 1",
                         (tid, ts)).fetchone()
        if last:
            d = km_between(last["lat"], last["lng"], lat, lng)
            if d < 0.08:
                return {"skipped": "not moved"}
            hrs = max((ts - last["ts"]).total_seconds() / 3600, 1 / 3600)
            if d / hrs > 150:
                return {"skipped": "jump"}
    c.execute("INSERT INTO trip_points(trip_id,lat,lng,accuracy,kind,visit_id,label,ts) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
              (tid, lat, lng, acc if acc not in ("",) else None, kind, visit_id, label, ts))
    return {"ok": True, "km": recalc_km(c, tid) if recalc else None}


# ---- Google Roads API: snap GPS points onto roads and measure the real road distance (like Google Timeline)
GOOGLE_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()


def road_km_for(c, tid):
    """Returns road km along the snapped path, or None if no key / not enough points / Google error."""
    if not GOOGLE_KEY:
        return None
    pts = c.execute("SELECT lat,lng FROM trip_points WHERE trip_id=%s ORDER BY ts, id", (tid,)).fetchall()
    if len(pts) < 2:
        return 0.0
    total, prev = 0.0, None
    # snapToRoads takes up to 100 points per call; overlap chunks by one point so no segment is lost
    for i in range(0, len(pts) - 1, 99):
        chunk = pts[i:i + 100]
        path = "|".join(f"{float(p['lat']):.6f},{float(p['lng']):.6f}" for p in chunk)
        url = ("https://roads.googleapis.com/v1/snapToRoads?interpolate=true&key=" + urllib.parse.quote(GOOGLE_KEY)
               + "&path=" + urllib.parse.quote(path, safe=",|"))
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                j = json.loads(r.read() or b"{}")
        except Exception:
            return None
        snapped = [(sp["location"]["latitude"], sp["location"]["longitude"]) for sp in j.get("snappedPoints", [])]
        if not snapped:
            # fall back to straight line for this chunk
            snapped = [(float(p["lat"]), float(p["lng"])) for p in chunk]
        if prev:
            total += km_between(prev[0], prev[1], snapped[0][0], snapped[0][1])
        total += sum(km_between(a[0], a[1], b[0], b[1]) for a, b in zip(snapped, snapped[1:]))
        prev = snapped[-1]
    return round(total, 2)


def update_road_km(c, tid):
    km = road_km_for(c, tid)
    if km is not None:
        c.execute("UPDATE trips SET road_km=%s, road_km_at=now() WHERE id=%s", (km, tid))
    return km


def need_gps(b):
    if b.get("lat") in (None, "") or b.get("lng") in (None, ""):
        raise HTTPException(400, "GPS location is needed. Allow location access for this site and try again.")


@app.get("/api/trips/active")
def trip_active(u=Depends(user), c=Depends(db)):
    t = active_trip(c, u["id"])
    if t:
        t["points"] = c.execute("SELECT count(*) n FROM trip_points WHERE trip_id=%s", (t["id"],)).fetchone()["n"]
    return {"trip": t}


@app.post("/api/trips/start")
async def trip_start(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    b = await request.json()
    need_gps(b)
    if active_trip(c, u["id"]):
        raise HTTPException(400, "You already have a trip running. End it first.")
    with c.transaction():
        t = c.execute("INSERT INTO trips(trip_no,user_id,start_lat,start_lng,start_place,start_odo,vehicle) "
                      "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                      (next_no(c, "TR"), u["id"], b["lat"], b["lng"], b.get("place") or None,
                       b.get("odo") or None, b.get("vehicle") or None)).fetchone()
        add_point(c, t["id"], b["lat"], b["lng"], b.get("accuracy"), "start", label=b.get("place") or "Start", force=True)
    return trip_active(u, c)


@app.post("/api/trips/point")
async def trip_point(request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json()
    need_gps(b)
    t = active_trip(c, u["id"])
    if not t:
        return {"skipped": "no active trip"}
    return add_point(c, t["id"], b["lat"], b["lng"], b.get("accuracy"))


@app.post("/api/trips/end")
async def trip_end(request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json()
    t = active_trip(c, u["id"])
    if not t:
        raise HTTPException(400, "No trip is running")
    if b.get("odo") and t["start_odo"] and D(b["odo"]) < D(t["start_odo"]):
        raise HTTPException(400, "End odometer reading is less than the start reading")
    with c.transaction():
        if b.get("lat") not in (None, "") and b.get("lng") not in (None, ""):
            add_point(c, t["id"], b["lat"], b["lng"], b.get("accuracy"), "end", label=b.get("place") or "End", force=True)
        km = recalc_km(c, t["id"])
        rk = update_road_km(c, t["id"])
        c.execute("UPDATE trips SET status='Closed', ended_at=now(), end_lat=%s, end_lng=%s, end_place=%s, end_odo=%s, "
                  "remarks=%s WHERE id=%s", (b.get("lat") or None, b.get("lng") or None, b.get("place") or None,
                                            b.get("odo") or None, b.get("remarks") or None, t["id"]))
    return {"ok": True, "km": rk if rk is not None else km, "road": rk is not None, "trip_no": t["trip_no"]}


def parse_dev_ts(v):
    now = dt.datetime.now(dt.timezone.utc)
    if v in (None, ""):
        return now
    try:
        if str(v).replace(".", "", 1).isdigit():
            f = float(v)
            ts = dt.datetime.fromtimestamp(f / 1000 if f > 1e11 else f, dt.timezone.utc)
        else:
            ts = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return now
    # ignore clock nonsense (future or >2 days old)
    return now if ts > now + dt.timedelta(minutes=5) or ts < now - dt.timedelta(days=2) else ts




@app.api_route("/api/gps", methods=["GET", "POST"])
async def gps_ingest(request: Request, c=Depends(db)):
    """Background location from the Traccar Client phone app (OsmAnd protocol: query params, or JSON body).
    Device identifier = the user's tracking ID. A point with no running trip starts one automatically;
    a running trip from an earlier day is closed at its last point first."""
    ensure_schema(c)
    q = dict(request.query_params)
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            loc = body.get("location") or {}
            co = loc.get("coords") or {}
            q.setdefault("id", body.get("device_id") or body.get("id"))
            if co:
                q.setdefault("lat", co.get("latitude")); q.setdefault("lon", co.get("longitude"))
                q.setdefault("accuracy", co.get("accuracy")); q.setdefault("timestamp", loc.get("timestamp"))
            else:
                for k in ("lat", "lon", "accuracy", "timestamp"):
                    if body.get(k) is not None:
                        q.setdefault(k, body.get(k))
    dev = (q.get("id") or q.get("deviceid") or "").strip()
    lat, lon = q.get("lat"), q.get("lon") or q.get("lng")
    if not dev:
        raise HTTPException(400, "Missing device id")
    u = c.execute("SELECT id FROM users WHERE track_token=%s AND active", (dev,)).fetchone()
    if not u:
        raise HTTPException(404, "Unknown tracking ID")
    if lat in (None, "") or lon in (None, ""):
        return {"ok": True, "skipped": "no position"}
    ts = parse_dev_ts(q.get("timestamp"))
    with c.transaction():
        t = active_trip(c, u["id"])
        if t:
            last = c.execute("SELECT max(ts) m FROM trip_points WHERE trip_id=%s", (t["id"],)).fetchone()["m"] or t["started_at"]
            if last.astimezone(IST).date() < ts.astimezone(IST).date():
                lp = c.execute("SELECT lat,lng FROM trip_points WHERE trip_id=%s ORDER BY ts DESC, id DESC LIMIT 1", (t["id"],)).fetchone()
                recalc_km(c, t["id"])
                update_road_km(c, t["id"])
                c.execute("UPDATE trips SET status='Closed', ended_at=%s, end_lat=%s, end_lng=%s, end_place=coalesce(end_place,'Auto-closed') "
                          "WHERE id=%s", (last, lp and lp["lat"], lp and lp["lng"], t["id"]))
                t = None
        if not t:
            ended = c.execute("SELECT 1 FROM trips WHERE user_id=%s AND trip_date=%s AND status='Closed' "
                              "AND coalesce(end_place,'')<>'Auto-closed'", (u["id"], ts.astimezone(IST).date())).fetchone()
            if ended:
                return {"ok": True, "skipped": "trip already ended today - start a new trip in the app to track again"}
            t = c.execute("INSERT INTO trips(trip_no,user_id,trip_date,started_at,start_lat,start_lng,start_place,source) "
                          "VALUES(%s,%s,%s,%s,%s,%s,'Auto (tracking app)','tracker') RETURNING *",
                          (next_no(c, "TR"), u["id"], ts.astimezone(IST).date(), ts, lat, lon)).fetchone()
            add_point(c, t["id"], lat, lon, q.get("accuracy"), "start", label="Start", force=True, ts=ts)
            return {"ok": True, "trip": t["trip_no"], "started": True}
        if t["source"] != "tracker":
            c.execute("UPDATE trips SET source='app+tracker' WHERE id=%s AND source='app'", (t["id"],))
        return add_point(c, t["id"], lat, lon, q.get("accuracy"), ts=ts)


@app.post("/api/trips/{rid}/road-km")
def trip_road_km(rid: int, u=Depends(user), c=Depends(db)):
    if not GOOGLE_KEY:
        raise HTTPException(400, "GOOGLE_MAPS_API_KEY is not set in Vercel")
    t = c.execute("SELECT user_id FROM trips WHERE id=%s", (rid,)).fetchone()
    if not t:
        raise HTTPException(404, "Trip not found")
    if "admin" not in u["role_set"] and u["id"] != t["user_id"]:
        raise HTTPException(403, "Not allowed")
    km = update_road_km(c, rid)
    if km is None:
        raise HTTPException(502, "Google Roads API did not answer. Check that the Roads API is enabled for the key.")
    return {"ok": True, "road_km": km}


@app.get("/api/tracking-setup")
def tracking_setup(request: Request, user_id: int = 0, regen: int = 0, u=Depends(user), c=Depends(db)):
    uid = user_id or u["id"]
    if uid != u["id"]:
        need(u, "admin")
    row = c.execute("SELECT id,name,track_token FROM users WHERE id=%s", (uid,)).fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    tok = row["track_token"]
    if not tok or regen:
        tok = "crs-" + secrets.token_hex(6)
        c.execute("UPDATE users SET track_token=%s WHERE id=%s", (tok, uid))
    base = f"{request.headers.get('x-forwarded-proto', request.url.scheme)}://{request.headers.get('host', request.url.netloc)}"
    return {"name": row["name"], "device_id": tok, "server_url": base + "/api/gps", "road_km": bool(GOOGLE_KEY)}


TRIP_LIST = ("SELECT t.*, coalesce(t.road_km, t.gps_km) km, us.name salesperson, (SELECT count(*) FROM trip_points p WHERE p.trip_id=t.id AND p.kind='visit') visits, "
             "(SELECT count(*) FROM trip_points p WHERE p.trip_id=t.id) points, "
             "CASE WHEN t.end_odo IS NOT NULL AND t.start_odo IS NOT NULL THEN t.end_odo-t.start_odo END odo_km, "
             "round(extract(epoch FROM coalesce(t.ended_at,now())-t.started_at)/3600.0,2) hours "
             "FROM trips t LEFT JOIN users us ON us.id=t.user_id WHERE TRUE")


@app.get("/api/trips")
def trips(days: int = 30, mine: int = 0, user_id: int = 0, u=Depends(user), c=Depends(db)):
    q, args = TRIP_LIST, []
    if days:
        q += " AND t.trip_date >= CURRENT_DATE - (%s - 1)"
        args.append(days)
    if mine:
        q += " AND t.user_id=%s"
        args.append(u["id"])
    elif user_id:
        q += " AND t.user_id=%s"
        args.append(user_id)
    return c.execute(q + " ORDER BY t.started_at DESC LIMIT 1000", args).fetchall()


@app.get("/api/trips/{rid}")
def trip(rid: int, u=Depends(user), c=Depends(db)):
    t = c.execute(TRIP_LIST + " AND t.id=%s", (rid,)).fetchone()
    if not t:
        raise HTTPException(404, "Trip not found")
    t["points"] = c.execute("SELECT p.ts, p.lat, p.lng, p.accuracy, p.kind, p.label, p.visit_id, "
                            "coalesce(l.company, cu.name, v.party_name, p.label) party, v.visit_no, v.outcome "
                            "FROM trip_points p LEFT JOIN visits v ON v.id=p.visit_id LEFT JOIN leads l ON l.id=v.lead_id "
                            "LEFT JOIN customers cu ON cu.id=v.customer_id WHERE p.trip_id=%s ORDER BY p.ts, p.id", (rid,)).fetchall()
    return t


@app.delete("/api/visits/{rid}")
def delete_visit(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    v = c.execute("SELECT id, user_id FROM visits WHERE id=%s", (rid,)).fetchone()
    if not v:
        raise HTTPException(404, "Visit not found")
    if "admin" not in u["role_set"] and u["id"] != v["user_id"]:
        raise HTTPException(403, "Only an admin or the person who marked the visit can delete it")
    with c.transaction():
        trips = [r["trip_id"] for r in c.execute("SELECT DISTINCT trip_id FROM trip_points WHERE visit_id=%s", (rid,))]
        c.execute("DELETE FROM trip_points WHERE visit_id=%s", (rid,))
        c.execute("DELETE FROM visits WHERE id=%s", (rid,))
        for t in trips:
            recalc_km(c, t)
    return {"ok": True}


@app.get("/api/sales-dashboard")
def sales_dashboard(u=Depends(user), c=Depends(db)):
    one = lambda sql, *a: c.execute(sql, a).fetchone()["n"]
    open_st = "('New','Contacted','Visit Planned','Qualified')"
    return {
        "leads_month": one("SELECT count(*) n FROM leads WHERE date_trunc('month',lead_date)=date_trunc('month',CURRENT_DATE)"),
        "open_leads": one(f"SELECT count(*) n FROM leads WHERE status IN {open_st}"),
        "hot_leads": one(f"SELECT count(*) n FROM leads WHERE priority='Hot' AND status IN {open_st}"),
        "pipeline": one(f"SELECT coalesce(sum(expected_value),0) n FROM leads WHERE status IN {open_st}"),
        "followups_due": one(f"SELECT count(*) n FROM leads WHERE status IN {open_st} AND next_follow_up<=CURRENT_DATE"),
        "visits_today": one("SELECT count(*) n FROM visits WHERE visit_date=CURRENT_DATE"),
        "visits_month": one("SELECT count(*) n FROM visits WHERE date_trunc('month',visit_date)=date_trunc('month',CURRENT_DATE)"),
        "converted_month": one("SELECT count(*) n FROM leads WHERE status='Converted' AND date_trunc('month',updated_at)=date_trunc('month',now())"),
        "km_today": one("SELECT coalesce(sum(coalesce(road_km,gps_km)),0) n FROM trips WHERE trip_date=CURRENT_DATE"),
        "km_month": one("SELECT coalesce(sum(coalesce(road_km,gps_km)),0) n FROM trips WHERE date_trunc('month',trip_date)=date_trunc('month',CURRENT_DATE)"),
        "active_trips": one("SELECT count(*) n FROM trips WHERE status='Active'"),
        "trips_today": c.execute(TRIP_LIST + " AND t.trip_date=CURRENT_DATE ORDER BY t.started_at").fetchall(),
        "due": c.execute(f"SELECT l.id, l.lead_no, l.company, l.mobile, l.priority, l.status, l.next_follow_up, us.name owner "
                         f"FROM leads l LEFT JOIN users us ON us.id=l.owner_id WHERE l.status IN {open_st} "
                         f"AND l.next_follow_up<=CURRENT_DATE ORDER BY l.next_follow_up, l.id LIMIT 50").fetchall(),
        "by_person": c.execute(
            "SELECT us.name, (SELECT count(*) FROM leads l WHERE l.owner_id=us.id AND date_trunc('month',l.lead_date)=date_trunc('month',CURRENT_DATE)) leads,"
            " (SELECT count(*) FROM visits v WHERE v.user_id=us.id AND date_trunc('month',v.visit_date)=date_trunc('month',CURRENT_DATE)) visits,"
            " (SELECT count(*) FROM leads l WHERE l.owner_id=us.id AND l.status='Converted' AND date_trunc('month',l.updated_at)=date_trunc('month',now())) converted,"
            " (SELECT coalesce(sum(coalesce(t.road_km,t.gps_km)),0) FROM trips t WHERE t.user_id=us.id AND date_trunc('month',t.trip_date)=date_trunc('month',CURRENT_DATE)) km,"
            " (SELECT count(*) FROM trips t WHERE t.user_id=us.id AND date_trunc('month',t.trip_date)=date_trunc('month',CURRENT_DATE)) trips"
            " FROM users us WHERE us.active ORDER BY km DESC, visits DESC, leads DESC").fetchall(),
    }


@app.get("/api/dispatch-program")
def dispatch_program(u=Depends(user), c=Depends(db)):
    out = []
    for o in c.execute("SELECT o.id FROM orders o WHERE o.status IN ('Approved','In Production','Ready') ORDER BY o.so_date, o.id").fetchall():
        d = order(o["id"], u, c)
        prod = [i for i in d["items"] if i["prod_item"]]
        q = lambda xs, k: sum(D(i[k]) for i in xs)
        out.append({"id": d["id"], "so_no": d["so_no"], "so_date": d["so_date"], "customer": d["customer"], "status": d["status"],
                    "items": len(d["items"]), "prod_items": len(prod),
                    "produced_pct": float(min(q(prod, "produced_qty") / q(prod, "qty") * 100, 999)) if prod and q(prod, "qty") else 0,
                    "dispatched_pct": float(sum(min(D(i["dispatched_qty"]) / D(i["qty"]), 1) for i in d["items"] if D(i["qty"]) > 0)
                                            / max(len(d["items"]), 1) * 100),
                    "ready_items": sum(1 for i in d["items"] if D(i["can_dispatch"]) > 0 and not i["fully_dispatched"]
                                       and (not i["prod_item"] or D(i["produced_qty"]) > D(i["dispatched_qty"]))),
                    "flags": [f for i in d["items"] for f in i["flags"]]})
    return out


@app.get("/api/followups")
def followups(days: int = 7, u=Depends(user), c=Depends(db)):
    mine = "" if u["role_set"] & {"admin", "approver"} else " AND (x.owner_id=%(me)s OR x.owner_id IS NULL)"
    a = {"d": days, "me": u["id"]}
    rows = c.execute("SELECT 'Lead' kind, x.id, x.lead_no no, x.company, x.contact_person contact, x.mobile, x.next_follow_up due,"
                     " x.remarks action, us.name owner, x.status FROM leads x LEFT JOIN users us ON us.id=x.owner_id"
                     " WHERE x.next_follow_up IS NOT NULL AND x.next_follow_up <= CURRENT_DATE + %(d)s"
                     " AND x.status NOT IN ('Converted','Lost')" + mine, a).fetchall()
    rows += c.execute("SELECT 'Enquiry' kind, x.id, x.enq_no no, cu.name company, cu.contact_person contact, cu.mobile, x.follow_up due,"
                      " x.requirement action, us.name owner, x.status FROM enquiries x JOIN customers cu ON cu.id=x.customer_id"
                      " LEFT JOIN users us ON us.id=x.owner_id WHERE x.follow_up IS NOT NULL AND x.follow_up <= CURRENT_DATE + %(d)s"
                      " AND x.status NOT IN ('Won','Lost')" + mine, a).fetchall()
    return sorted(rows, key=lambda r: str(r["due"]))


@app.get("/api/dashboard")
def dashboard(u=Depends(user), c=Depends(db)):
    one = lambda sql: c.execute(sql).fetchone()["n"]
    return {
        "open_enquiries": one("SELECT count(*) n FROM enquiries WHERE status IN ('Open','Quoted')"),
        "followups_due": one("SELECT count(*) n FROM enquiries WHERE status IN ('Open','Quoted') AND follow_up<=CURRENT_DATE"),
        "quotes_open": one("SELECT count(*) n FROM quotes WHERE status IN ('Draft','Sent')"),
        "quotes_value": one("SELECT coalesce(sum(total),0) n FROM quotes WHERE status IN ('Draft','Sent')"),
        "pending_approval": one("SELECT count(*) n FROM orders WHERE status='Pending Approval'"),
        "in_production": one("SELECT count(*) n FROM orders WHERE status IN ('Approved','In Production')"),
        "ready": one("SELECT count(*) n FROM orders WHERE status='Ready'"),
        "month_orders": one("SELECT coalesce(sum(total),0) n FROM orders WHERE status<>'Rejected' "
                            "AND date_trunc('month',so_date)=date_trunc('month',CURRENT_DATE)"),
        "month_dispatches": one("SELECT count(*) n FROM dispatches WHERE date_trunc('month',dc_date)=date_trunc('month',CURRENT_DATE)"),
        "cutting_pending": one("SELECT count(*) n FROM cutting WHERE status<>'Done'"),
    }


# ---------------------------------------------------------------- print views
E = lambda v: html.escape("" if v is None else str(v))


def money(v):
    v = D(v)
    s = f"{v:.2f}"
    whole, frac = s.split(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts) + "," + tail
    return ("-" if neg else "") + whole + "." + frac


def num(v):
    v = D(v)
    return f"{v.normalize():f}" if v == v.to_integral() else f"{v:.3f}".rstrip("0").rstrip(".")


PRINT_CSS = """<style>
*{box-sizing:border-box}body{font-family:Arial,Helvetica,sans-serif;color:#1d1d1f;margin:0;font-size:12px}
.page{max-width:820px;margin:20px auto;padding:28px;background:#fff}
.hd{display:flex;justify-content:space-between;align-items:center;border-bottom:3px solid #4C6F87;padding-bottom:12px}
.hd img{height:54px}.hd .co{text-align:right;font-size:11px;line-height:1.5;color:#444}
h1{font-size:18px;color:#15181B;margin:16px 0 4px;letter-spacing:.5px}
.meta{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:12px 0}.box{border:1px solid #d5dae3;padding:10px;border-radius:4px}
.box b{color:#4C6F87}table{width:100%;border-collapse:collapse;margin-top:8px}
th{background:#4C6F87;color:#fff;padding:7px;font-size:11px;text-align:left}td{border-bottom:1px solid #e3e6ec;padding:6px 7px}
.r{text-align:right}.tot td{border:none;padding:4px 7px}.tot .g td{font-weight:bold;font-size:14px;color:#4C6F87;border-top:2px solid #4C6F87}
.terms{white-space:pre-line;font-size:11px;color:#444;margin-top:16px}.sig{display:flex;justify-content:space-between;margin-top:50px}
.bar{height:4px;background:#A5A7A9;margin-top:24px}
@media print{.noprint{display:none}.page{margin:0;padding:10px}}
.noprint{text-align:center;margin:14px}.noprint button{background:#4C6F87;color:#fff;border:0;padding:9px 22px;border-radius:4px;cursor:pointer}
</style>"""


def print_header(s, title):
    return (f"<div class='hd'><img src='/logo.png' alt='Crayon'><div class='co'><b>{E(s.get('company_name'))}</b><br>"
            f"{E(s.get('company_address'))}<br>{E(s.get('company_phone'))} &middot; {E(s.get('company_email'))}"
            f"{'<br>GSTIN: ' + E(s.get('company_gstin')) if s.get('company_gstin') else ''}</div></div><h1>{title}</h1>")


@app.get("/print/quote/{rid}", response_class=HTMLResponse)
def print_quote(rid: int, u=Depends(user), c=Depends(db)):
    q = quote(rid, u, c)
    cu = c.execute("SELECT * FROM customers WHERE id=%s", (q["customer_id"],)).fetchone()
    s = settings(c)
    rows = "".join(
        f"<tr><td>{i + 1}</td><td>{E(it['description'])}{' - ' + E(it['colour']) if it['colour'] else ''}</td>"
        f"<td class='r'>{num(it['length_ft']) if D(it['length_ft']) else ''}</td><td class='r'>{num(it['pcs'])}</td>"
        f"<td class='r'>{num(it['qty'])} {E(it['uom'])}</td><td class='r'>{money(it['rate'])}</td>"
        f"<td class='r'>{num(it['gst_pct'])}%</td><td class='r'>{money(it['amount'])}</td></tr>"
        for i, it in enumerate(q["items"]))
    no = q["quote_no"] + (f" R{q['rev']}" if q["rev"] else "")
    disc = f"<tr><td class='r'>Discount ({num(q['discount_pct'])}%)</td><td class='r'>- {money(q['discount_amt'])}</td></tr>" if D(q["discount_amt"]) else ""
    frt = f"<tr><td class='r'>Freight</td><td class='r'>{money(q['freight'])}</td></tr>" if D(q["freight"]) else ""
    body = f"""<!doctype html><html><head><meta charset='utf-8'><title>{E(no)}</title>{PRINT_CSS}</head><body>
<div class='noprint'><button onclick='print()'>Print / Save as PDF</button></div><div class='page'>{print_header(s, 'QUOTATION')}
<div class='meta'><div class='box'><b>To</b><br>{E(cu['name'])}<br>{E(cu['address'])}<br>{E(cu['city'])}
{('<br>GSTIN: ' + E(cu['gstin'])) if cu['gstin'] else ''}{('<br>Ph: ' + E(cu['mobile'])) if cu['mobile'] else ''}</div>
<div class='box'><b>Quote No:</b> {E(no)}<br><b>Date:</b> {E(q['quote_date'])}<br><b>Valid till:</b> {E(q['valid_till'])}</div></div>
<table><tr><th>#</th><th>Description</th><th class='r'>Length (ft)</th><th class='r'>Pcs</th><th class='r'>Qty</th>
<th class='r'>Rate</th><th class='r'>GST</th><th class='r'>Amount</th></tr>{rows}</table>
<table class='tot' style='width:46%;margin-left:54%'><tr><td class='r'>Sub total</td><td class='r'>{money(q['subtotal'])}</td></tr>
{disc}<tr><td class='r'>GST</td><td class='r'>{money(q['gst_amt'])}</td></tr>{frt}
<tr class='g'><td class='r'>Total (Rs)</td><td class='r'>{money(q['total'])}</td></tr></table>
{('<p><b>Notes:</b> ' + E(q['notes']) + '</p>') if q['notes'] else ''}
<div class='terms'><b>Terms &amp; Conditions</b><br>{E(q['terms'])}</div>
<div class='sig'><div></div><div>For {E(s.get('company_name'))}<br><br><br>Authorised Signatory</div></div><div class='bar'></div></div></body></html>"""
    return body


@app.get("/print/dc/{rid}", response_class=HTMLResponse)
def print_dc(rid: int, u=Depends(user), c=Depends(db)):
    d = dispatch(rid, u, c)
    s = settings(c)
    rows = "".join(
        f"<tr><td>{i + 1}</td><td>{E(it['description'])}{' - ' + E(it['colour']) if it['colour'] else ''}</td>"
        f"<td class='r'>{num(it['length_ft']) if D(it['length_ft']) else ''}</td><td class='r'>{num(it['pcs'])}</td>"
        f"<td class='r'>{num(it['qty'])} {E(it['uom'])}</td></tr>" for i, it in enumerate(d["items"]))
    cl = order_coils(d["order_id"], u, c)
    tcs = ("<p style='margin-top:12px;font-size:11px'><b>Material / Test certificates:</b> " + "; ".join(
        f"Coil {E(k['coil_no'])}" + (f" (TC {E(k['tc_no'])})" if k['tc_no'] else "") for k in cl) + "</p>") if cl else ""
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{E(d['dc_no'])}</title>{PRINT_CSS}</head><body>
<div class='noprint'><button onclick='print()'>Print / Save as PDF</button></div><div class='page'>{print_header(s, 'DELIVERY CHALLAN')}
<div class='meta'><div class='box'><b>Consignee</b><br>{E(d['customer'])}<br>{E(d['site_address'] or d['address'])}<br>{E(d['city'])}
{('<br>GSTIN: ' + E(d['gstin'])) if d['gstin'] else ''}</div>
<div class='box'><b>DC No:</b> {E(d['dc_no'])}<br><b>Date:</b> {E(d['dc_date'])}<br><b>SO No:</b> {E(d['so_no'])}
{('<br><b>Customer PO:</b> ' + E(d['customer_po'])) if d['customer_po'] else ''}<br><b>Vehicle:</b> {E(d['vehicle_no'])}
{('<br><b>Driver:</b> ' + E(d['driver_name']) + ' ' + E(d['driver_mobile'])) if d['driver_name'] else ''}
{('<br><b>Invoice:</b> ' + E(d['invoice_no'])) if d['invoice_no'] else ''}{('<br><b>E-way bill:</b> ' + E(d['eway_bill_no'])) if d['eway_bill_no'] else ''}</div></div>
<table><tr><th>#</th><th>Description</th><th class='r'>Length (ft)</th><th class='r'>Pcs</th><th class='r'>Qty</th></tr>{rows}</table>
{tcs}
<div class='sig'><div>Received in good condition<br><br><br>Customer signature</div><div>For {E(s.get('company_name'))}<br><br><br>Authorised Signatory</div></div>
<div class='bar'></div></div></body></html>"""


# ================================================================ PURCHASE (JSW tracker)
def fy_of(d):
    return f"FY{(d.year if d.month > 3 else d.year - 1) % 100:02d}-{(d.year + 1 if d.month > 3 else d.year) % 100:02d}"


def fy_range(fy):
    m = re.match(r"FY(\d{2})-(\d{2})", fy or "")
    if not m:
        return None, None
    y = 2000 + int(m[1])
    return dt.date(y, 4, 1), dt.date(y + 1, 4, 1)


@app.get("/api/purchase/summary")
def purchase_summary(fy: str = "", u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts", "production")
    fy = fy or fy_of(today_ist())
    d1, d2 = fy_range(fy)
    months = c.execute(
        "SELECT to_char(invoice_date,'YYYY-MM') m, sum(qty_mt) mt, sum(qty_mt*price_pmt) val, count(*) coils, count(DISTINCT invoice_no) inv,"
        " sum(qty_mt) FILTER (WHERE category LIKE 'Colour%%') colour_mt, sum(qty_mt) FILTER (WHERE category='Colour - ECP') ecp_mt,"
        " sum(qty_mt) FILTER (WHERE category='GL (bare)') gl_mt, sum(qty_mt) FILTER (WHERE category='BPSL / Radiance') bpsl_mt"
        " FROM jsw_purchases WHERE invoice_date>=%s AND invoice_date<%s GROUP BY 1 ORDER BY 1", (d1, d2)).fetchall()
    pvs = {r["month"]: r for r in c.execute("SELECT * FROM jsw_pvs WHERE month>=%s AND month<%s",
                                            (d1.strftime("%Y-%m"), d2.strftime("%Y-%m"))).fetchall()}
    for m in months:
        m["sheet"] = pvs.get(m["m"])
    for k in pvs:
        if k not in {m["m"] for m in months}:
            months.append({"m": k, "mt": 0, "sheet": pvs[k]})
    months.sort(key=lambda r: r["m"])
    cn = c.execute("SELECT coalesce(sum(coalesce(expected,0)),0) expected, coalesce(sum(coalesce(received,0)),0) received,"
                   " coalesce(sum(CASE WHEN coalesce(received,0)=0 THEN expected ELSE 0 END),0) pending,"
                   " count(*) FILTER (WHERE coalesce(received,0)=0 AND coalesce(expected,0)>0) pending_n FROM jsw_credit_notes WHERE fy=%s",
                   (fy,)).fetchone()
    fys = [r["fy"] for r in c.execute("SELECT DISTINCT fy FROM (SELECT fy FROM jsw_credit_notes UNION SELECT 'FY'||"
                                      "to_char(invoice_date - interval '3 months','YY')||'-'||to_char(invoice_date + interval '9 months','YY')"
                                      " FROM jsw_purchases) x WHERE fy IS NOT NULL ORDER BY 1 DESC")]
    top = c.execute("SELECT coalesce(colour,'-') k, sum(qty_mt) v FROM jsw_purchases WHERE invoice_date>=%s AND invoice_date<%s"
                    " GROUP BY 1 ORDER BY 2 DESC LIMIT 10", (d1, d2)).fetchall()
    plants = c.execute("SELECT coalesce(plant,'-') k, sum(qty_mt) v FROM jsw_purchases WHERE invoice_date>=%s AND invoice_date<%s"
                       " GROUP BY 1 ORDER BY 2 DESC", (d1, d2)).fetchall()
    return {"fy": fy, "fys": fys, "months": months, "cn": cn, "colours": top, "plants": plants,
            "total_mt": sum(D(m.get("mt")) for m in months), "total_val": sum(D(m.get("val")) for m in months)}


PUR_F = ["plant", "product", "coil_no", "invoice_no", "invoice_date", "category", "qty_mt", "price_pmt", "coating", "thickness",
         "length_m", "colour", "hsn", "transporter", "vehicle_no", "remarks"]


@app.get("/api/purchase/coils")
def purchase_coils(fy: str = "", month: str = "", q: str = "", category: str = "", u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts", "production")
    sql, a = "SELECT * FROM jsw_purchases WHERE TRUE", []
    if month:
        sql += " AND to_char(invoice_date,'YYYY-MM')=%s"; a.append(month)
    elif fy:
        d1, d2 = fy_range(fy)
        sql += " AND invoice_date>=%s AND invoice_date<%s"; a += [d1, d2]
    if category:
        sql += " AND category=%s"; a.append(category)
    if q:
        sql += " AND (coil_no ILIKE %s OR invoice_no ILIKE %s OR colour ILIKE %s OR plant ILIKE %s OR vehicle_no ILIKE %s)"; a += [f"%{q}%"] * 5
    rows = c.execute(sql + " ORDER BY invoice_date DESC, invoice_no, coil_no LIMIT 2000", a).fetchall()
    return {"rows": rows, "mt": sum(D(r["qty_mt"]) for r in rows), "value": sum(D(r["qty_mt"]) * D(r["price_pmt"]) for r in rows)}


@app.post("/api/purchase/coils")
@app.put("/api/purchase/coils/{rid}")
async def purchase_coil_save(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts")
    b = await request.json()
    if not (b.get("coil_no") or "").strip() or not b.get("invoice_date"):
        raise HTTPException(400, "Coil number and invoice date are required")
    b["coil_no"] = b["coil_no"].strip().upper()
    if c.execute("SELECT 1 FROM jsw_purchases WHERE coil_no=%s AND id<>%s", (b["coil_no"], rid or 0)).fetchone():
        raise HTTPException(400, f"Coil {b['coil_no']} is already in the purchase register")
    if rid:
        return upsert(c, "jsw_purchases", PUR_F, b, rid)
    b.update(source="app", created_by=u["id"])
    return upsert(c, "jsw_purchases", PUR_F + ["source", "created_by"], b)


@app.delete("/api/purchase/coils/{rid}")
def purchase_coil_del(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    c.execute("DELETE FROM jsw_purchases WHERE id=%s", (rid,))
    return {"ok": True}


@app.post("/api/purchase/despatch-upload")
async def purchase_despatch_upload(request: Request, u=Depends(user), c=Depends(db)):
    """JSW despatch advice Excel (the 'Despatch.XLSX' download): one row per coil."""
    need(u, "purchase", "accounts")
    data = await request.body()
    try:
        import openpyxl, io
        ws = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True).active
        rows = list(ws.iter_rows(values_only=True))
    except Exception:
        raise HTTPException(400, "Could not open this Excel file")
    hdr = [str(h or "").strip().lower() for h in rows[0]]
    def col(*names):
        for n in names:
            for i, h in enumerate(hdr):
                if h == n.lower():
                    return i
        for n in names:
            for i, h in enumerate(hdr):
                if n.lower() in h:
                    return i
        return None
    ix = {k: col(*v) for k, v in {
        "coil": ("Batch", "Coil No", "Coil Number"), "wt": ("Billed qty", "Net Weight", "Quantity", "Billed Quantity"), "rate": ("Rate", "Price"), "net": ("Net value",),
        "inv": ("Billing Document", "Invoice No", "Reference"), "date": ("Billing Date", "Invoice Date"), "plant": ("Name 1", "Plant Name", "Plant"),
        "desc": ("Material Description", "Description"), "colour": ("Colour", "Color"), "veh": ("Truck No", "Vehicle")}.items()}
    if ix["coil"] is None or ix["wt"] is None:
        raise HTTPException(400, "This file has no coil / batch and weight columns - is it the JSW despatch Excel?")
    added, skipped = 0, 0
    with c.transaction():
        for r in rows[1:]:
            coil = str(r[ix["coil"]] or "").strip().upper()
            if not coil:
                continue
            wt = D(r[ix["wt"]])
            wt = wt / 1000 if wt > 100 else wt
            dtv = r[ix["date"]] if ix["date"] is not None else None
            dtv = dtv.date() if isinstance(dtv, dt.datetime) else dtv
            desc = str(r[ix["desc"]] or "") if ix["desc"] is not None else ""
            th = re.search(r"(\d\.\d+)\s*(?:MM)?", desc) or next((re.match(r"\s*(\d\.\d+)\s*mm\s*$", str(v)) for v in r
                                                                   if re.match(r"\s*\d\.\d+\s*mm\s*$", str(v or ""))), None)
            rate = D(r[ix["rate"]]) if ix["rate"] is not None else Decimal(0)
            su = col("Sales Unit")
            if not rate and su is not None and su + 1 < len(r) and isinstance(r[su + 1], (int, float)):
                rate = D(r[su + 1])   # JSW basic rate per MT sits in the unnamed column after "Sales Unit"
            if not rate and ix["net"] is not None and wt > 0:
                rate = (D(r[ix["net"]]) / wt).quantize(Decimal("1"))
            res = c.execute("INSERT INTO jsw_purchases(plant,product,coil_no,invoice_no,invoice_date,category,qty_mt,price_pmt,thickness,colour,"
                            "vehicle_no,source,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'upload',%s) ON CONFLICT(coil_no) DO NOTHING",
                            (r[ix["plant"]] if ix["plant"] is not None else None, desc[:120] or None, coil,
                             (str(r[ix["inv"]] or "").strip() or None) if ix["inv"] is not None else None, dtv or today_ist(),
                             "GL (bare)" if re.search(r"\bGL\b|BARE|SILVERON", desc, re.I) and not re.search(r"PRE.?PAINT|PPGL", desc, re.I)
                             else "Colour - Regular", wt, rate or None,
                             th and D(th[1]), str(r[ix["colour"]] or "").strip() or None if ix["colour"] is not None else None,
                             str(r[ix["veh"]] or "").strip() or None if ix["veh"] is not None else None, u["id"]))
            added += res.rowcount
            skipped += 1 - res.rowcount
    return {"added": added, "skipped": skipped}


CN_F = ["fy", "scheme", "category", "qty_mt", "rate_pmt", "rate_note", "expected", "received", "received_on", "cn_refs", "remarks"]


@app.get("/api/purchase/credit-notes")
def credit_notes(fy: str = "", u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts")
    rows = c.execute("SELECT * FROM jsw_credit_notes WHERE (%s='' OR fy=%s) ORDER BY fy, id", (fy, fy)).fetchall()
    for r in rows:
        e, g = D(r["expected"]), D(r["received"])
        r["status"] = ("Pending" if g == 0 and e > 0 else "Short received" if e > 0 and g < e * Decimal("0.98")
                       else "Received" if g > 0 else "-")
        r["short_by"] = max(e - g, Decimal(0)) if g > 0 else None
    return rows


@app.post("/api/purchase/credit-notes")
@app.put("/api/purchase/credit-notes/{rid}")
async def credit_note_save(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts")
    b = await request.json()
    if not (b.get("scheme") or "").strip():
        raise HTTPException(400, "Scheme / period is required")
    if not b.get("expected") and b.get("qty_mt") and b.get("rate_pmt"):
        b["expected"] = (D(b["qty_mt"]) * D(b["rate_pmt"])).quantize(Decimal("0.01"))
    b["fy"] = b.get("fy") or fy_of(today_ist())
    if rid:
        return upsert(c, "jsw_credit_notes", CN_F, b, rid)
    b["created_by"] = u["id"]
    return upsert(c, "jsw_credit_notes", CN_F + ["created_by"], b)


@app.delete("/api/purchase/credit-notes/{rid}")
def credit_note_del(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    c.execute("DELETE FROM jsw_credit_notes WHERE id=%s", (rid,))
    return {"ok": True}


@app.get("/api/purchase/prices")
def jsw_prices(u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts", "sales")
    return c.execute("SELECT * FROM jsw_prices ORDER BY id").fetchall()


@app.post("/api/purchase/prices")
async def jsw_price_add(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts")
    b = await request.json()
    if not (b.get("title") or "").strip() or not b.get("landed"):
        raise HTTPException(400, "Price list name and landed price are required")
    return upsert(c, "jsw_prices", ["title", "thickness", "width", "gsm", "landed", "mop", "gst", "delivered"], b)


@app.delete("/api/purchase/prices/{rid}")
def jsw_price_del(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts")
    c.execute("DELETE FROM jsw_prices WHERE id=%s", (rid,))
    return {"ok": True}


JW_F = ["received_on", "dc_ref", "party", "vehicle_no", "description", "colour", "batch_no", "qty_mt", "meters", "despatch_date",
        "despatch_ref", "crs_invoice", "remarks"]


@app.get("/api/purchase/jobwork")
def jobwork(u=Depends(user), c=Depends(db)):
    need(u, "purchase", "accounts", "production")
    return c.execute("SELECT * FROM jobwork_coils ORDER BY received_on DESC NULLS LAST, id").fetchall()


@app.post("/api/purchase/jobwork")
@app.put("/api/purchase/jobwork/{rid}")
async def jobwork_save(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "production", "accounts")
    b = await request.json()
    if not (b.get("party") or "").strip():
        raise HTTPException(400, "Party (received from) is required")
    return upsert(c, "jobwork_coils", JW_F, b, rid)


@app.delete("/api/purchase/jobwork/{rid}")
def jobwork_del(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    c.execute("DELETE FROM jobwork_coils WHERE id=%s", (rid,))
    return {"ok": True}


# ================================================================ REQUESTS: gate pass / outpass + expense claims
def approver_for(c, u):
    """Reporting manager, else the fallback approver from Settings, else the first admin."""
    me = c.execute("SELECT manager_id FROM users WHERE id=%s", (u["id"],)).fetchone()
    for uid in ((me or {}).get("manager_id"), settings(c).get("requests_fallback_approver")):
        if str(uid or "").isdigit() and int(uid) != u["id"]:
            r = c.execute("SELECT id,name,mobile FROM users WHERE id=%s AND active", (int(uid),)).fetchone()
            if r:
                return r
    return c.execute("SELECT id,name,mobile FROM users WHERE active AND roles LIKE '%%admin%%' AND id<>%s ORDER BY id LIMIT 1",
                     (u["id"],)).fetchone() or c.execute("SELECT id,name,mobile FROM users WHERE id=%s", (u["id"],)).fetchone()


def can_act(u, row):
    return row["approver_id"] == u["id"] or "admin" in u["role_set"]


@app.get("/api/requests/meta")
def requests_meta(u=Depends(user), c=Depends(db)):
    s = settings(c)
    ap = approver_for(c, u)
    pend = c.execute("SELECT (SELECT count(*) FROM gatepasses WHERE status='Pending' AND approver_id=%(u)s) gp,"
                     " (SELECT count(*) FROM expense_claims WHERE status='Pending' AND approver_id=%(u)s) cl", {"u": u["id"]}).fetchone()
    return {"approver": ap and ap["name"], "rate_bike": s["rate_bike"], "rate_car": s["rate_car"], "food_limit_day": s["food_limit_day"],
            "accom_limit_day": s["accom_limit_day"], "max_hours": s["gatepass_max_hours"], "pending": pend}


GP_Q = ("SELECT g.*, r.name requester, r.department, r.mobile requester_mobile, a.name approver, x.name actioned_by_name"
        " FROM gatepasses g LEFT JOIN users r ON r.id=g.requester_id LEFT JOIN users a ON a.id=g.approver_id"
        " LEFT JOIN users x ON x.id=g.actioned_by")


def _hm(s):
    m = re.match(r"\s*(\d{1,2}):(\d{2})", s or "")
    return int(m[1]) * 60 + int(m[2]) if m else None


@app.post("/api/gatepass")
async def gatepass_new(request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json()
    typ = b.get("type")
    if typ not in ("gatepass", "outpass", "late_arrival"):
        raise HTTPException(400, "Choose Gate pass, Outpass or Late arrival")
    if not (b.get("purpose") or "").strip():
        raise HTTPException(400, "Purpose is required")
    if not b.get("out_time"):
        raise HTTPException(400, "In-time is required" if typ == "late_arrival" else "Out-time is required")
    day = b.get("req_date") or today_ist().isoformat()
    now = dt.datetime.now(IST)
    t_out = _hm(b["out_time"])
    if day == now.date().isoformat() and t_out is not None:
        mins = now.hour * 60 + now.minute
        if typ == "late_arrival" and t_out > mins + 2:
            raise HTTPException(400, "In-time cannot be in the future - enter the time you actually arrived")
        if typ != "late_arrival" and t_out < mins - 2:
            raise HTTPException(400, "Out-time cannot be in the past - choose the current time or later")
    if typ == "gatepass":
        t_in = _hm(b.get("in_time"))
        if t_in is None:
            raise HTTPException(400, "Expected return time is required for a gate pass")
        if t_in <= t_out:
            raise HTTPException(400, "Return time must be later than the out-time (check AM / PM)")
        mx = int(settings(c).get("gatepass_max_hours") or 4)
        if t_in - t_out > mx * 60:
            raise HTTPException(400, f"A gate pass can be for at most {mx} hours - use an Outpass for longer")
    ap = approver_for(c, u)
    tok = secrets.token_urlsafe(18)
    with c.transaction():
        row = c.execute("INSERT INTO gatepasses(ref_no,type,on_duty,req_date,requester_id,purpose,out_time,in_time,approver_id,action_token)"
                        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, ref_no",
                        (next_no(c, "GP"), typ, bool(b.get("on_duty")), day, u["id"], b["purpose"].strip(), b["out_time"],
                         b.get("in_time") if typ == "gatepass" else None, ap["id"], tok)).fetchone()
    label = {"gatepass": "Gate pass", "outpass": "Outpass", "late_arrival": "Late arrival"}[typ]
    wa_template(ap["mobile"], settings(c).get("wa_tpl_gatepass_request"),
                {"name": ap["name"], "ref": row["ref_no"], "requester": u["name"], "type": label, "purpose": b["purpose"].strip(),
                 "date": day, "time": b["out_time"] + (" - " + b["in_time"] if b.get("in_time") else ""), "token": tok})
    return {**row, "approver": ap["name"]}


@app.get("/api/gatepass")
def gatepass_list(scope: str = "mine", u=Depends(user), c=Depends(db)):
    if scope == "approvals":
        return c.execute(GP_Q + " WHERE g.approver_id=%s ORDER BY (g.status='Pending') DESC, g.id DESC LIMIT 300", (u["id"],)).fetchall()
    if scope in ("all", "out"):
        need(u, "admin", "approver", "accounts")
        if scope == "out":
            return c.execute(GP_Q + " WHERE g.status='Approved' AND g.type='gatepass' AND g.returned_at IS NULL AND g.req_date=CURRENT_DATE"
                             " ORDER BY g.out_time").fetchall()
        return c.execute(GP_Q + " ORDER BY g.id DESC LIMIT 500").fetchall()
    return c.execute(GP_Q + " WHERE g.requester_id=%s ORDER BY g.id DESC LIMIT 200", (u["id"],)).fetchall()


def gatepass_act(c, gid, actor, decision, reason=None):
    g = c.execute(GP_Q + " WHERE g.id=%s", (gid,)).fetchone()
    if not g:
        raise HTTPException(404, "Not found")
    if g["status"] != "Pending":
        raise HTTPException(400, f"Already {g['status'].lower()}")
    if decision == "reject" and not (reason or "").strip():
        raise HTTPException(400, "Give a reason for rejecting")
    st = "Approved" if decision == "approve" else "Rejected"
    c.execute("UPDATE gatepasses SET status=%s, actioned_by=%s, actioned_at=now(), reject_reason=%s, action_token=NULL WHERE id=%s",
              (st, actor["id"], reason if st == "Rejected" else None, gid))
    label = {"gatepass": "Gate pass", "outpass": "Outpass", "late_arrival": "Late arrival"}.get(g["type"], g["type"])
    wa_template(g["requester_mobile"], settings(c).get("wa_tpl_gatepass_result"),
                {"name": g["requester"], "ref": g["ref_no"], "type": label, "status": st, "approver": actor["name"],
                 "reason": reason or "-", "id": gid})
    return st


@app.post("/api/gatepass/{gid}/{decision}")
async def gatepass_decide(gid: int, decision: str, request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json() if (await request.body()) else {}
    g = c.execute("SELECT * FROM gatepasses WHERE id=%s", (gid,)).fetchone()
    if not g:
        raise HTTPException(404, "Not found")
    if decision == "return":
        if g["requester_id"] != u["id"] and not u["role_set"] & {"admin", "approver"}:
            raise HTTPException(403, "Not allowed")
        if g["status"] != "Approved" or g["returned_at"]:
            raise HTTPException(400, "Only an approved pass that is still out can be marked returned")
        c.execute("UPDATE gatepasses SET returned_at=now(), return_note=%s WHERE id=%s", (b.get("note"), gid))
        return {"ok": True}
    if decision == "cancel":
        if g["requester_id"] != u["id"] or g["status"] != "Pending":
            raise HTTPException(400, "Only your own pending request can be cancelled")
        c.execute("UPDATE gatepasses SET status='Cancelled', action_token=NULL WHERE id=%s", (gid,))
        return {"ok": True}
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "Unknown action")
    if not can_act(u, g):
        raise HTTPException(403, "This request is with " + (c.execute("SELECT name FROM users WHERE id=%s", (g["approver_id"],)).fetchone() or {}).get("name", "another approver"))
    return {"status": gatepass_act(c, gid, u, decision, b.get("reason"))}


# ---- expense claims
def claim_calc(c, form_type, lines, cat=None):
    s = settings(c)
    rate = {"bike": D(s["rate_bike"]), "car": D(s["rate_car"])}
    out, flags, total = [], [], Decimal(0)
    for l in lines or []:
        l = dict(l)
        if form_type == "conveyance":
            km = D(l.get("km"))
            if km <= 0:
                continue
            veh = l.get("vehicle") if l.get("vehicle") in rate else "bike"
            l.update(vehicle=veh, km=km, rate=rate[veh], amount=(km * rate[veh]).quantize(Decimal("0.01")))
        else:
            l["amount"] = D(l.get("amount"))
            if l["amount"] <= 0:
                continue
            lim = {"food": D(s["food_limit_day"]), "accommodation": D(s["accom_limit_day"])}.get((l.get("head") or "").lower())
            if lim and l["amount"] > lim:
                flags.append(f"{l.get('date') or ''} {l.get('head')}: Rs {l['amount']:,.0f} is over the Rs {lim:,.0f} daily limit")
        total += l["amount"]
        out.append(l)
    return out, total.quantize(Decimal("0.01")), flags


CL_Q = ("SELECT x.*, u.name employee, u.mobile employee_mobile, u.department, a.name approver, p.name approved_by_name, pb.name paid_by_name"
        " FROM expense_claims x LEFT JOIN users u ON u.id=x.user_id LEFT JOIN users a ON a.id=x.approver_id"
        " LEFT JOIN users p ON p.id=x.approved_by LEFT JOIN users pb ON pb.id=x.paid_by")


@app.get("/api/claims")
def claims_list(scope: str = "mine", u=Depends(user), c=Depends(db)):
    if scope == "approvals":
        return c.execute(CL_Q + " WHERE x.approver_id=%s AND x.status<>'Draft' ORDER BY (x.status='Pending') DESC, x.id DESC LIMIT 300",
                         (u["id"],)).fetchall()
    if scope == "payments":
        need(u, "accounts")
        return c.execute(CL_Q + " WHERE x.status IN ('Approved','Paid') ORDER BY (x.status='Approved') DESC, x.id DESC LIMIT 300").fetchall()
    if scope == "all":
        need(u, "admin", "accounts")
        return c.execute(CL_Q + " ORDER BY x.id DESC LIMIT 500").fetchall()
    return c.execute(CL_Q + " WHERE x.user_id=%s ORDER BY x.id DESC LIMIT 200", (u["id"],)).fetchall()


@app.get("/api/claims/gps-trips")
def claim_gps(period: str, u=Depends(user), c=Depends(db)):
    """My tracked field trips of the month (Travel / KM) to fill a conveyance claim."""
    return c.execute("SELECT t.trip_date::text date, round(coalesce(t.road_km,t.gps_km,0)::numeric,1) km, coalesce(t.vehicle,'bike') vehicle,"
                     " concat_ws(' > ', nullif(t.start_place,''), (SELECT string_agg(coalesce(p.label,''),' > ' ORDER BY p.ts) FROM trip_points p"
                     "  WHERE p.trip_id=t.id AND p.kind='visit'), nullif(t.end_place,'')) places FROM trips t"
                     " WHERE t.user_id=%s AND to_char(t.trip_date,'YYYY-MM')=%s AND t.ended_at IS NOT NULL"" ORDER BY trip_date", (u["id"], period)).fetchall()


@app.post("/api/claims")
@app.put("/api/claims/{cid}")
async def claim_save(request: Request, cid: int = None, u=Depends(user), c=Depends(db)):
    b = await request.json()
    ft = b.get("form_type") if b.get("form_type") in ("conveyance", "outstation", "misc") else "conveyance"
    lines, total, flags = claim_calc(c, ft, b.get("lines"))
    submit = bool(b.get("submit"))
    if submit and not lines:
        raise HTTPException(400, "Add at least one line with an amount / km")
    with c.transaction():
        if cid:
            x = c.execute("SELECT * FROM expense_claims WHERE id=%s FOR UPDATE", (cid,)).fetchone()
            if not x or x["user_id"] != u["id"]:
                raise HTTPException(403, "Not your claim")
            if x["status"] not in ("Draft", "Rejected"):
                raise HTTPException(400, f"This claim is {x['status']} - it cannot be changed")
            c.execute("UPDATE expense_claims SET form_type=%s, period=%s, lines=%s, total=%s, flags=%s WHERE id=%s",
                      (ft, b.get("period"), json.dumps(lines, default=str), total, json.dumps(flags), cid))
        else:
            cid = c.execute("INSERT INTO expense_claims(ref_no,user_id,form_type,period,lines,total,flags) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                            (next_no(c, "EX"), u["id"], ft, b.get("period") or today_ist().strftime("%Y-%m"), json.dumps(lines, default=str),
                             total, json.dumps(flags))).fetchone()["id"]
        if submit:
            ap = approver_for(c, u)
            tok = secrets.token_urlsafe(18)
            c.execute("UPDATE expense_claims SET status='Pending', approver_id=%s, submitted_at=now(), action_token=%s, review_note=NULL WHERE id=%s",
                      (ap["id"], tok, cid))
    x = c.execute(CL_Q + " WHERE x.id=%s", (cid,)).fetchone()
    if submit:
        ap = c.execute("SELECT name, mobile FROM users WHERE id=%s", (x["approver_id"],)).fetchone()
        wa_template(ap["mobile"], settings(c).get("wa_tpl_claim_request"),
                    {"name": ap["name"], "ref": x["ref_no"], "requester": u["name"], "form": ft.title(), "period": x["period"],
                     "total": f"Rs {x['total']:,.2f}", "token": x["action_token"]})
    return x


def claim_act(c, cid, actor, decision, note=None, paid=None):
    x = c.execute(CL_Q + " WHERE x.id=%s", (cid,)).fetchone()
    if not x:
        raise HTTPException(404, "Not found")
    if decision in ("approve", "reject"):
        if x["status"] != "Pending":
            raise HTTPException(400, f"Already {x['status'].lower()}")
        if decision == "reject" and not (note or "").strip():
            raise HTTPException(400, "Give a reason for rejecting")
        st = "Approved" if decision == "approve" else "Rejected"
        c.execute("UPDATE expense_claims SET status=%s, approved_by=%s, approved_at=now(), review_note=%s, action_token=NULL WHERE id=%s",
                  (st, actor["id"], note, cid))
    else:   # paid
        if x["status"] != "Approved":
            raise HTTPException(400, "Only an approved claim can be marked paid")
        st, pc = "Paid", None
        if (paid or {}).get("from_petty_cash"):
            pc = c.execute("INSERT INTO petty_cash(entry_date,given_to,account_head,expense,remarks,source,created_by) VALUES(%s,%s,%s,%s,%s,'claim',%s)"
                           " RETURNING id", (today_ist(), (x["employee"] or "").upper(),
                                             "CONVEYANCE" if x["form_type"] == "conveyance" else "TRAVELLING EXPENSES",
                                             x["total"], f"Expense claim {x['ref_no']} ({x['period']})", actor["id"])).fetchone()["id"]
        c.execute("UPDATE expense_claims SET status='Paid', paid_at=now(), paid_by=%s, paid_mode=%s, paid_ref=%s, petty_cash_id=%s WHERE id=%s",
                  (actor["id"], "Petty cash" if pc else (paid or {}).get("mode"), (paid or {}).get("reference"), pc, cid))
    wa_template(x["employee_mobile"], settings(c).get("wa_tpl_claim_result"),
                {"name": x["employee"], "ref": x["ref_no"], "status": st, "by": actor["name"], "total": f"Rs {x['total']:,.2f}",
                 "note": note or "-"})
    return st


@app.post("/api/claims/{cid}/{decision}")
async def claim_decide(cid: int, decision: str, request: Request, u=Depends(user), c=Depends(db)):
    b = await request.json() if (await request.body()) else {}
    x = c.execute("SELECT * FROM expense_claims WHERE id=%s", (cid,)).fetchone()
    if not x:
        raise HTTPException(404, "Not found")
    if decision == "delete":
        if x["user_id"] != u["id"] or x["status"] not in ("Draft", "Rejected"):
            raise HTTPException(400, "Only your own draft / rejected claim can be deleted")
        c.execute("DELETE FROM files WHERE owner_type='claim' AND owner_id=%s", (cid,))
        c.execute("DELETE FROM expense_claims WHERE id=%s", (cid,))
        return {"ok": True}
    if decision == "paid":
        need(u, "accounts")
    elif decision in ("approve", "reject"):
        if not can_act(u, x):
            raise HTTPException(403, "This claim is with another approver")
    else:
        raise HTTPException(404, "Unknown action")
    with c.transaction():
        return {"status": claim_act(c, cid, u, decision, b.get("note"), b)}


# ---- one-tap approve / reject links from WhatsApp (no login; the token is single-use)
@app.get("/r/{kind}/{token}", response_class=HTMLResponse)
def one_tap(kind: str, token: str, reason: str = "", c=Depends(db)):
    ensure_schema(c)
    tbl = {"ga": "gatepasses", "gr": "gatepasses", "ca": "expense_claims", "cr": "expense_claims"}.get(kind)
    page = lambda t, m: HTMLResponse(f"<!doctype html><meta name=viewport content='width=device-width'><body style='font-family:system-ui;"
                                     f"padding:32px;max-width:460px;margin:auto'><h2 style='color:#4C6F87'>Crayon Roofings</h2><h3>{html.escape(t)}</h3>"
                                     f"<p>{m}</p></body>")
    if not tbl or not token:
        return page("Link not valid", "")
    row = c.execute(f"SELECT * FROM {tbl} WHERE action_token=%s", (token,)).fetchone()
    if not row:
        return page("Already done", "This request was already approved or rejected, or the link is old.")
    actor = c.execute("SELECT id, name FROM users WHERE id=%s", (row["approver_id"],)).fetchone()
    reject = kind.endswith("r")
    if reject and not reason.strip():
        return page("Reason for rejecting", f"<form><input name=reason required style='width:100%;padding:10px;font-size:16px' "
                                            f"placeholder='Reason'><p><button style='padding:10px 18px;font-size:16px'>Reject</button></p></form>")
    with c.transaction():
        if tbl == "gatepasses":
            st = gatepass_act(c, row["id"], actor, "reject" if reject else "approve", reason)
        else:
            st = claim_act(c, row["id"], actor, "reject" if reject else "approve", reason or None)
    return page(f"{row['ref_no']} {st.lower()}", "The requester has been informed. You can close this page.")


@app.get("/print/pass/{gid}", response_class=HTMLResponse)
def print_pass(gid: int, u=Depends(user), c=Depends(db)):
    g = c.execute(GP_Q + " WHERE g.id=%s", (gid,)).fetchone()
    if not g or (g["requester_id"] != u["id"] and not u["role_set"] & {"admin", "approver", "accounts"} and g["approver_id"] != u["id"]):
        raise HTTPException(404, "Not found")
    e = lambda v: html.escape(str(v if v is not None else "-"))
    label = {"gatepass": "GATE PASS", "outpass": "OUTPASS", "late_arrival": "LATE ARRIVAL"}.get(g["type"], g["type"]).upper()
    rows = [("Ref no", g["ref_no"]), ("Name", g["requester"]), ("Department", g["department"]), ("Date", g["req_date"]),
            ("In-time" if g["type"] == "late_arrival" else "Out-time", g["out_time"]), ("Expected return", g["in_time"]),
            ("On duty", "Yes" if g["on_duty"] else "No"), ("Purpose", g["purpose"]), ("Status", g["status"]),
            ("Approved by", g["actioned_by_name"]), ("Approved at", g["actioned_at"] and g["actioned_at"].astimezone(IST).strftime("%d-%m-%Y %H:%M")),
            ("Returned at", g["returned_at"] and g["returned_at"].astimezone(IST).strftime("%d-%m-%Y %H:%M"))]
    trs = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in rows if v not in (None, ""))
    return (f"<!doctype html><title>{e(g['ref_no'])}</title><style>body{{font-family:Arial;margin:24px}}.c{{border:2px solid #15181B;max-width:520px;padding:18px}}"
            f"h2{{margin:0;color:#4C6F87}}table{{width:100%;border-collapse:collapse;margin-top:12px}}th,td{{border:1px solid #A5A7A9;padding:7px;text-align:left}}"
            f"th{{width:38%;background:#f2f4f6}}.s{{font-size:22px;font-weight:bold;margin-top:6px}}</style><div class=c><h2>CRAYON ROOFINGS &amp; STRUCTURES</h2>"
            f"<div class=s>{label}</div><table>{trs}</table></div><script>print()</script>")


# ================================================================ CRM: inbound leads (WATI WhatsApp + website) -> owner (Mohana)
def hook_token(c):
    t = settings(c).get("hook_token")
    if not t:
        t = secrets.token_urlsafe(16)
        c.execute("INSERT INTO settings(key,val) VALUES('hook_token',%s) ON CONFLICT(key) DO NOTHING", (t,))
        t = settings(c).get("hook_token")
    return t


def words_of(s, key):
    return sorted({w.strip().lower() for w in (s.get(key) or "").split(",") if w.strip()}, key=len, reverse=True)


def sort_text(s, text):
    """'crayon' | 'other' | 'mixed' | None from keywords (longer phrases first, so 'welding rod' is not also 'rod')."""
    t = " " + re.sub(r"[^a-z0-9+ ]", " ", (text or "").lower()) + " "
    hits = {}
    for key in ("lead_words_crayon", "lead_words_other"):
        for w in words_of(s, key):
            if f" {w} " in t:
                hits.setdefault(key, []).append(w)
                t = t.replace(f" {w} ", " ")
    if "lead_words_crayon" in hits and "lead_words_other" in hits:
        return "mixed", hits
    return ("crayon" if "lead_words_crayon" in hits else "other" if hits else None), hits


def ai_sort(text):
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not (text or "").strip():
        return None
    body = json.dumps({"model": os.environ.get("CLAUDE_MODEL", "claude-haiku-4-5"), "max_tokens": 60, "messages": [{"role": "user", "content":
        "One WhatsApp number serves three companies. crayon = Crayon Roofings (metal roofing sheets, colour coated sheets, purlins, "
        "self-drilling screws, welding electrodes, grinding wheels, ventilators). other = Bharat Steel (TMT, plates, beams, coils, pipes) or "
        "Metfraa (pre-engineered buildings, sheds). not_lead = job seekers, spam, greetings only. Reply with one word: crayon, other, "
        f"not_lead or unclear.\n\nMessages:\n{text[:1500]}"}]}).encode()
    try:
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())["content"][0]["text"].strip().lower()
        return next((w for w in ("crayon", "not_lead", "other", "unclear") if w in out), None)
    except Exception as e:
        print("AI sort failed", e)
        return None


def lead_owner(c):
    v = settings(c).get("lead_owner_id")
    if str(v or "").isdigit():
        r = c.execute("SELECT id,name,mobile FROM users WHERE id=%s AND active", (int(v),)).fetchone()
        if r:
            return r
    return c.execute("SELECT id,name,mobile FROM users WHERE active AND roles LIKE '%%sales%%' ORDER BY id LIMIT 1").fetchone()


def inbound_lead(c, x):
    """x: channel, source, name, company, phone, email, city, text, product. New lead (or note on the existing one) for the owner."""
    s = settings(c)
    phone10 = re.sub(r"\D", "", x.get("phone") or "")[-10:]
    old = c.execute("SELECT id, owner_id, company FROM leads WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),10)=%s AND %s<>''"
                    " ORDER BY id DESC LIMIT 1", (phone10, phone10)).fetchone() if phone10 else None
    stamp = dt.datetime.now(IST).strftime("%d-%m %H:%M")
    if old:
        c.execute("UPDATE leads SET remarks=left(concat_ws(E'\\n', remarks, %s::text), 4000), last_inbound_at=now(), updated_at=now(),"
                  " status=CASE WHEN status IN ('Lost') THEN 'New' ELSE status END WHERE id=%s",
                  (f"[{stamp} {x['channel']}] {(x.get('text') or '').strip()[:600]}", old["id"]))
        return old["id"], False
    own = lead_owner(c)
    lid = c.execute("INSERT INTO leads(lead_no,company,contact_person,mobile,email,city,source,channel,requirement,products,status,priority,owner_id,"
                    "next_follow_up,remarks,last_inbound_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'New','Hot',%s,CURRENT_DATE,%s,now()) RETURNING id",
                    (next_no(c, "LD"), (x.get("company") or x.get("name") or ("WhatsApp +" + (x.get("phone") or "")))[:200],
                     (x.get("name") or "")[:120] or None, x.get("phone"), x.get("email"), x.get("city"), x["source"], x["channel"],
                     (x.get("text") or "")[:1000] or None, x.get("product"), own and own["id"],
                     f"[{stamp} {x['channel']}] {(x.get('text') or '').strip()[:1500]}")).fetchone()["id"]
    if own:
        wa_template(own["mobile"], s.get("wa_tpl_lead_assigned"),
                    {"name": own["name"].split()[0], "lead": (x.get("company") or x.get("name") or "-") + (f" ({x['product']})" if x.get("product") else ""),
                     "phone": x.get("phone") or "-", "message": (x.get("text") or "-").replace("\n", " ")[:300], "source": x["source"]})
    return lid, True


@app.api_route("/hook/wati", methods=["GET", "POST"])
async def hook_wati(request: Request, t: str = "", c=Depends(db)):
    ensure_schema(c)
    if not t or not hmac.compare_digest(t, hook_token(c)):
        raise HTTPException(401, "bad token")
    if request.method == "GET":
        return {"ok": True, "note": "WATI webhook address is correct. Add it in WATI > Webhooks, event: Message Received."}
    try:
        p = await request.json()
    except Exception:
        raise HTTPException(400, "bad json")
    s = settings(c)
    ev = str(p.get("eventType") or "")
    if ev not in ("message", "newContactMessageReceived") or p.get("owner") in (True, "true"):
        return {"result": "ignored"}
    phone = re.sub(r"\D", "", str(p.get("waId") or ""))
    if not phone:
        return {"result": "ignored (no number)"}
    name = (p.get("senderName") or "").strip()[:120]
    text = (p.get("text") or (p.get("listReply") or {}).get("title") or (p.get("buttonReply") or {}).get("text")
            or (f"[{p.get('type')}]" if p.get("type") not in (None, "text") else "") or "").strip()[:2000]
    ext = str(p.get("whatsappMessageId") or p.get("id") or f"{phone}-{p.get('timestamp')}")
    with c.transaction():
        if not c.execute("INSERT INTO lead_events(channel,ext_id,phone,name,text,payload) VALUES('wati',%s,%s,%s,%s,%s) ON CONFLICT(ext_id) DO NOTHING"
                         " RETURNING id", (ext, phone, name or None, text or None, json.dumps(p)[:20000])).fetchone():
            return {"result": "duplicate"}
        if s.get("lead_capture") == "off":
            return {"result": "capture off"}
        if c.execute("SELECT 1 FROM users WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),10)=%s", (phone[-10:],)).fetchone():
            return {"result": "staff number - ignored"}
        ct = c.execute("INSERT INTO wa_contacts(phone,name,conv) VALUES(%s,%s,%s) ON CONFLICT(phone) DO UPDATE SET name=coalesce(EXCLUDED.name,wa_contacts.name),"
                       " conv=left(concat_ws(E'\\n',wa_contacts.conv,EXCLUDED.conv),6000), last_at=now() RETURNING *",
                       (phone, name or None, text or None)).fetchone()
        res = None
        if ct["status"] == "crayon" or ct["lead_id"]:
            lid, new = inbound_lead(c, {"channel": "WhatsApp", "source": "WhatsApp", "name": name, "phone": phone, "text": text})
            res = f"{'new' if new else 'existing'} lead #{lid}"
        elif ct["status"] in ("other", "not_lead"):
            res = f"{ct['status']} chat - not a Crayon lead"
        else:
            ign = next((w for w in words_of(s, "lead_ignore_words") if f" {w} " in f" {(ct['conv'] or '').lower()} "), None)
            k, hits = sort_text(s, ct["conv"])
            how, note = "keywords", ", ".join(w for v in hits.values() for w in v)
            if ign:
                k, how, note = "not_lead", "ignore words", ign
            elif k in (None, "mixed"):
                a = ai_sort(ct["conv"])
                if a in ("crayon", "other", "not_lead"):
                    k, how, note = a, "Claude", note
            if k in ("crayon", "other", "not_lead"):
                c.execute("UPDATE wa_contacts SET status=%s, how=%s, note=%s, decided_at=now() WHERE phone=%s", (k, how, note[:300], phone))
            if k == "crayon":
                lid, new = inbound_lead(c, {"channel": "WhatsApp", "source": "WhatsApp", "name": name, "phone": phone, "text": ct["conv"],
                                            "product": note[:120]})
                c.execute("UPDATE wa_contacts SET lead_id=%s WHERE phone=%s", (lid, phone))
                res = f"Crayon ({how}: {note}) - {'new' if new else 'existing'} lead #{lid}"
            else:
                res = {"other": "Bharat Steel / Metfraa chat - not ours", "not_lead": "not a lead"}.get(k, "to sort - no clear keywords yet")
        c.execute("UPDATE lead_events SET result=%s WHERE ext_id=%s", (res, ext))
    return {"result": res}


@app.api_route("/hook/web", methods=["POST", "OPTIONS", "GET"])
async def hook_web(request: Request, c=Depends(db)):
    """Website enquiry forms post here (JSON or form fields: name, phone, email, company, city, product, message)."""
    ensure_schema(c)
    s = settings(c)
    origin = (request.headers.get("origin") or "").rstrip("/")
    allowed = [o.strip().rstrip("/").lower() for o in (s.get("web_origins") or "").split(",") if o.strip()]
    hdr = {"Access-Control-Allow-Origin": origin, "Vary": "Origin", "Access-Control-Allow-Methods": "POST, OPTIONS",
           "Access-Control-Allow-Headers": "Content-Type"} if origin.lower() in allowed else {}
    if request.method == "OPTIONS":
        return Response(status_code=204 if hdr else 403, headers=hdr)
    if request.method == "GET":
        return {"ok": True, "note": "Website lead address is correct - forms POST here."}
    if not hdr and request.query_params.get("t") != hook_token(c):
        return JSONResponse({"error": "This website is not allowed to send leads (Settings > website origins)"}, 403)
    ct = request.headers.get("content-type", "")
    b = await request.json() if "json" in ct else dict(await request.form())
    if (b.get("website") or "").strip():   # honeypot field filled by bots
        return JSONResponse({"ok": True}, headers=hdr)
    phone = re.sub(r"\D", "", str(b.get("phone") or b.get("mobile") or ""))
    if len(phone) < 10 and not (b.get("email") or "").strip():
        return JSONResponse({"error": "Please give a phone number or email"}, 400, headers=hdr)
    with c.transaction():
        ext = "web-" + hashlib.sha1(f"{phone}|{b.get('email')}|{b.get('message')}|{today_ist()}".encode()).hexdigest()[:20]
        if not c.execute("INSERT INTO lead_events(channel,ext_id,phone,name,text,payload) VALUES('web',%s,%s,%s,%s,%s) ON CONFLICT(ext_id) DO NOTHING RETURNING id",
                         (ext, phone, (b.get("name") or "")[:120], (b.get("message") or "")[:2000], json.dumps(b, default=str)[:8000])).fetchone():
            return JSONResponse({"ok": True}, headers=hdr)
        src = "Website" + (f" - {b.get('source') or b.get('utm_source')}" if (b.get("source") or b.get("utm_source")) else "")
        lid, new = inbound_lead(c, {"channel": "Website", "source": src[:60], "name": (b.get("name") or "").strip(), "company": (b.get("company") or "").strip(),
                                    "phone": phone or None, "email": (b.get("email") or "").strip() or None, "city": (b.get("city") or "").strip() or None,
                                    "product": (b.get("product") or "").strip() or None, "text": (b.get("message") or "").strip()})
        c.execute("UPDATE lead_events SET result=%s, lead_id=%s WHERE ext_id=%s", (f"{'new' if new else 'existing'} lead #{lid}", lid, ext))
    return JSONResponse({"ok": True}, headers=hdr)


@app.api_route("/api/cron/daily", methods=["GET", "POST"])
def cron_daily(t: str = "", c=Depends(db)):
    """Call once a morning (external cron): WhatsApp each owner their follow-ups due today / overdue."""
    ensure_schema(c)
    if not t or not hmac.compare_digest(t, hook_token(c)):
        raise HTTPException(401, "bad token")
    s, sent = settings(c), []
    for o in c.execute("SELECT us.id, us.name, us.mobile, count(*) n, count(*) FILTER (WHERE x.next_follow_up < CURRENT_DATE) overdue,"
                       " string_agg(x.company, ', ' ORDER BY x.next_follow_up) names FROM leads x JOIN users us ON us.id=x.owner_id"
                       " WHERE x.next_follow_up <= CURRENT_DATE AND x.status NOT IN ('Converted','Lost') AND us.active GROUP BY us.id").fetchall():
        okk = wa_template(o["mobile"], s.get("wa_tpl_followup"), {"name": o["name"].split()[0], "customer": (o["names"] or "")[:300],
                          "task": f"{o['n']} follow-up(s) due" + (f", {o['overdue']} overdue" if o["overdue"] else ""), "time": today_ist().strftime("%d-%m-%Y")})
        sent.append({"user": o["name"], "due": o["n"], "sent": okk})
    return {"ok": True, "sent": sent}


@app.get("/api/inbox")
def lead_inbox(u=Depends(user), c=Depends(db)):
    need(u, "sales")
    s = settings(c)
    out = {"pending": c.execute("SELECT * FROM wa_contacts WHERE status='pending' ORDER BY last_at DESC LIMIT 200").fetchall(),
           "events": c.execute("SELECT id,channel,phone,name,left(text,160) text,result,lead_id,created_at FROM lead_events ORDER BY id DESC LIMIT 100").fetchall(),
           "today": c.execute("SELECT count(*) FILTER (WHERE channel IN ('WhatsApp','Website') AND created_at::date=CURRENT_DATE) n FROM leads").fetchone()["n"],
           "owner": (lead_owner(c) or {}).get("name"), "capture": s.get("lead_capture")}
    if "admin" in u["role_set"]:
        tok = hook_token(c)
        out.update(wati_url=f"{APP_URL}/hook/wati?t={tok}", web_url=f"{APP_URL}/hook/web", cron_url=f"{APP_URL}/api/cron/daily?t={tok}",
                   wa_ready=WA_READY, ai_ready=bool(os.environ.get("ANTHROPIC_API_KEY")))
    return out


@app.post("/api/inbox/{phone}/{decision}")
def inbox_sort(phone: str, decision: str, u=Depends(user), c=Depends(db)):
    need(u, "sales")
    if decision not in ("crayon", "other", "not_lead"):
        raise HTTPException(400, "bad choice")
    with c.transaction():
        ct = c.execute("SELECT * FROM wa_contacts WHERE phone=%s FOR UPDATE", (phone,)).fetchone()
        if not ct:
            raise HTTPException(404, "Not found")
        c.execute("UPDATE wa_contacts SET status=%s, how='by hand', note=%s, decided_at=now() WHERE phone=%s", (decision, u["name"], phone))
        if decision == "crayon":
            lid, new = inbound_lead(c, {"channel": "WhatsApp", "source": "WhatsApp", "name": ct["name"], "phone": phone, "text": ct["conv"]})
            c.execute("UPDATE wa_contacts SET lead_id=%s WHERE phone=%s", (lid, phone))
            return {"lead_id": lid, "new": new}
    return {"ok": True}


# ================================================================ PETTY CASH
PC_F = ["entry_date", "given_to", "account_head", "receipt", "expense", "remarks"]


@app.get("/api/pettycash")
def petty(month: str = "", u=Depends(user), c=Depends(db)):
    need(u, "accounts")
    if not month:
        month = today_ist().strftime("%Y-%m")
    y, m = map(int, month.split("-"))
    d1 = dt.date(y, m, 1)
    d2 = dt.date(y + (m == 12), m % 12 + 1, 1)
    opening = c.execute("SELECT coalesce(sum(receipt-expense),0) v FROM petty_cash WHERE entry_date<%s", (d1,)).fetchone()["v"]
    rows = c.execute("SELECT p.*, us.name created_name FROM petty_cash p LEFT JOIN users us ON us.id=p.created_by"
                     " WHERE entry_date>=%s AND entry_date<%s ORDER BY entry_date, id", (d1, d2)).fetchall()
    bal = opening
    for r in rows:
        bal += (r["receipt"] or 0) - (r["expense"] or 0)
        r["balance"] = bal
    heads = c.execute("SELECT coalesce(account_head,'-') k, sum(expense) v FROM petty_cash WHERE entry_date>=%s AND entry_date<%s AND expense>0"
                      " GROUP BY 1 ORDER BY 2 DESC", (d1, d2)).fetchall()
    people = c.execute("SELECT coalesce(given_to,'-') k, sum(expense) v FROM petty_cash WHERE entry_date>=%s AND entry_date<%s AND expense>0"
                       " GROUP BY 1 ORDER BY 2 DESC", (d1, d2)).fetchall()
    months = c.execute("SELECT to_char(entry_date,'YYYY-MM') k, sum(receipt) r, sum(expense) e FROM petty_cash GROUP BY 1 ORDER BY 1").fetchall()
    names = [r["v"] for r in c.execute("SELECT DISTINCT given_to v FROM petty_cash WHERE given_to IS NOT NULL ORDER BY 1")]
    hl = [r["v"] for r in c.execute("SELECT value v FROM list_items WHERE list='pc_head' ORDER BY sort, value")]
    hl += [r["v"] for r in c.execute("SELECT DISTINCT account_head v FROM petty_cash WHERE account_head IS NOT NULL ORDER BY 1") if r["v"] not in hl]
    return {"month": month, "opening": opening, "locked_until": settings(c).get("petty_locked_until") or "", "receipts": sum(r["receipt"] or 0 for r in rows),
            "expenses": sum(r["expense"] or 0 for r in rows), "closing": bal, "rows": rows, "heads": heads, "people": people,
            "months": months, "names": names, "head_list": hl}


def petty_lock_check(c, *dates):
    lock = settings(c).get("petty_locked_until") or ""
    for d in dates:
        if lock and d and str(d)[:10] <= lock:
            raise HTTPException(400, f"Petty cash is locked up to {dt.date.fromisoformat(lock):%d-%m-%Y}. Ask admin to unlock the month.")


@app.post("/api/pettycash/lock")
async def petty_lock(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    until = ((await request.json()).get("until") or "")[:10]
    if until:
        dt.date.fromisoformat(until)
    c.execute("INSERT INTO settings(key,val) VALUES('petty_locked_until',%s) ON CONFLICT(key) DO UPDATE SET val=EXCLUDED.val", (until,))
    return {"ok": True, "locked_until": until}


@app.post("/api/pettycash")
@app.put("/api/pettycash/{rid}")
async def petty_save(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "accounts")
    b = await request.json()
    for k in ("receipt", "expense"):
        b[k] = float(b.get(k) or 0)
    if b["receipt"] <= 0 and b["expense"] <= 0:
        raise HTTPException(400, "Enter a receipt or an expense amount")
    if not b.get("entry_date"):
        raise HTTPException(400, "Date is required")
    for k in ("given_to", "account_head"):
        b[k] = (b.get(k) or "").strip().upper() or None
    with c.transaction():
        if rid:
            old = c.execute("SELECT entry_date FROM petty_cash WHERE id=%s", (rid,)).fetchone()
            petty_lock_check(c, b["entry_date"], old and old["entry_date"])
            return upsert(c, "petty_cash", PC_F, b, rid)
        petty_lock_check(c, b["entry_date"])
        b["created_by"] = u["id"]
        return upsert(c, "petty_cash", PC_F + ["created_by"], b)


@app.delete("/api/pettycash/{rid}")
def petty_del(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "accounts")
    old = c.execute("SELECT entry_date FROM petty_cash WHERE id=%s", (rid,)).fetchone()
    petty_lock_check(c, old and old["entry_date"])
    c.execute("DELETE FROM petty_cash WHERE id=%s", (rid,))
    return {"ok": True}


# ================================================================ PRODUCTION: masters, files, coils, job cards
LISTS = ("brand", "colour", "type", "thickness", "unit")


@app.get("/api/lists")
def get_lists(u=Depends(user), c=Depends(db)):
    out = {k: [] for k in LISTS}
    for r in c.execute("SELECT id,list,value,active FROM list_items ORDER BY list, sort, value"):
        out.setdefault(r["list"], []).append(r)
    out["sections"] = c.execute("SELECT * FROM purlin_sections ORDER BY name").fetchall()
    return out


@app.post("/api/lists")
async def add_list_item(request: Request, u=Depends(user), c=Depends(db)):
    need(u, "admin", "production")
    b = await request.json()
    lst, val = (b.get("list") or "").strip(), (b.get("value") or "").strip().upper()
    if lst not in LISTS or not val:
        raise HTTPException(400, "Choose a list and enter a value")
    n = c.execute("SELECT coalesce(max(sort),0)+1 n FROM list_items WHERE list=%s", (lst,)).fetchone()["n"]
    c.execute("INSERT INTO list_items(list,value,sort) VALUES(%s,%s,%s) ON CONFLICT(list,value) DO UPDATE SET active=TRUE",
              (lst, val, n))
    return {"ok": True}


@app.put("/api/lists/{rid}")
async def edit_list_item(rid: int, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    return upsert(c, "list_items", ["value", "active", "sort"], await request.json(), rid)


@app.post("/api/sections")
@app.put("/api/sections/{rid}")
async def save_section(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    b = await request.json()
    if not rid and (not (b.get("name") or "").strip() or D(b.get("kg_per_m")) <= 0):
        raise HTTPException(400, "Enter the section name and kg per metre")
    return upsert(c, "purlin_sections", ["name", "ptype", "thickness", "gsm", "kg_per_m", "active"], b, rid)


# ---------------- files (PDF / image attachments, stored in the database)
MAX_FILE = 4_000_000


@app.post("/api/files")
async def upload_file(request: Request, owner_type: str, owner_id: int, name: str = "file", u=Depends(user), c=Depends(db)):
    if owner_type == "claim":   # any staff member attaches bills to their own claim
        x = c.execute("SELECT user_id, status FROM expense_claims WHERE id=%s", (owner_id,)).fetchone()
        if not x or (x["user_id"] != u["id"] and "admin" not in u["role_set"]):
            raise HTTPException(403, "Not your claim")
    else:
        need(u, "sales", "production", "dispatch", "purchase")
    if owner_type not in ("coil", "job_card", "order", "customer", "claim"):
        raise HTTPException(400, "Bad owner")
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > MAX_FILE:
        raise HTTPException(400, "File is larger than 4 MB. Please compress or split the PDF.")
    mime = request.headers.get("content-type", "application/octet-stream").split(";")[0]
    r = c.execute("INSERT INTO files(owner_type,owner_id,name,mime,size,data,uploaded_by) VALUES(%s,%s,%s,%s,%s,%s,%s) "
                  "RETURNING id,name,size", (owner_type, owner_id, name[:200], mime, len(data), data, u["id"])).fetchone()
    if owner_type == "coil":
        c.execute("UPDATE coils SET file_id=coalesce(file_id,%s) WHERE id=%s", (r["id"], owner_id))
    return r


@app.get("/api/files")
def list_files(owner_type: str, owner_id: int, u=Depends(user), c=Depends(db)):
    return c.execute("SELECT id,name,mime,size,created_at FROM files WHERE owner_type=%s AND owner_id=%s ORDER BY id",
                     (owner_type, owner_id)).fetchall()


@app.get("/api/files/{fid}/{fname}")
@app.get("/api/files/{fid}")
def get_file(fid: int, fname: str = "", u=Depends(user), c=Depends(db)):
    f = c.execute("SELECT name,mime,data FROM files WHERE id=%s", (fid,)).fetchone()
    if not f:
        raise HTTPException(404, "File not found")
    return Response(bytes(f["data"]), media_type=f["mime"] or "application/octet-stream",
                    headers={"Content-Disposition": f'inline; filename="{f["name"]}"', "Cache-Control": "private, max-age=3600"})


@app.delete("/api/files/{fid}")
def delete_file(fid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    c.execute("UPDATE coils SET file_id=NULL WHERE file_id=%s", (fid,))
    c.execute("DELETE FROM files WHERE id=%s", (fid,))
    return {"ok": True}


# ---------------- coils (JSW invoice + test certificate) and live coil stock
COIL_F = ["coil_no", "supplier", "works", "invoice_no", "invoice_date", "product", "brand", "thickness", "width_mm", "colour",
          "grade", "coating_gsm", "heat_no", "tc_no", "weight_mt", "rate_pmt", "truck_no", "location", "closed", "remarks"]
# weight taken from a coil by one job card line: measured (coil in - coil out) when entered, otherwise estimated
# from the line - KG lines = qty, SQM lines = sqm x thickness (mm) x 7.85 kg (steel)
USED_KG = ("CASE WHEN l.coil_in_wt IS NOT NULL AND l.coil_out_wt IS NOT NULL THEN greatest(l.coil_in_wt-l.coil_out_wt,0)"
           " WHEN upper(l.unit)='KG' THEN coalesce(l.qty,0)"
           " WHEN upper(l.unit)='SQM' THEN coalesce(l.qty,0)*coalesce(l.thickness,k.thickness,0)*7.85 ELSE 0 END")
COIL_Q = ("SELECT k.id,k.coil_no,k.supplier,k.works,k.invoice_no,k.invoice_date,k.product,k.brand,k.thickness,k.width_mm,k.colour,"
          "k.grade,k.coating_gsm,k.heat_no,k.tc_no,k.weight_mt,k.rate_pmt,k.truck_no,k.location,k.closed,k.remarks,k.file_id,k.created_at,"
          " round(k.weight_mt*1000,1) weight_kg,"
          " coalesce((SELECT sum(" + "{USED}" + ") FROM job_card_lines l WHERE l.coil_id=k.id),0) used_kg,"
          " (SELECT count(DISTINCT l.job_card_id) FROM job_card_lines l WHERE l.coil_id=k.id) job_cards,"
          " (SELECT count(*) FROM files f WHERE f.owner_type='coil' AND f.owner_id=k.id) files"
          " FROM coils k").replace("{USED}", USED_KG)


def coil_row(r):
    r["balance_kg"] = round(float(r["weight_kg"] or 0) - float(r["used_kg"] or 0), 1)
    r["status"] = "Closed" if r["closed"] else ("Consumed" if r["balance_kg"] <= 20 else ("In use" if float(r["used_kg"] or 0) > 0 else "In stock"))
    return r


@app.get("/api/coils")
def coils(status: str = "", u=Depends(user), c=Depends(db)):
    rows = [coil_row(r) for r in c.execute(COIL_Q + " ORDER BY k.invoice_date DESC NULLS LAST, k.coil_no")]
    if status == "available":
        rows = [r for r in rows if r["status"] in ("In stock", "In use")]
    elif status:
        rows = [r for r in rows if r["status"] == status]
    return rows


@app.get("/api/coils/{rid}")
def coil(rid: int, u=Depends(user), c=Depends(db)):
    r = c.execute(COIL_Q + " WHERE k.id=%s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Coil not found")
    r = coil_row(r)
    r["usage"] = c.execute("SELECT j.id job_card_id, j.jc_no, j.jc_date, coalesce(cu.name,j.customer_name) customer, l.type, l.nos, l.qty,"
                           " l.unit, l.coil_in_wt, l.coil_out_wt FROM job_card_lines l JOIN job_cards j ON j.id=l.job_card_id"
                           " LEFT JOIN customers cu ON cu.id=j.customer_id WHERE l.coil_id=%s ORDER BY j.jc_date, j.id", (rid,)).fetchall()
    r["files_list"] = list_files("coil", rid, u, c)
    return r


@app.post("/api/coils")
@app.put("/api/coils/{rid}")
async def save_coil(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "purchase", "production")
    b = await request.json()
    if not rid and (not (b.get("coil_no") or "").strip() or D(b.get("weight_mt")) <= 0):
        raise HTTPException(400, "Coil number and weight (MT) are required")
    if b.get("coil_no"):
        b["coil_no"] = b["coil_no"].strip().upper()
        dup = c.execute("SELECT id FROM coils WHERE coil_no=%s AND id<>%s", (b["coil_no"], rid or 0)).fetchone()
        if dup:
            raise HTTPException(400, f"Coil {b['coil_no']} already exists")
    if not rid:
        b["created_by"] = u["id"]
        return upsert(c, "coils", COIL_F + ["created_by"], b)
    return upsert(c, "coils", COIL_F, b, rid)


@app.delete("/api/coils/{rid}")
def delete_coil(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    if c.execute("SELECT 1 FROM job_card_lines WHERE coil_id=%s", (rid,)).fetchone():
        raise HTTPException(400, "This coil is used in job cards - mark it Closed instead of deleting")
    c.execute("DELETE FROM files WHERE owner_type='coil' AND owner_id=%s", (rid,))
    c.execute("DELETE FROM coils WHERE id=%s", (rid,))
    return {"ok": True}


# ---------------- job cards (Crayon format: CRS / dd / mm / yyyy / nnn, numbering restarts daily)
JC_F = ["jc_date", "jc_time", "customer_id", "customer_name", "dsr_name", "prepared_by", "checked_by", "operator", "status",
        "remarks", "section_id"]
JCL_COLS = ["sl", "brand", "thickness", "colour", "type", "sheet_width", "length_ft", "length_in", "coil_sw", "nos", "qty", "unit",
            "remarks", "coil_id", "coil_in_wt", "coil_out_wt", "mark", "length_mm", "order_item_id"]


def jc_number(c, d):
    d = d if isinstance(d, dt.date) else dt.date.fromisoformat(str(d))
    key = "JC/" + d.isoformat()
    while True:
        n = c.execute("INSERT INTO counters(key,val) VALUES(%s,1) ON CONFLICT(key) DO UPDATE SET val=counters.val+1 RETURNING val",
                      (key,)).fetchone()["val"]
        no = f"CRS / {d.day:02d} / {d.month:02d} / {d.year} / {n:03d}"
        if not c.execute("SELECT 1 FROM job_cards WHERE jc_no=%s", (no,)).fetchone():
            return no


def jc_line_calc(l, kind, kg_per_m):
    """Sheets: qty = (ft + in/12) x 0.305 x coil_sw x nos (SQM uses coil_sw 4 = 1.22 m coil width; KG uses kg per metre).
    Purlins: weight = length_mm/1000 x kg per metre x nos. A typed qty is kept when the line has no formula inputs."""
    nos = D(l.get("nos"))
    if kind == "purlin":
        lm = D(l.get("length_mm"))
        calc = (lm / 1000 * D(kg_per_m) * nos) if lm > 0 and kg_per_m else None
        l["unit"] = l.get("unit") or "KG"
    else:
        L = D(l.get("length_ft")) + D(l.get("length_in")) / 12
        unit = (l.get("unit") or "").upper()
        csw = D(l.get("coil_sw")) or (Decimal(4) if unit == "SQM" else Decimal(0))
        if unit in ("SQM", "KG") and L > 0 and csw > 0:
            calc = L * Decimal("0.305") * csw * nos
            l["coil_sw"] = csw
        elif unit == "NOS":
            calc = nos
        else:
            calc = None
    if calc is not None and not l.get("qty_manual"):
        l["qty"] = calc.quantize(Decimal("0.001"), ROUND_HALF_UP)
    return l


def write_jc_lines(c, jid, kind, section_id, lines):
    kg = None
    if kind == "purlin" and section_id:
        r = c.execute("SELECT kg_per_m FROM purlin_sections WHERE id=%s", (section_id,)).fetchone()
        kg = r and r["kg_per_m"]
    c.execute("DELETE FROM job_card_lines WHERE job_card_id=%s", (jid,))
    for i, l in enumerate(lines or []):
        if not any(l.get(k) not in (None, "") for k in ("brand", "type", "nos", "qty", "mark", "length_mm", "length_ft")):
            continue
        for k in ("coil_id", "order_item_id"):
            l[k] = int(l[k]) if str(l.get(k) or "").isdigit() else None
        for k in ("thickness", "sheet_width", "length_ft", "length_in", "coil_sw", "nos", "qty", "coil_in_wt", "coil_out_wt", "length_mm"):
            l[k] = None if l.get(k) in (None, "") else D(l[k])
        l = jc_line_calc(l, kind, kg)
        l["sl"] = l.get("sl") or i + 1
        c.execute(f"INSERT INTO job_card_lines(job_card_id,{','.join(JCL_COLS)},sort) VALUES(%s,{','.join(['%s'] * len(JCL_COLS))},%s)",
                  (jid, *[l.get(k) if l.get(k) != "" else None for k in JCL_COLS], i))
    # a coil cannot give more than it weighs (2% / 25 kg allowance for scale differences)
    for k in c.execute("SELECT k.coil_no, k.weight_mt*1000 w, coalesce(sum(" + USED_KG + "),0) used FROM coils k"
                       " JOIN job_card_lines l ON l.coil_id=k.id WHERE k.id IN (SELECT coil_id FROM job_card_lines WHERE job_card_id=%s"
                       " AND coil_id IS NOT NULL) GROUP BY k.id", (jid,)).fetchall():
        if D(k["used"]) > D(k["w"]) * Decimal("1.02") + 25:
            raise HTTPException(400, f"Coil {k['coil_no']} weighs {D(k['w']):,.0f} kg but its job cards would use {D(k['used']):,.0f} kg."
                                     " Check the coil number or the weights.")


JC_LIST = ("SELECT j.id,j.jc_no,j.jc_date,j.jc_time,j.kind,j.order_id,j.customer_id,coalesce(cu.name,j.customer_name) customer,"
           " j.dsr_name,j.status,j.source,o.so_no, ps.name section,"
           " (SELECT count(*) FROM job_card_lines l WHERE l.job_card_id=j.id) lines,"
           " (SELECT coalesce(sum(qty),0) FROM job_card_lines l WHERE l.job_card_id=j.id AND l.unit='SQM') sqm,"
           " (SELECT coalesce(sum(qty),0) FROM job_card_lines l WHERE l.job_card_id=j.id AND l.unit='KG') kg"
           " FROM job_cards j LEFT JOIN customers cu ON cu.id=j.customer_id LEFT JOIN orders o ON o.id=j.order_id"
           " LEFT JOIN purlin_sections ps ON ps.id=j.section_id WHERE TRUE")


@app.get("/api/jobcards")
def jobcards(status: str = "", kind: str = "", q: str = "", days: int = 30, source: str = "", order_id: int = 0,
             u=Depends(user), c=Depends(db)):
    sql, args = JC_LIST, []
    if order_id:
        sql += " AND j.order_id=%s"; args.append(order_id)
    if status:
        sql += " AND j.status=%s"; args.append(status)
    if kind:
        sql += " AND j.kind=%s"; args.append(kind)
    if source:
        sql += " AND j.source=%s"; args.append(source)
    if days:
        sql += " AND j.jc_date >= CURRENT_DATE - %s"; args.append(days)
    if q:
        sql += " AND (j.jc_no ILIKE %s OR coalesce(cu.name,j.customer_name) ILIKE %s OR o.so_no ILIKE %s)"; args += [f"%{q}%"] * 3
    return c.execute(sql + " ORDER BY j.jc_date DESC, j.id DESC LIMIT 500", args).fetchall()


@app.get("/api/jobcards/{rid}")
def jobcard(rid: int, u=Depends(user), c=Depends(db)):
    j = c.execute(JC_LIST + " AND j.id=%s", (rid,)).fetchone()
    if not j:
        raise HTTPException(404, "Job card not found")
    full = c.execute("SELECT prepared_by,checked_by,operator,remarks,section_id FROM job_cards WHERE id=%s", (rid,)).fetchone()
    j.update(full)
    j["lines"] = c.execute("SELECT l.*, k.coil_no FROM job_card_lines l LEFT JOIN coils k ON k.id=l.coil_id WHERE job_card_id=%s "
                           "ORDER BY sort, id", (rid,)).fetchall()
    j["files_list"] = list_files("job_card", rid, u, c)
    return j


def tally_lines_for_jc(it, start):
    """Job card lines for one Tally SO item: one line per cut length, qty in the SO unit."""
    cuts = it["cuts"] or []
    unit = {"sqm": "SQM", "mt": "KG", "kg": "KG", "nos": "NOS"}.get(it["uom"], (it["uom"] or "").upper())
    base = {"brand": (it["brand"] or it["description"] or "")[:60], "thickness": it["thickness"], "colour": it["colour"],
            "type": it["item_type"] or "", "order_item_id": it["id"], "length_mm": None, "mark": None}
    rows = cuts or [{"length_m": float(it["length_m"] or 0), "nos": float(it["pcs"] or it["qty"] or 0)}]
    tot_len = sum(Decimal(str(r.get("length_m") or 0)) * Decimal(str(r.get("nos") or 0)) for r in rows)
    out = []
    for k, r in enumerate(rows):
        lm, nos = Decimal(str(r.get("length_m") or 0)), Decimal(str(r.get("nos") or 0))
        inches = (lm / Decimal("0.0254") * 4).quantize(Decimal("1"), ROUND_HALF_UP) / 4   # nearest 1/4 inch
        ft, inch = int(inches // 12), (inches % 12)
        line = dict(base, sl=start + k, length_ft=ft or None, length_in=inch or None, nos=nos, unit=unit,
                    sheet_width=r.get("width"))
        if unit == "SQM" and r.get("width"):            # same area as Tally: width x length
            line["coil_sw"] = Decimal(str(r["width"]))   # qty = ft x 0.305 x width x nos
        elif unit == "KG" and tot_len > 0:              # SO tonnes shared over the cut lengths
            kg = D(it["qty"]) * (1000 if it["uom"] == "mt" else 1)
            line["qty"] = (kg * lm * nos / tot_len).quantize(Decimal("0.001"))
            line["qty_manual"] = True
            line["coil_sw"] = (kg / (tot_len / Decimal("0.3048") * Decimal("0.305"))).quantize(Decimal("0.001")) if tot_len else None
        elif unit == "SQM":
            line["qty"] = (D(it["qty"]) * lm * nos / tot_len).quantize(Decimal("0.001")) if tot_len else it["qty"]
            line["qty_manual"] = True
        out.append(line)
    return out


def order_lines_for_jc(c, oid, kind):
    out = []
    for i, it in enumerate(c.execute("SELECT oi.*, p.category, p.coil_sw FROM order_items oi LEFT JOIN products p ON p.id=oi.product_id "
                                      "WHERE oi.order_id=%s ORDER BY oi.sort", (oid,)).fetchall()):
        if it.get("cuts") is not None or it.get("needs_prod"):   # came from a Tally SO
            if it.get("needs_prod"):
                out += tally_lines_for_jc(it, len(out) + 1)
            continue
        unit = {"sqm": "SQM", "kg": "KG", "nos": "NOS"}.get(it["uom"], (it["uom"] or "").upper())
        out.append({"sl": i + 1, "brand": (it["description"] or "")[:60], "colour": it["colour"], "type": "", "sheet_width": None,
                    "length_ft": it["length_ft"], "length_in": it["length_in"], "coil_sw": it["coil_sw"] or None, "nos": it["pcs"],
                    "qty": it["qty"], "unit": unit, "order_item_id": it["id"], "length_mm": None, "mark": None})
    return out


def refresh_order_from_jobcards(c, oid):
    """Order status follows its job cards: none -> Approved, any open -> In Production,
    all Done and every production item covered -> Ready."""
    if not oid:
        return
    o = c.execute("SELECT status FROM orders WHERE id=%s", (oid,)).fetchone()
    if not o or o["status"] not in ("Approved", "In Production", "Ready"):
        return
    jc = c.execute("SELECT count(*) n, count(*) FILTER (WHERE status<>'Done') open FROM job_cards WHERE order_id=%s", (oid,)).fetchone()
    if jc["n"] == 0:
        st = "Approved"
    elif jc["open"]:
        st = "In Production"
    else:
        missing = c.execute("SELECT count(*) n FROM order_items oi WHERE oi.order_id=%s AND (coalesce(oi.needs_prod,FALSE) OR coalesce(oi.length_ft,0)>0) AND NOT EXISTS ("
                            "SELECT 1 FROM job_card_lines l JOIN job_cards j ON j.id=l.job_card_id WHERE j.order_id=%s AND l.order_item_id=oi.id)",
                            (oid, oid)).fetchone()["n"]
        st = "In Production" if missing else "Ready"
    c.execute("UPDATE orders SET status=%s WHERE id=%s", (st, oid))


@app.post("/api/jobcards")
@app.put("/api/jobcards/{rid}")
async def save_jobcard(request: Request, rid: int = None, u=Depends(user), c=Depends(db)):
    need(u, "production", "sales")
    b = await request.json()
    with c.transaction():
        if rid:
            cur = c.execute("SELECT kind, order_id FROM job_cards WHERE id=%s", (rid,)).fetchone()
            if not cur:
                raise HTTPException(404, "Job card not found")
            kind = cur["kind"]
            row = upsert(c, "job_cards", JC_F, b, rid) if clean(b, JC_F) else \
                c.execute("SELECT * FROM job_cards WHERE id=%s", (rid,)).fetchone()
        else:
            kind = b.get("kind") if b.get("kind") in ("sheet", "purlin") else "sheet"
            oid = int(b["order_id"]) if str(b.get("order_id") or "").isdigit() else None
            if oid:
                o = c.execute("SELECT status, customer_id FROM orders WHERE id=%s", (oid,)).fetchone()
                if not o or o["status"] in ("Pending Approval", "Rejected"):
                    raise HTTPException(400, "The sales order must be approved first")
                if o["status"] in ("Dispatched", "Closed"):
                    raise HTTPException(400, f"The sales order is already {o['status']} - no more job cards")
                b.setdefault("customer_id", o["customer_id"])
            if not (b.get("customer_id") or (b.get("customer_name") or "").strip()):
                raise HTTPException(400, "Choose a customer or type the customer name")
            b["jc_date"] = b.get("jc_date") or dt.datetime.now(IST).date().isoformat()
            b["jc_time"] = b.get("jc_time") or dt.datetime.now(IST).strftime("%H.%M")
            b.update(jc_no=jc_number(c, b["jc_date"]), kind=kind, order_id=oid, created_by=u["id"], source="app")
            b.setdefault("prepared_by", u["name"])
            row = upsert(c, "job_cards", JC_F + ["jc_no", "kind", "order_id", "created_by", "source"], b)
            if oid and not b.get("lines"):
                b["lines"] = order_lines_for_jc(c, oid, kind)
            if oid:
                c.execute("UPDATE orders SET status='In Production' WHERE id=%s AND status='Approved'", (oid,))
        if "lines" in b:
            write_jc_lines(c, row["id"], kind, b.get("section_id") or row.get("section_id"), b["lines"])
        st = c.execute("SELECT status, order_id FROM job_cards WHERE id=%s", (row["id"],)).fetchone()
        refresh_order_from_jobcards(c, st["order_id"])
    return jobcard(row["id"], u, c)


@app.delete("/api/jobcards/{rid}")
def delete_jobcard(rid: int, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    with c.transaction():
        j = c.execute("SELECT order_id FROM job_cards WHERE id=%s", (rid,)).fetchone()
        c.execute("DELETE FROM files WHERE owner_type='job_card' AND owner_id=%s", (rid,))
        c.execute("DELETE FROM job_cards WHERE id=%s", (rid,))
        if j:
            refresh_order_from_jobcards(c, j["order_id"])
    return {"ok": True}


@app.get("/api/orders/{rid}/coils")
def order_coils(rid: int, u=Depends(user), c=Depends(db)):
    """Coils used for this order (through its job cards) with their test-certificate files - for dispatch."""
    return c.execute("SELECT DISTINCT k.id, k.coil_no, k.tc_no, k.heat_no, k.colour, k.thickness, k.invoice_no,"
                     " (SELECT min(f.id) FROM files f WHERE f.owner_type='coil' AND f.owner_id=k.id) file_id"
                     " FROM job_cards j JOIN job_card_lines l ON l.job_card_id=j.id JOIN coils k ON k.id=l.coil_id"
                     " WHERE j.order_id=%s ORDER BY k.coil_no", (rid,)).fetchall()


@app.get("/api/production/analysis")
def production_analysis(year: int = 0, u=Depends(user), c=Depends(db)):
    y = year or today_ist().year
    rng = (dt.date(y, 1, 1), dt.date(y, 12, 31))
    base = " FROM job_card_lines l JOIN job_cards j ON j.id=l.job_card_id WHERE j.jc_date BETWEEN %s AND %s "
    q = lambda sql, *a: c.execute(sql, (*rng, *a)).fetchall()
    return {
        "year": y,
        "years": [r["y"] for r in c.execute("SELECT DISTINCT extract(year FROM jc_date)::int y FROM job_cards ORDER BY y DESC")],
        "summary": c.execute("SELECT count(DISTINCT j.id) cards, count(*) lines, coalesce(sum(CASE WHEN l.unit='SQM' THEN l.qty END),0) sqm,"
                             " coalesce(sum(CASE WHEN l.unit='KG' THEN l.qty END),0) kg, count(DISTINCT coalesce(j.customer_id::text,upper(j.customer_name))) customers"
                             + base, rng).fetchone(),
        "monthly": q("SELECT extract(month FROM j.jc_date)::int m, count(DISTINCT j.id) cards,"
                     " coalesce(sum(CASE WHEN l.unit='SQM' THEN l.qty END),0) sqm, coalesce(sum(CASE WHEN l.unit='KG' THEN l.qty END),0) kg"
                     + base + "GROUP BY 1 ORDER BY 1"),
        "colours": q("SELECT coalesce(nullif(l.colour,''),'-') k, sum(l.qty) v" + base + "AND l.unit='SQM' GROUP BY 1 ORDER BY 2 DESC LIMIT 12"),
        "thickness": q("SELECT coalesce(l.thickness::text,'-') k, sum(l.qty) v" + base + "AND l.unit='SQM' GROUP BY 1 ORDER BY 2 DESC LIMIT 10"),
        "types": q("SELECT coalesce(nullif(l.type,''),'-') k, count(*) n, sum(CASE WHEN l.unit='SQM' THEN l.qty ELSE 0 END) sqm,"
                   " sum(CASE WHEN l.unit='KG' THEN l.qty ELSE 0 END) kg" + base + "GROUP BY 1 ORDER BY 2 DESC LIMIT 15"),
        "brands": q("SELECT coalesce(nullif(l.brand,''),'-') k, count(*) n, sum(CASE WHEN l.unit='SQM' THEN l.qty ELSE 0 END) sqm,"
                    " sum(CASE WHEN l.unit='KG' THEN l.qty ELSE 0 END) kg" + base + "GROUP BY 1 ORDER BY 2 DESC LIMIT 15"),
        "customers": q("SELECT coalesce(cu.name,j.customer_name) k, count(DISTINCT j.id) cards, coalesce(sum(CASE WHEN l.unit='SQM' THEN l.qty END),0) sqm,"
                       " coalesce(sum(CASE WHEN l.unit='KG' THEN l.qty END),0) kg FROM job_card_lines l JOIN job_cards j ON j.id=l.job_card_id"
                       " LEFT JOIN customers cu ON cu.id=j.customer_id WHERE j.jc_date BETWEEN %s AND %s GROUP BY 1 ORDER BY 3 DESC LIMIT 15"),
    }


# ---------------- one-time data import (admin uploads crayon_import.json; the page sends it in chunks)
@app.get("/api/admin/import-status")
def import_status(u=Depends(user), c=Depends(db)):
    need(u, "admin")
    return {"log": c.execute("SELECT key,info,done_at FROM import_log ORDER BY done_at").fetchall(),
            "counts": {t: c.execute(f"SELECT count(*) n FROM {t}").fetchone()["n"] for t in
                       ("customers", "leads", "job_cards", "job_card_lines", "coils", "files", "list_items", "purlin_sections")}}


def _imp_customers(c, items, uid=None):
    n_new = 0
    for x in items:
        if c.execute("SELECT 1 FROM customers WHERE lower(name)=lower(%s)", (x["name"],)).fetchone():
            continue
        c.execute("INSERT INTO customers(name,contact_person,mobile,email,address,city,area,dsr_name,birthday,anniversary,"
                  "customer_type,programme,source) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (x["name"], x.get("contact_person") or None, x.get("mobile") or None, x.get("email") or None,
                   x.get("address") or None, x.get("city") or None, x.get("area") or None, x.get("dsr_name") or None,
                   x.get("birthday"), x.get("anniversary"), x.get("customer_type"), json.dumps(x.get("programme") or {}),
                   x.get("source")))
        n_new += 1
    return n_new


def _imp_leads(c, items, uid=None):
    n_new = 0
    for x in items:
        if c.execute("SELECT 1 FROM leads WHERE lower(company)=lower(%s) AND coalesce(mobile,'')=%s", (x["company"], x.get("mobile") or "")).fetchone():
            continue
        c.execute("INSERT INTO leads(lead_no,lead_date,company,contact_person,mobile,email,address,area,city,customer_type,source,"
                  "referred_by,priority,status,remarks,created_by) VALUES(%s,coalesce(%s::date,CURRENT_DATE),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (next_no(c, "LD"), x.get("lead_date"), x["company"], x.get("contact_person") or None, x.get("mobile") or None,
                   x.get("email") or None, x.get("address") or None, x.get("area") or None, x.get("city") or None,
                   x.get("customer_type"), x.get("source"), x.get("referred_by") or None, x.get("priority") or "Cold",
                   x.get("status") or "New", x.get("remarks") or None, uid))
        n_new += 1
    return n_new


def _imp_coils(c, items, uid=None):
    n_new = 0
    ids = {}
    for x in items:
        r = c.execute("INSERT INTO coils(coil_no,supplier,works,invoice_no,invoice_date,product,brand,thickness,width_mm,colour,grade,"
                      "coating_gsm,heat_no,tc_no,weight_mt,rate_pmt,truck_no,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                      "ON CONFLICT(coil_no) DO NOTHING RETURNING id",
                      (x["coil_no"], x.get("supplier"), x.get("works"), x.get("invoice_no"), x.get("invoice_date"), x.get("product"),
                       x.get("brand"), x.get("thickness"), x.get("width_mm"), x.get("colour"), x.get("grade"), x.get("coating_gsm"),
                       x.get("heat_no"), x.get("tc_no"), x["weight_mt"], x.get("rate_pmt"), x.get("truck_no"), uid)).fetchone()
        n_new += 1 if r else 0
        ids[x["coil_no"]] = r["id"] if r else c.execute("SELECT id FROM coils WHERE coil_no=%s", (x["coil_no"],)).fetchone()["id"]
    return n_new, ids


def _imp_petty(c, items):
    n_new = 0
    for x in items:
        r = c.execute("INSERT INTO petty_cash(entry_date,given_to,account_head,receipt,expense,remarks,source,import_key)"
                      " VALUES(%s,%s,%s,%s,%s,%s,'import',%s) ON CONFLICT(import_key) DO NOTHING",
                      (x["date"], x.get("given_to"), x.get("head"), x.get("receipt") or 0, x.get("expense") or 0, x.get("remarks"), x["key"]))
        n_new += r.rowcount
    return n_new


def _imp_products(c, items, deactivate=()):
    n_new = 0
    for x in items:
        r = c.execute("INSERT INTO products(code,name,category,uom,rate,gst_pct,coil_sw,hsn) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)"
                      " ON CONFLICT(code) DO NOTHING", (x["code"], x["name"], x["category"], x["uom"], x.get("rate") or 0,
                                                     x.get("gst_pct") or 18, x.get("coil_sw") or 0, x.get("hsn") or None))
        n_new += r.rowcount
    if deactivate:   # sample placeholders - hide them unless someone already set a rate
        c.execute("UPDATE products SET active=FALSE WHERE code = ANY(%s) AND coalesce(rate,0)=0", (list(deactivate),))
    return n_new


IMP_TABLES = {
    "jsw_purchases": ("jsw_purchases", ["plant", "product", "coil_no", "invoice_no", "invoice_date", "category", "qty_mt", "price_pmt",
                                        "coating", "thickness", "length_m", "colour", "hsn", "transporter", "vehicle_no"], "coil_no"),
    "jsw_credit_notes": ("jsw_credit_notes", ["fy", "scheme", "category", "qty_mt", "rate_pmt", "rate_note", "expected", "received",
                                              "received_on", "cn_refs", "remarks"], None),
    "jsw_prices": ("jsw_prices", ["title", "thickness", "width", "gsm", "landed", "mop", "gst", "delivered"], None),
    "jsw_pvs": ("jsw_pvs", ["month", "purchase_mt", "sheet_sales_mt", "purlin_sales_mt", "total_sales_mt"], "month"),
    "jobwork_coils": ("jobwork_coils", ["received_on", "dc_ref", "party", "vehicle_no", "description", "colour", "batch_no", "qty_mt",
                                        "meters", "despatch_date"], None),
}


def _imp_generic(c, section, items, fname):
    tbl, cols, key = IMP_TABLES[section]
    before = c.execute(f"SELECT count(*) n FROM {tbl}").fetchone()["n"]
    with c.cursor() as cur:
        if key:
            cur.executemany(f"INSERT INTO {tbl}({','.join(cols)}) VALUES({','.join(['%s'] * len(cols))}) ON CONFLICT({key}) DO NOTHING",
                            [[x.get(k) for k in cols] for x in items])
        else:
            cur.executemany(f"INSERT INTO {tbl}({','.join(cols)},import_key) VALUES({','.join(['%s'] * len(cols))},%s) "
                            "ON CONFLICT(import_key) DO NOTHING", [[x.get(k) for k in cols] + [f"{fname}:{i}"] for i, x in enumerate(items)])
    return c.execute(f"SELECT count(*) n FROM {tbl}").fetchone()["n"] - before


def _imp_lists(c, items):
    n_new = 0
    for lst, vals in items.items():
        for i, v in enumerate(vals):
            r = c.execute("INSERT INTO list_items(list,value,sort) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
                          (lst, str(v)[:80], i))
            n_new += r.rowcount
    return n_new


def _imp_cards(c, items):
    n_new = 0
    names = {r["k"]: r["id"] for r in c.execute("SELECT upper(name) k, id FROM customers")}
    nos = [x["no"] for x in items]
    exist = {r["jc_no"]: r for r in c.execute("SELECT jc_no, source, jc_date::text d, coalesce(customer_name,'') cn FROM job_cards"
                                               " WHERE jc_no = ANY(%s) OR jc_no LIKE ANY(%s)", (nos, [n + "-X%" for n in nos]))}
    lines = []
    for x in items:
        # same number already imported for the same day/customer -> skip (re-run safe);
        # number taken by a card made in the app -> keep the Excel card as "<no>-X", "-X2"...
        no, k, skip = x["no"], 1, False
        while no in exist:
            e = exist[no]
            if e["source"] == "import" and e["d"] == x["date"] and e["cn"] == (x.get("customer") or ""):
                skip = True
                break
            no = x["no"] + "-X" + (str(k) if k > 1 else "")
            k += 1
        if skip:
            continue
        jid = c.execute("INSERT INTO job_cards(jc_no,jc_date,jc_time,customer_id,customer_name,dsr_name,prepared_by,checked_by,operator,"
                        "status,source,kind) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'Done','import','sheet') RETURNING id",
                        (no, x["date"], x.get("time") or None, names.get((x.get("customer") or "").upper()),
                         x.get("customer") or None, x.get("dsr") or None, x.get("prepared") or None,
                         x.get("checked") or None, x.get("operator") or None)).fetchone()["id"]
        exist[no] = {"source": "import", "d": x["date"], "cn": x.get("customer") or ""}
        for i, l in enumerate(x["lines"]):
            lines.append((jid, *l, i))
        n_new += 1
    if lines:
        with c.cursor() as cur:
            cur.executemany("INSERT INTO job_card_lines(job_card_id,sl,brand,thickness,colour,type,sheet_width,length_ft,length_in,"
                            "coil_sw,nos,qty,unit,remarks,coil_in_wt,coil_out_wt,sort) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            [tuple(None if v == "" else v for v in r) for r in lines])
    return n_new


AUTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def auto_import(c):
    """Load bundled data files (api/data/*.json) once per database - runs on deploy, no manual upload."""
    try:
        files = sorted(f for f in os.listdir(AUTO_DIR) if f.endswith(".json"))
    except OSError:
        return
    for f in files:
        key = "auto:" + f
        if c.execute("SELECT 1 FROM import_log WHERE key=%s", (key,)).fetchone():
            continue
        try:
            with c.transaction():
                if not c.execute("SELECT pg_try_advisory_xact_lock(770011)").fetchone()["pg_try_advisory_xact_lock"]:
                    return
                if c.execute("SELECT 1 FROM import_log WHERE key=%s", (key,)).fetchone():
                    continue
                d = json.load(open(os.path.join(AUTO_DIR, f)))
                nl = _imp_lists(c, d.get("lists") or {})
                ncu = _imp_customers(c, d.get("customers") or [])
                nld = _imp_leads(c, d.get("leads") or [])
                nc = _imp_cards(c, d.get("cards") or [])
                nk, _ = _imp_coils(c, d.get("coils") or [])
                npc = _imp_petty(c, d.get("petty_cash") or [])
                npr = _imp_products(c, d.get("products") or [], d.get("deactivate_codes") or ())
                extra = {k: _imp_generic(c, k, d[k], f) for k in IMP_TABLES if d.get(k)}
                c.execute("DELETE FROM import_log WHERE key=%s", ("auto-error:" + f,))
                c.execute("INSERT INTO import_log(key,info) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                          (key, f"{ncu} customers, {nld} leads, {nc} job cards, {nk} coils, {npc} petty cash entries, {npr} products, {nl} list values added automatically"
                           + "".join(f", {v} {k.replace('_', ' ')}" for k, v in extra.items())))
        except Exception as e:
            print("auto import failed", f, e)
            try:
                c.execute("INSERT INTO import_log(key,info) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET info=EXCLUDED.info, done_at=now()",
                          ("auto-error:" + f, f"FAILED - will retry on next start: {e}"[:500]))
            except Exception:
                pass


@app.post("/api/admin/import/{section}")
async def import_section(section: str, request: Request, u=Depends(user), c=Depends(db)):
    need(u, "admin")
    b = await request.json()
    items, tag = b.get("items") or [], b.get("tag") or section
    n_new = 0
    with c.transaction():
        if section == "lists":
            n_new = _imp_lists(c, items)
        elif section == "sections":
            for s_ in items:
                r = c.execute("INSERT INTO purlin_sections(name,ptype,thickness,gsm,kg_per_m) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING",
                              (s_["name"], s_["ptype"], s_["thickness"], s_["gsm"], s_["kg_per_m"]))
                n_new += r.rowcount
        elif section == "customers":
            n_new = _imp_customers(c, items)
        elif section == "leads":
            n_new = _imp_leads(c, items, u["id"])
        elif section == "cards":
            n_new = _imp_cards(c, items)
        elif section == "docs":
            # each doc: {key,name,b64} plus the coils / job cards it belongs to
            for x in items:
                data = base64.b64decode(x["b64"])
                for owner_type, oid in x.get("owners", []):
                    if c.execute("SELECT 1 FROM files WHERE owner_type=%s AND owner_id=%s AND name=%s", (owner_type, oid, x["name"])).fetchone():
                        continue
                    fid = c.execute("INSERT INTO files(owner_type,owner_id,name,mime,size,data,uploaded_by) VALUES(%s,%s,%s,'application/pdf',%s,%s,%s) RETURNING id",
                                    (owner_type, oid, x["name"], len(data), data, u["id"])).fetchone()["id"]
                    if owner_type == "coil":
                        c.execute("UPDATE coils SET file_id=coalesce(file_id,%s) WHERE id=%s", (fid, oid))
                    n_new += 1
        elif section == "coils":
            n_new, ids = _imp_coils(c, items, u["id"])
            c.execute("INSERT INTO import_log(key,info) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET info=EXCLUDED.info, done_at=now()",
                      (f"{tag}", f"{n_new} new of {len(items)}"))
            return {"ok": True, "new": n_new, "ids": ids}
        elif section == "purlin_jobs":
            ids = []
            for x in items:
                sec = c.execute("SELECT id FROM purlin_sections WHERE name=%s", (x["section"],)).fetchone()
                key = f"purlin:{x['customer']}:{x['section']}"
                old = c.execute("SELECT info FROM import_log WHERE key=%s", (key,)).fetchone()
                if old:
                    ids.append(int(old["info"])); continue
                cid = c.execute("SELECT id FROM customers WHERE lower(name)=lower(%s)", (x["customer"],)).fetchone()
                no = jc_number(c, dt.datetime.now(IST).date())
                jid = c.execute("INSERT INTO job_cards(jc_no,jc_date,jc_time,kind,customer_id,customer_name,section_id,status,remarks,source,created_by) "
                                "VALUES(%s,CURRENT_DATE,%s,'purlin',%s,%s,%s,'Open',%s,'import',%s) RETURNING id",
                                (no, dt.datetime.now(IST).strftime("%H.%M"), cid and cid["id"], x["customer"], sec and sec["id"], x.get("remarks"), u["id"])).fetchone()["id"]
                write_jc_lines(c, jid, "purlin", sec and sec["id"],
                               [{"mark": m, "length_mm": L, "nos": n, "type": t, "qty": w, "qty_manual": True, "unit": "KG"} for m, L, n, t, w in x["lines"]])
                c.execute("INSERT INTO import_log(key,info) VALUES(%s,%s)", (key, str(jid)))
                ids.append(jid); n_new += 1
            return {"ok": True, "new": n_new, "ids": ids}
        else:
            raise HTTPException(400, "Unknown section")
        c.execute("INSERT INTO import_log(key,info) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET info=EXCLUDED.info, done_at=now()",
                  (tag, f"{n_new} new of {len(items)}"))
    return {"ok": True, "new": n_new}


@app.get("/print/jc/{rid}", response_class=HTMLResponse)
def print_jc(rid: int, u=Depends(user), c=Depends(db)):
    j = jobcard(rid, u, c)
    n = lambda v: "" if v in (None, "") else num(v)
    if j["kind"] == "purlin":
        head = "<tr><th>SL.NO</th><th>MARK</th><th>SECTION</th><th>TYPE</th><th class='r'>LENGTH (MM)</th><th class='r'>NOS</th><th class='r'>WEIGHT (KG)</th><th>REMARKS</th></tr>"
        rows = "".join(f"<tr><td>{E(l['sl'])}</td><td>{E(l['mark'])}</td><td>{E(j['section'])}</td><td>{E(l['type'])}</td><td class='r'>{n(l['length_mm'])}</td>"
                       f"<td class='r'>{n(l['nos'])}</td><td class='r'>{n(l['qty'])}</td><td>{E(l['remarks'])}</td></tr>" for l in j["lines"])
        tot = sum(D(l["qty"]) for l in j["lines"])
        rows += f"<tr><td colspan='5' class='r'><b>TOTAL</b></td><td class='r'><b>{n(sum(D(l['nos']) for l in j['lines']))}</b></td><td class='r'><b>{n(tot)}</b></td><td></td></tr>"
    else:
        head = ("<tr><th>SL.NO</th><th>BRAND</th><th>THICK</th><th>COLOUR</th><th>TYPE</th><th>SHEET WIDTH (M)</th><th>LENGTH FEET</th><th>INCHES</th>"
                "<th>LENGTH MTR</th><th>COIL S W</th><th>NOS</th><th>QTY</th><th>UNIT</th><th>REMARKS</th><th>COIL NO</th><th>COIL IN WT</th><th>COIL OUT WT</th></tr>")
        rows = "".join(f"<tr><td>{E(l['sl'])}</td><td>{E(l['brand'])}</td><td>{n(l['thickness'])}</td><td>{E(l['colour'])}</td><td>{E(l['type'])}</td>"
                       f"<td>{n(l['sheet_width'])}</td><td>{n(l['length_ft'])}</td><td>{n(l['length_in'])}</td><td>{'0.305' if l['length_ft'] else ''}</td>"
                       f"<td>{n(l['coil_sw'])}</td><td>{n(l['nos'])}</td><td>{n(l['qty'])}</td><td>{E(l['unit'])}</td><td>{E(l['remarks'])}</td>"
                       f"<td>{E(l['coil_no'])}</td><td>{n(l['coil_in_wt'])}</td><td>{n(l['coil_out_wt'])}</td></tr>" for l in j["lines"])
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{E(j['jc_no'])}</title>{PRINT_CSS}
<style>.jc td,.jc th{{border:1px solid #9aa4ad;padding:4px 5px;font-size:10.5px}} .jc th{{background:#e6edf2;color:#15181B}}
.jh{{display:flex;justify-content:space-between;font-weight:bold;margin:10px 0 6px;font-size:13px}} .sg{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:40px;text-align:center;font-weight:bold}}
@page{{size:A4 landscape;margin:10mm}} .page{{max-width:1120px}}</style></head><body>
<div class='noprint'><button onclick='print()'>Print / Save as PDF</button></div><div class='page'>
<div class='hd'><img src='/logo.png' alt='Crayon'><div class='co'><b>{'PURLIN ' if j['kind']=='purlin' else ''}PRODUCTION JOB CARD</b></div></div>
<div class='jh'><span>{E(j['jc_no'])}</span><span>TIME : {E(j['jc_time'])}</span><span>CUSTOMER NAME : {E(j['customer'])}</span>{('<span>SO : '+E(j['so_no'])+'</span>') if j['so_no'] else ''}</div>
<table class='jc'>{head}{rows}</table>
{('<p><b>Remarks:</b> '+E(j['remarks'])+'</p>') if j['remarks'] else ''}
<p><b>DSR'S NAME :</b> {E(j['dsr_name'])}</p>
<div class='sg'><div>PREPARED BY<br><br>{E(j['prepared_by'])}</div><div>CHECKED BY<br><br>{E(j['checked_by'])}</div><div>OPERATOR<br><br>{E(j['operator'])}</div></div>
<div class='bar'></div></div></body></html>"""


@app.get("/api/health")
def health():
    return {"ok": True, "build": BUILD}


@app.exception_handler(HTTPException)
async def http_err(request: Request, exc: HTTPException):
    if request.url.path.startswith("/print/") and exc.status_code == 401:
        return Response(status_code=302, headers={"Location": "/"})
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


# local dev: serve /public as static
if not os.environ.get("VERCEL"):
    from fastapi.staticfiles import StaticFiles
    pub = Path(__file__).resolve().parent.parent / "public"
    if pub.exists():
        app.mount("/", StaticFiles(directory=str(pub), html=True), name="static")
