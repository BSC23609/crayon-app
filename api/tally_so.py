"""Read a Tally sales order / proforma invoice / job work PDF (Crayon print format) into a dict.

The PDFs are Tally prints ("Microsoft: Print To PDF") with a text layer, so pypdf's layout
extraction gives the same columns as the printed page.
"""
import io
import re

UNITS = r"SQM|SQ\.?M|MT|M\.?TON|TON|NOS|NO|KGS|KG|RMT|RFT|MTR|MTRS|SET|SETS|PCS|PC|BOX|BOXES|PKT|PKTS|EA|LTR|ROLL|FT|LOT"
NUM = r"-?[\d,]+(?:\.\d+)?"
ITEM_RE = re.compile(
    rf"^\s{{0,4}}(\d{{1,3}})\s+(.+?)\s{{2,}}(?:(\d{{4,8}})\s+)?(?:[\d.]+\s+)?({NUM})\s*({UNITS})\s+({NUM})\s+({UNITS})\s+({NUM})\s*$",
    re.I)
CHARGE_RE = re.compile(rf"^\s*(?:Less\s*:\s*)?([A-Z][A-Z .&/%()-]+?)\s{{2,}}(\(-\)\s*)?({NUM})\s*$")
UNIT_MAP = {"SQM": "sqm", "SQ.M": "sqm", "SQM.": "sqm", "MT": "mt", "M.TON": "mt", "MTON": "mt", "TON": "mt",
            "NOS": "nos", "NO": "nos", "PCS": "nos", "PC": "nos", "EA": "nos", "KGS": "kg", "KG": "kg",
            "RMT": "rmt", "MTR": "rmt", "MTRS": "rmt", "RFT": "rft", "FT": "rft", "SET": "set", "SETS": "set",
            "BOX": "box", "BOXES": "box", "PKT": "box", "PKTS": "box", "LTR": "ltr", "ROLL": "roll", "LOT": "lot"}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def num(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("₹", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def pdf_text(data: bytes):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    return [p.extract_text(extraction_mode="layout") or "" for p in r.pages]


def _date(s):
    m = re.match(r"(\d{1,2})-([A-Za-z]{3})-(\d{2,4})", s or "")
    if not m:
        return None
    y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    return f"{y:04d}-{MONTHS[m[2].lower()]:02d}-{int(m[1]):02d}"


def _party(lines, label):
    """Name / address / GSTIN / state of the block that starts with `label`."""
    for i, l in enumerate(lines):
        if l.strip().startswith(label):
            out = {"name": "", "address": [], "gstin": None, "state": None}
            for l2 in lines[i + 1:i + 12]:
                left = re.split(r"\s{3,}", l2.strip())[0].strip()
                if not left:
                    continue
                if left.startswith(("Buyer", "IRN", "Sl ", "Ack")):
                    break
                g = re.search(r"GSTIN/UIN\s*:\s*([0-9A-Z]{15})", l2)
                if g:
                    out["gstin"] = g[1]
                    continue
                s = re.search(r"State Name\s*:\s*([A-Za-z &]+?)\s*,\s*Code", l2)
                if s:
                    out["state"] = s[1].strip()
                    break
                if not out["name"]:
                    out["name"] = left
                else:
                    out["address"].append(left)
            out["address"] = ", ".join(a.strip(" ,") for a in out["address"] if a.strip(" ,"))
            return out
    return None


SPEC_RE = re.compile(r"\bJSW\s+(\d\.\d{1,3})\s+(AZ\s?\d+|Z\s?\d+)?\s*(.*)$", re.I)
CUT_RE = re.compile(r"^([\d.]+)\s*(FEET|FT|INCHES|INCH|MTR|MM)\b(?:\s*\+\s*([\d.]+)\s*(FEET|FT|INCHES|INCH))?\s*=\s*([\d.]+)\s*NOS?\b", re.I)
PIECE_RE = re.compile(r"^([A-Z][A-Z .]+?)\s*=\s*([\d.]+)\s*NOS?\b", re.I)
LEN_RE = re.compile(r"LENGTH\s*[-:]\s*([\d.]+)\s*(FEET|FT|MTR|M|MM|INCHES)\b", re.I)


def _to_m(v, unit):
    u = unit.upper()
    return v * 0.3048 if u in ("FEET", "FT") else v * 0.0254 if u.startswith("INCH") else v / 1000 if u == "MM" else v


def _details(item, lines):
    cuts, notes, in_table = [], [], False
    for raw in lines:
        l = raw.strip()
        if not l:
            continue
        if re.match(r"Width\s+Mtr", l, re.I):
            in_table = True
            continue
        nums = re.findall(r"\d+(?:\.\d+)?", l)
        if in_table and re.fullmatch(r"[\d.\s]+", l) and len(nums) >= 4:
            w, m, sheets, area = float(nums[0]), float(nums[1]), float(nums[-2]), float(nums[-1])
            cuts.append({"width": w, "length_m": m, "nos": sheets, "area": area})
            continue
        in_table = False
        sp = SPEC_RE.search(l)
        if sp and not item.get("thickness"):
            item["thickness"] = float(sp[1])
            item["coating"] = (sp[2] or "").replace(" ", "").upper() or None
            rest = sp[3].strip()
            if "/" in rest:
                col, typ = rest.split("/", 1)
                item["colour"], item["type"] = col.strip().upper() or None, typ.strip().upper() or None
            else:
                item["colour"] = rest.upper() or None
            continue
        c = CUT_RE.match(l)
        if c:
            m = _to_m(float(c[1]), c[2]) + (_to_m(float(c[3]), c[4]) if c[3] else 0)
            cuts.append({"length_m": round(m, 4), "nos": float(c[5]), "text": l})
            continue
        p = PIECE_RE.match(l)
        if p and not re.search(r"FEET|INCH|MTR", p[1], re.I):
            item["type"] = item.get("type") or p[1].strip().upper()
            item["pcs"] = float(p[2])
            continue
        ln = LEN_RE.search(l)
        if ln:
            item["length_m"] = round(_to_m(float(ln[1]), ln[2]), 4)
        if re.fullmatch(r"(PROFILE|CRIMP|PLAIN|PLAIN SHEET|CORRUGATED)", l, re.I) and not item.get("type"):
            item["type"] = l.upper()
            continue
        notes.append(l)
    if not item.get("thickness"):
        d = re.search(r"(\d\.\d{2})\s*(AZ\s?\d+|Z\s?\d+)?\s+([A-Z]{2,})?", item["description"])
        if d:
            item["thickness"] = float(d[1])
            item["coating"] = (d[2] or "").replace(" ", "") or None
            item["colour"] = item.get("colour") or (d[3] if d[3] and d[3] not in ("SHEETS", "SHEET") else None)
    if not item.get("type"):
        for n in notes:
            t = re.match(r"^([A-Z][A-Z ]{2,}?)\s*/\s*\S", n)
            if t:
                item["type"] = t[1].strip()
                break
    b = re.search(r"\bJSW\s+([A-Z+]+(?:\s?\+)?)", item["description"])
    item["brand"] = (b[1].replace(" ", "") if b and b[1] not in ("L", "RIDGE") else None) or \
        ("TATA" if "TATA" in item["description"] else None)
    if any("area" in c for c in cuts):   # the Width/Mtr table is the full cut list; text lines repeat it
        notes += [c["text"] for c in cuts if "area" not in c]
        cuts = [c for c in cuts if "area" in c]
    item["cuts"] = cuts
    item["notes"] = "\n".join(notes)
    if cuts and not item.get("pcs"):
        item["pcs"] = sum(c["nos"] for c in cuts)
    if not item.get("pcs") and item.get("uom") in ("nos", "set"):
        item["pcs"] = item["qty"]
    # goes to the job card when it is cut / formed from coil (has a cut list, a thickness, or a length)
    item["needs_prod"] = bool(cuts or item.get("thickness") or item.get("length_m"))
    return item


def parse(data: bytes):
    pages = pdf_text(data)
    if not any(p.strip() for p in pages):
        raise ValueError("This PDF has no text (scanned image). Print the sales order from Tally as PDF again.")
    first = pages[0].splitlines()
    head = next((l.strip() for l in first if l.strip()), "")
    doc_type = ("Job Work" if "JOB WORK" in head.upper() else "Proforma Invoice" if "PROFORMA" in head.upper()
                else "Sales Order" if "SALES ORDER" in head.upper() else head.title()[:40])
    txt = "\n".join(pages)
    so = re.search(r"\b((?:SO|JW|PI|CRS)[A-Z]*/\d+/\d{2}-\d{2})\b", txt)
    if not so:
        raise ValueError("Could not find the voucher number (SO/xxxx/yy-yy) in this PDF")
    line = next(l for l in first if so[1] in l)
    dt = re.search(r"\d{1,2}-[A-Za-z]{3}-\d{2,4}", line)
    out = {"doc_type": doc_type, "so_no": so[1], "so_date": _date(dt[0]) if dt else None,
           "buyer": _party(first, "Buyer (Bill to)"), "consignee": _party(first, "Consignee (Ship to)"),
           "items": [], "charges": [], "total": None, "warnings": []}
    # item region of every page: after the "No." header line, up to "continued ..." / totals
    body = []
    for p in pages:
        ls = p.splitlines()
        start = next((i for i, l in enumerate(ls) if re.match(r"^\s*No\.\s*$", l)), None)
        if start is None:
            continue
        for l in ls[start + 1:]:
            if re.search(r"continued \.\.\.|Amount Chargeable|This is a Computer Generated", l):
                break
            body.append(l)
    cur, sub = None, []
    for l in body:
        m = ITEM_RE.match(l)
        if m:
            if cur:
                out["items"].append(_details(cur, sub))
            cur = {"sl": int(m[1]), "description": re.sub(r"\s+", " ", m[2]).strip(), "hsn": m[3],
                   "qty": num(m[4]), "uom": UNIT_MAP.get(m[5].upper().rstrip("."), m[5].lower()),
                   "rate": num(m[6]), "amount": num(m[8])}
            sub = []
            continue
        t = re.search(rf"Total\s+.*?₹\s*({NUM})", l)
        if t:
            out["total"] = num(t[1])
            continue
        ch = CHARGE_RE.match(l)
        if ch and len(l) - len(l.lstrip()) > 8:
            name = ch[1].strip()
            if name.upper() not in ("PROFILE", "CRIMP"):
                v = num(ch[3]) * (-1 if ch[2] else 1)
                out["charges"].append({"name": name, "amount": v})
                if cur:
                    out["items"].append(_details(cur, sub))
                    cur, sub = None, []
                continue
        if re.fullmatch(rf"\s*{NUM}\s*", l) and len(l) - len(l.lstrip()) > 60:
            if cur:
                out["items"].append(_details(cur, sub))
                cur, sub = None, []
            out["subtotal"] = num(l)
            continue
        if cur is not None:
            sub.append(l)
    if cur:
        out["items"].append(_details(cur, sub))
    if out["total"] is None:
        t = re.search(rf"Total\s+.*?₹\s*({NUM})", txt)
        out["total"] = num(t[1]) if t else None
    tm = re.search(r"TERMS & CONDITIONS\s*\n(.*?)(?:\n\s*Declaration|\Z)", txt, re.S)
    if tm:
        out["terms"] = "\n".join(re.split(r"\s{3,}", l.strip())[0] for l in tm[1].splitlines() if l.strip())[:2000]
    # checks
    if not out["items"]:
        out["warnings"].append("No items found")
    items_sum = round(sum(i["amount"] or 0 for i in out["items"]), 2)
    if out["total"] is not None:
        calc = round(items_sum + sum(c["amount"] for c in out["charges"]), 2)
        if abs(calc - out["total"]) > 1.5:
            out["warnings"].append(f"Items + charges = {calc:,.2f} but the PDF total is {out['total']:,.2f}")
    for i in out["items"]:
        if i["qty"] and i["rate"] and i["amount"] and abs(i["qty"] * i["rate"] - i["amount"]) > max(2, i["amount"] * 0.005):
            out["warnings"].append(f"Item {i['sl']}: qty x rate does not match the amount")
        ar = sum(c.get("area") or 0 for c in i["cuts"])
        if ar and i["uom"] == "sqm" and abs(ar - i["qty"]) > 0.05:
            out["warnings"].append(f"Item {i['sl']}: cut list area {ar:.3f} differs from qty {i['qty']}")
    out["subtotal"] = out.get("subtotal") or items_sum
    out["tax"] = round(sum(c["amount"] for c in out["charges"] if re.search(r"GST", c["name"], re.I)), 2)
    return out
