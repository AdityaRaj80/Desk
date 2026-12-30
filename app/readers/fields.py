"""Finds the invoice values among the phrases by their labels. No AI, no vendor templates.

It knows how invoices are usually labelled ("Invoice No", "Amount due", "Rate"). When a layout is too unusual,
`problems` says what is missing or doesn't add up, and the caller moves on to AI.
"""
import re
from datetime import date
from decimal import Decimal as D
from decimal import InvalidOperation

from rapidfuzz import fuzz

from .. import config

MONEY = r"[-(]?\s?(?:USD|EUR|GBP|[$€£])\s*-?\d[\d,]*(?:\.\s?\d{1,2})?\)?|-?\d{1,3}(?:,\s?\d{3})+(?:\.\d{2})?|-?\d+\.\d{2}"
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DATE = rf"\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}\s*{MONTH}\.?,?\s*\d{{4}}|{MONTH}\.?\s*\d{{1,2}},?\s*\d{{4}}|\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{2,4}}"
CODE = r"[A-Z]{1,6}[\s/-]?\d[\dA-Z/-]*|\d{3,}[\dA-Z/-]*"

LABELS = {
    "number": ([r"(?:tax )?invoice\s*(?:(?:no|num|number|id|ref)\b\.?|#)", r"inv\.?\s*(?:no\b|#)\.?", r"bill\s*(?:no|number)\.?",
                r"(?:tax )?invoice$"], CODE),
    "date": ([r"(?:invoice|issue|issued|bill)\s*date", r"date of issue", r"dated?\b"], DATE),
    "due": ([r"(?:payment )?due(?: date)?\b", r"pay by"], DATE),
    "po": ([r"purchase\s*order(?:\s*(?:no|number|#))?\.?", r"p\.?\s?o\.?\s*(?:no|number|num|#|ref)\.?", r"(?:your )?order(?:\s*(?:no|number|ref|#))?\.?$",
            r"p\.?o\.?(?=\s*[:#-]|$)"], r"P\.?O\.?[\s#-]*\d{2,}[\dA-Z-]*|\d{3,}"),
    "delivery": ([r"delivery\s*(?:note|ref|no|number)?(?:\s*(?:no|number))?\.?$", r"delivery\s*(?:note|ref|no|number)\.?", r"packing slip"], CODE),
    "period": ([r"(?:service|billing)?\s*period", r"for services? in"], rf"{MONTH}\s*\d{{4}}"),
    "subtotal": ([r"sub\s*-?\s*total", r"net(?:\s*(?:amount|total))?$", r"total before tax", r"taxable (?:amount|value)"], MONEY),
    "tax": ([r"(?:sales\s*)?tax(?:\s*@?\s*\(?\s*[\d.]+\s*%\s*\)?)?$", r"(?:vat|gst)\b.*$"], MONEY),
    "total": ([r"(?:total\s*)?amount\s*(?:due|payable|to pay)", r"(?:net\s*)?payable$", r"balance\s*due", r"grand\s*total", r"(?:invoice\s*)?total\s*(?:due|payable|\(?(?:usd|eur|gbp)\)?)",
               r"total$"], MONEY),
    "account": ([r"(?:pay to\s*)?(?:bank\s*)?(?:account|a/c)\s*(?:no|number|#)?\.?", r"iban"], r"[A-Z]{0,2}\d[\d\s-]{5,}\d|[•*xX]{2,}\s?\d{3,}"),
    "buyer": ([r"bill(?:ed)?\s*to", r"invoice\s*to", r"customer$", r"client$", r"sold\s*to", r"to$", r"to(?=\s*:)", r"m/s\.?"], r"[A-Za-z].{2,60}"),
}
MUST_HAVE = ("vendor", "number", "date", "total")
HEADERS = {
    "sku": r"^(?:sku|item code|code|part(?: no)?)$",
    "item": r"^(?:description|item|items|details|product|service|particular)s?$",
    "qty": r"^(?:qty|quantity|units|hours|pcs|nos)\.?$",
    "serial": r"^(?:s[lrn]?\.?\s*(?:no\.?)?|#|no\.?)$",
    "price": r"^(?:unit\s*price|unit\s*cost|price|rate|price each|each)$",
    "amount": r"^(?:amount|amt\.?|line\s*total|total|value)(?:\s*\(?(?:usd|eur|gbp)\)?)?$",
}


def printable(text):
    """Without the few characters that can't be stored: a zero byte, or half of an emoji."""
    return str(text).encode("utf-8", "ignore").decode().replace("\x00", "")


def clean(text):
    return re.sub(r"\s+", " ", printable(text or "")).strip(" :\t")


def number(text):
    """'$1,650.00' -> Decimal('1650.00'), or None."""
    text = str(text or "")
    found = re.sub(r"[^\d.]", "", text)
    try:
        value = D(found) if found and len(found) < 24 else None         # no bill is that long, and sums on it would fail
        return -value if value and re.search(r"-\s*[$€£]?\s*\d|^\s*\(.*\)\s*$", text) else value
    except InvalidOperation:
        return None


def iso_date(text):
    """A printed date -> '2026-12-01', or None. 12/15/2026 is read the US way."""
    t = clean(text).lower()
    try:
        if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
            return date(*map(int, m.groups())).isoformat()
        if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})", t):
            a, b, y = map(int, m.groups())
            y += 2000 if y < 100 else 0
            return (date(y, a, b) if a <= 12 else date(y, b, a)).isoformat()
        if m := re.fullmatch(rf"(\d{{1,2}})\s*({MONTH})\.?,?\s*(\d{{4}})", t):
            return date(int(m[3]), MONTHS.index(m[2][:3]) + 1, int(m[1])).isoformat()
        if m := re.fullmatch(rf"({MONTH})\.?\s*(\d{{1,2}}),?\s*(\d{{4}})", t):
            return date(int(m[3]), MONTHS.index(m[1][:3]) + 1, int(m[2])).isoformat()
    except ValueError:
        pass
    return None


def _row(p):
    return p.get("row", (p["y0"] + p["y1"]) / 2)


def _box(*phrases):
    return [round(f(p[k] for p in phrases), 4) for f, k in ((min, "x0"), (min, "y0"), (max, "x1"), (max, "y1"))]


def _part(p, start, end):
    """The box of part of a phrase, by letter position."""
    size = max(len(p["t"]), 1)
    width = p["x1"] - p["x0"]
    return [round(p["x0"] + width * start / size, 4), round(p["y0"], 4), round(p["x0"] + width * end / size, 4), round(p["y1"], 4)]


def _is_label(p):
    t = clean(p["t"]).lower()
    return any(re.fullmatch(rf"(?:{label})", t, re.I) for labels, _ in LABELS.values() for label in labels)


def _field(p, value, box=None, source="text"):
    return {"value": clean(value), "text": p["t"], "page": p["page"], "box": box or _box(p),
            "sure": p["conf"] >= .85, "source": source}


def _find(phrases, labels, pattern, source, free_text=False):
    for label in labels:
        for p in phrases:
            m = re.match(rf"\s*(?:{label})", p["t"], re.I)
            if not m:
                continue
            rest = p["t"][m.end():]
            if v := re.search(pattern, rest, re.I):                         # "Invoice No: MC-1121"
                lead = rest[:v.start()].strip(" :#.-")
                if not lead:
                    return _field(p, v[0], _part(p, m.end() + v.start(), m.end() + v.end()), source)
            if clean(rest).strip("#.-"):
                continue
            tall = p["y1"] - p["y0"]
            near = [q for q in phrases if q is not p and q["page"] == p["page"] and not _is_label(q)]
            right = [q for q in near if abs(_row(q) - _row(p)) < max(tall, q["y1"] - q["y0"]) * .6 and q["x0"] >= p["x1"] - .01]
            below = [q for q in near if 0 < _row(q) - _row(p) < tall * 4.5
                     and (abs(q["x0"] - p["x0"]) < .03 or abs(q["x1"] - p["x1"]) < .03)]
            for q in sorted(right, key=lambda q: q["x0"])[:1] + sorted(below, key=_row)[:1]:
                v = re.search(pattern, q["t"], re.I)
                if v and (free_text or v.start() == 0 or pattern == MONEY):
                    return _field(q, v[0], _part(q, v.start(), v.end()), source)
    return None


def column(p):
    return next((name for name, pattern in HEADERS.items() if re.match(pattern, clean(p["t"]), re.I)), None)


def _header(phrases):
    """The table's header row, as {column: phrase}. The best one if there are several."""
    best = {}
    for p in phrases:
        if column(p) in ("qty", "amount"):
            row = [q for q in phrases if q["page"] == p["page"] and abs(_row(q) - _row(p)) < .012]
            names = {}
            for q in sorted(row, key=lambda q: q["x0"]):
                if (name := column(q)) and (name not in names or name == "amount"):
                    names[name] = q
            if len(names) > len(best) and {"qty", "amount"} <= set(names):
                best = names
    return best


def _lines(phrases, source):
    """The table: from its header row, read down until the totals."""
    best = _header(phrases)
    if not best:
        return []
    head = best["qty"]
    stop = min((_row(p) for p in phrases if p["page"] == head["page"] and _row(p) > _row(head) + .005 and any(
        re.match(rf"\s*(?:{l})", p["t"], re.I) for f in ("subtotal", "tax", "total") for l in LABELS[f][0])
        and p["x0"] > best.get("item", head)["x0"]), default=1.0)
    body = sorted((p for p in phrases if p["page"] == head["page"] and _row(head) + .004 < _row(p) < stop - .002), key=_row)
    rows, previous = [], None
    for p in body:
        if previous is None or _row(p) - previous > max(.006, (p["y1"] - p["y0"]) * .5):
            rows.append([])
        rows[-1].append(p)
        previous = _row(p)
    found = []
    for row in rows:
        cells = {}
        for p in sorted(row, key=lambda p: p["x0"]):
            numeric = re.fullmatch(rf"(?:{MONEY}|\d+(?:\.\d+)?(?:\s*[A-Za-z]{{1,8}})?)", p["t"].strip())
            options = [n for n in best if n in (("serial", "qty", "price", "amount") if numeric else ("sku", "item"))] or ["item"]
            def gap(n):
                h = best.get(n, head)
                return min(abs(p["x0"] - h["x0"]), abs(p["x1"] - h["x1"]), abs(p["x0"] + p["x1"] - h["x0"] - h["x1"]) / 2)
            name = min(options, key=gap)
            cells[name] = dict(p, t=cells[name]["t"] + " " + p["t"], x0=cells[name]["x0"]) if name in cells else p
        if "qty" in cells and "amount" in cells and ("item" in cells or "sku" in cells):
            qty, price, amount = (number(cells[k]["t"].split()[0] if k == "qty" else cells[k]["t"]) if k in cells else None
                                  for k in ("qty", "price", "amount"))
            clear = qty is not None and amount is not None          # such as two numbers in one cell: kept, but marked as unclear
            if price is None and qty and amount is not None:
                price = (amount / qty).quantize(D("0.01"))
            found.append({"item": clean(cells["item"]["t"]) if "item" in cells else "", "sku": clean(cells["sku"]["t"]) if "sku" in cells else "",
                          "qty": str(qty or 0), "price": str(price or 0), "amount": str(amount or 0), "page": head["page"], "box": _box(*row),
                          "boxes": {k: _box(c) for k, c in cells.items()}, "sure": clear and all(c["conf"] >= .85 for c in cells.values()), "source": source})
        elif found and set(cells) <= {"item", "sku"}:                     # a second row of text under the item
            extra = clean(" ".join(c["t"] for c in cells.values()))
            if re.fullmatch(r"[A-Z]{2,}[A-Z0-9]*-[A-Z0-9-]+", extra) and not found[-1]["sku"]:
                found[-1]["sku"] = extra
            else:
                found[-1]["item"] = clean(found[-1]["item"] + " " + extra)
    return found


def _vendor(phrases, source):
    """The largest text near the top of page one that isn't a label or the word 'invoice'."""
    first_page = min((p["page"] for p in phrases), default=1)         # a bill can start on page 3 of a packet
    top = [p for p in phrases if p["page"] == first_page and p["y0"] < .3 and re.search(r"[A-Za-z]{3}", p["t"])
           and not re.match(r"\s*(?:tax\s*)?(?:invoice|bill|statement|credit\s*(?:note|memo)|delivery\s*note)\b", p["t"], re.I) and not _is_label(p)
           and not re.search(DATE, p["t"], re.I)]
    if not top:
        return None
    tallest = max(p["y1"] - p["y0"] for p in top)
    first = min((p for p in top if p["y1"] - p["y0"] >= tallest * .82), key=lambda p: (p["y0"], p["x0"]))
    return _field(first, re.sub(r"^\W*[A-Z]\s(?=[A-Z][a-z])", "", first["t"]), None, source)   # drops a one-letter logo


def extract(phrases, source):
    """phrases -> {"fields": {...}, "lines": [...], "top": [...]}"""
    fields, header = {}, list(_header(phrases).values())
    outside = [p for p in phrases if not any(p is h for h in header)]       # a column called "Total" is not the total
    for name, (labels, pattern) in LABELS.items():
        if found := _find(outside, labels, pattern, source, free_text=name == "buyer"):
            fields[name] = found
    if vendor := _vendor(phrases, source):
        fields["vendor"] = vendor
    for p in phrases:
        if m := re.search(rf"(?:replaces|corrects|supersedes)\s+(?:invoice\s+)?({CODE})", p["t"], re.I):
            fields["replaces"] = _field(p, m[1], _part(p, m.start(1), m.end(1)), source)
    everything = " ".join(p["t"] for p in phrases)
    code = next((c for c in ("USD", "EUR", "GBP") if re.search(rf"\b{c}\b", everything)), None) \
        or next((c for s, c in (("€", "EUR"), ("£", "GBP"), ("$", "USD")) if s in everything), None)
    if code:
        fields["currency"] = {"value": code, "text": code, "page": 1, "box": None, "sure": True, "source": source}
    return normalise({"fields": fields, "lines": _lines(phrases, source),
                      "top": [p["t"] for p in phrases if p["page"] == min(q["page"] for q in phrases) and p["y0"] < .35][:25]})


def normalise(reading):
    """One way of writing each value, whoever read it."""
    f = reading["fields"]
    for name in ("subtotal", "tax", "total"):
        if name in f:
            value = number(f[name]["value"])
            if value is None:
                del f[name]
            else:
                f[name]["value"] = str(value)
    for name in ("date", "due"):
        if name in f:
            value = iso_date(f[name]["value"])
            if value:
                f[name]["value"] = value
            else:
                del f[name]
    for name in ("number", "po", "delivery", "replaces"):
        if name in f:
            f[name]["value"] = f[name]["value"].upper()
    if "po" in f and re.fullmatch(r"\d+", f["po"]["value"]):
        f["po"]["value"] = "PO-" + f["po"]["value"]
    if "period" in f and (m := re.match(rf"({MONTH})\s*(\d{{4}})", f["period"]["value"], re.I)):
        f["period"]["value"] = f"{date(2000, MONTHS.index(m[1][:3].lower()) + 1, 1):%B} {m[2]}"
    return reading


KINDS = {"credit note": r"credit\s*(?:note|memo)", "pro forma": r"pro[\s-]?forma", "quotation": r"quotation|quote|estimate", "statement": r"statement(?: of account)?"}


def title_kind(phrases):
    """What kind of document a page calls itself, or None for a bill or a plain page."""
    if not phrases:
        return None
    titles = [p for p in phrases if p["y0"] < .35 and len(p["t"].split()) <= 4]
    tall = lambda p: p["y1"] - p["y0"]  # noqa: E731
    named = [(tall(p), -p["y0"], k) for k, words in KINDS.items() for p in titles if re.match(rf"(?:tax\s*)?(?:{words})\b", clean(p["t"]), re.I)]
    bill = max((tall(p) for p in titles if re.fullmatch(r"(?:tax\s+|sales\s+)?invoice", clean(p["t"]), re.I)), default=0)
    if named and max(named)[0] * 1.15 >= bill:          # the largest title says what the page is, not a word in small print
        return max(named)[2]
    slip = [p for p in titles if re.fullmatch(r"(?:goods\s+)?delivery\s+note|packing\s+(?:slip|list)|proof\s+of\s+delivery", clean(p["t"]), re.I)]
    asks = any(re.search(r"\binvoice\b|\bbill\s*(?:no|to)\b|amount due|\btotal\b|payable", p["t"], re.I) for p in phrases)
    priced = any(re.search(MONEY, p["t"], re.I) for p in phrases)          # a page that asks for money is a bill, whatever its labels say
    return "delivery note" if slip and not (asks and priced) and (not asks or max(tall(p) for p in slip) >= .022) else None


def _printed_rows(phrases):
    rows = []
    for p in sorted(phrases, key=lambda p: (p["page"], _row(p), p["x0"])):
        if rows and rows[-1][0]["page"] == p["page"] and abs(_row(p) - _row(rows[-1][0])) < .008:
            rows[-1].append(p)
        else:
            rows.append([p])
    return [sorted(r, key=lambda p: p["x0"]) for r in rows]


def statement(phrases):
    """The lines of a vendor's statement: [{type, number, date, amount, page, box}] and the closing balance."""
    lines, closing = [], None
    for row in _printed_rows(phrases):
        text = "  ".join(p["t"] for p in row)
        amounts = re.findall(MONEY, text, re.I)
        if not amounts:
            continue
        if re.search(r"balance\s*(?:due|forward|brought)|closing|total|amount\s*(?:due|outstanding)", text, re.I):
            closing = closing if re.search(r"forward|brought", text, re.I) or number(amounts[-1]) is None else str(number(amounts[-1]))
            continue
        when = re.search(DATE, text, re.I)
        rest = re.sub(MONEY, " ", re.sub(DATE, " ", text, flags=re.I), flags=re.I)
        code = re.search(rf"\b(?:{CODE})\b", rest, re.I)
        kind = "credit" if re.search(r"\bcredit\b|\bCN\b|\bCR\b", rest, re.I) else "payment" if re.search(r"payment|paid|remittance", rest, re.I) else "invoice"
        if code or kind == "payment":
            lines.append(dict(type=kind, number=code[0].upper() if code else None, date=when and iso_date(when[0]), amount=str(abs(number(amounts[0]) or 0)), page=row[0]["page"], box=_box(*row), sure=all(p["conf"] >= .85 for p in row)))
    first = min(((l["page"], l["box"][1]) for l in lines), default=(1, 1))
    day = next((p for p in phrases if (p["page"], p["y0"]) < first and re.search(DATE, p["t"], re.I)), None)          # the date in the heading, not the first line's
    return dict(lines=lines, closing=closing, date=day and _field(day, iso_date(re.search(DATE, day["t"], re.I)[0]) or "", source="text"))


def credit(phrases, reading):
    """A credit note's own number, the invoice it lowers, and by how much. Missing parts are None."""
    seen = lambda labels: (_find(phrases, labels, CODE, "text") or {}).get("value")  # noqa: E731
    own = seen([r"credit\s*(?:note|memo)\s*(?:no|number|ref|#)\.?", r"credit\s*(?:note|memo)$"])
    text = " ".join(p["t"] for p in phrases)
    against = seen([r"(?:for|against|original|credits?)\s*(?:our\s*)?invoice(?:\s*(?:no|number))?\.?"]) or next((m[1] for m in [re.search(rf"(?:for|against|original|credits?|corrects|refers\s+to)\s+(?:our\s+)?invoice\s*(?:no\.?|number)?\s*:?\s*({CODE})", text, re.I)] if m), None)
    f = reading["fields"]
    against = against or (f.get("replaces") or {}).get("value") or (own and (f.get("number") or {}).get("value"))
    own = own or (f.get("number") or {}).get("value")
    amount = (f.get("total") or f.get("subtotal") or {}).get("value")
    return dict(number=own and own.upper(), invoice=against.upper() if against and (not own or against.upper() != own.upper()) else None, amount=str(abs(D(amount))) if amount else None)


def is_us(text):
    """Whether a name on the page is our own company."""
    return fuzz.partial_ratio(config.COMPANY.lower(), str(text).lower()) >= 88 and len(str(text)) >= len(config.COMPANY) - 2


def facts(phrases, reading):
    """What the whole file says about itself: what kind of document, for whom, and how many invoices."""
    labels, pattern = LABELS["number"]
    numbers = []
    for n in sorted({p["page"] for p in phrases}):
        found = _find([p for p in phrases if p["page"] == n], labels, pattern, "text")
        if found and found["value"].upper() not in numbers:
            numbers.append(found["value"].upper())
    buyer = (reading["fields"].get("buyer") or {}).get("value")
    accounts = [re.sub(r"\D", "", (reading["fields"].get("account") or {}).get("value", ""))]
    for p in phrases:           # a second account hidden anywhere on the page counts too
        accounts += [re.sub(r"\D", "", a) for a in re.findall(r"(?:account|a/c|iban)\D{0,24}(\d[\d\s-]{6,}\d)|\b(\d{4}[ -]\d{4}[ -]\d{4})\b|\b(\d{10,16})\b", p["t"], re.I) for a in a if a]
    return dict(accounts=list(dict.fromkeys(a for a in accounts if a)), kind=title_kind(phrases),
                names_us=any(is_us(p["t"]) for p in phrases) or bool(buyer and is_us(buyer)), numbers=numbers)


def problems(reading):
    """Why this reading can't be trusted yet. Empty means the values are there and the sums work."""
    f, found = reading["fields"], []
    names = {"vendor": "vendor name", "number": "invoice number", "date": "invoice date", "total": "total"}
    found += [f"no {names[n]} found" for n in MUST_HAVE if n not in f]
    if not reading["lines"]:
        found.append("no item lines found")
    unsure = [n for n in (*MUST_HAVE, "po", "account") if n in f and not f[n]["sure"]]
    if unsure:
        found.append("unsure about " + ", ".join(names.get(n, {"po": "PO number", "account": "bank account"}.get(n)) for n in unsure))
    if any(not l["sure"] for l in reading["lines"]):
        found.append("unsure about an item line")
    if not found and (wrong := sums(reading)):
        found.append(wrong[0]["title"].lower())
    return found


def sums(reading):
    """Arithmetic that doesn't work, as a list of {title, detail, expected, observed, fields}."""
    f, cent, wrong = reading["fields"], D("0.02"), []
    val = {n: D(f[n]["value"]) for n in ("subtotal", "tax", "total") if n in f}
    lines = reading["lines"]
    for i, l in enumerate(lines, 1):
        if abs(D(l["qty"]) * D(l["price"]) - D(l["amount"])) > cent:
            wrong.append(dict(title=f"Line {i} doesn't multiply out", detail=f"{l['qty']} × {l['price']} is not {l['amount']}.",
                              expected=str(D(l["qty"]) * D(l["price"])), observed=l["amount"], fields=[f"line:{i - 1}"]))
    net = val.get("subtotal", val["total"] - val.get("tax", 0) if "total" in val else None)
    if lines and net is not None and abs(sum(D(l["amount"]) for l in lines) - net) > cent:
        got = sum(D(l["amount"]) for l in lines)
        wrong.append(dict(title="The lines don't add up to the subtotal", detail=f"The lines add up to {got:,.2f}, but the invoice says {net:,.2f}.",
                          expected=str(got), observed=str(net), fields=["subtotal" if "subtotal" in f else "total"]))
    if {"subtotal", "total"} <= set(val) and abs(val["subtotal"] + val.get("tax", 0) - val["total"]) > cent:
        should = val["subtotal"] + val.get("tax", 0)
        wrong.append(dict(title="Subtotal and tax don't add up to the total", detail=f"They add up to {should:,.2f}, but the invoice says {val['total']:,.2f}.",
                          expected=str(should), observed=str(val["total"]), fields=["total"]))
    return wrong
