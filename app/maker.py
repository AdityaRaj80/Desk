"""Makes real invoice PDFs, clean or scanned, for the samples and the tests.

The reader never sees the spec used here. It only gets the finished file.
"""
import io
import re
from decimal import Decimal as D

from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

from . import pdf as drawing

W, H = 612, 792
SIGN = {"USD": "$", "EUR": "€", "GBP": "£"}


def money(value, currency="USD"):
    return f"{SIGN.get(currency, '')}{D(str(value)):,.2f}"


def totals(spec):
    net = sum(D(str(l["qty"])) * D(str(l["price"])) for l in spec["lines"])
    tax = (net * D(str(spec.get("tax_rate", 0))) / 100).quantize(D("0.01"))
    return net, tax, D(re.sub(r"[^\d.-]", "", str(spec["total"]))) if spec.get("total") else net + tax


def make(spec):
    """spec -> PDF bytes. Layouts: classic (labels above values), plain (label: value), ledger (boxed)."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=(W, H), invariant=1)
    page.setTitle(f"Invoice {spec.get('number') or ''}".strip())
    {"classic": _classic, "plain": _plain, "ledger": _ledger}[spec.get("layout", "classic")](page, spec)
    page.showPage()
    page.save()
    return buffer.getvalue()


def _text(page, x, y, value, size=10, bold=False, color="#222222", right=False):
    page.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    page.setFillColor(HexColor(color))
    (page.drawRightString if right else page.drawString)(x, H - y, str(value))


def _rule(page, y, x0=44, x1=568, color="#C9CEC9"):
    page.setStrokeColor(HexColor(color))
    page.setLineWidth(.7)
    page.line(x0, H - y, x1, H - y)


def _pairs(spec, *names):
    labels = {"date": "Invoice date", "due": "Due date", "po": "Purchase order", "delivery": "Delivery note",
              "period": "Service period", "terms": "Terms", "against": "For invoice"}
    return [(labels[n], spec[n]) for n in names if spec.get(n)]


def _footer(page, spec, y, tint):
    if spec.get("replaces"):
        _text(page, 44, y, f"Replaces invoice {spec['replaces']}.", 11, True, tint)
        y += 30
    _text(page, 44, y, "Payment", 12, True, tint)
    if spec.get("account"):
        _text(page, 44, y + 20, "Account number", 9, color="#666666")
        _text(page, 130, y + 20, spec["account"], 11, True)
    else:
        _text(page, 44, y + 20, "Please use the payment details already on file.", 10, color="#555555")
    if spec.get("note"):
        _text(page, 44, y + 52, spec["note"], 10)


def _classic(page, spec):
    tint, cur = spec.get("tint", "#1A3833"), spec.get("currency", "USD")
    net, tax, total = totals(spec)
    _text(page, 44, 58, spec["vendor"], 21, True, tint)
    _text(page, 44, 78, spec.get("address", ""), 9.5, color="#666666")
    _text(page, 568, 56, spec.get("title", "INVOICE"), 18, True, tint, True)
    if spec.get("number"):
        _text(page, 568, 78, spec["number"], 14, True, tint, True)
    _rule(page, 100)
    _text(page, 44, 126, "BILL TO", 8.5, True, "#6B746F")
    _text(page, 44, 145, spec.get("buyer", "Haven Works"), 12, True)
    for i, (label, value) in enumerate(_pairs(spec, "date", "due", "po", "delivery", "period", "terms", "against")):
        x, y = (230, 350, 470)[i % 3], 126 + 52 * (i // 3)
        _text(page, x, y, label.upper(), 8.5, True, "#6B746F")
        _text(page, x, y + 19, value, 12, True)
    page.setFillColor(HexColor(tint))
    page.rect(44, H - 270, 524, 28, stroke=0, fill=1)
    for x, label, right in ((54, "DESCRIPTION", 0), (360, "QTY", 1), (460, "UNIT PRICE", 1), (558, "AMOUNT", 1)):
        _text(page, x, 260, label, 8.5, True, "#FFFFFF", right)
    y = 296
    for l in spec["lines"]:
        _text(page, 54, y, l["item"], 11, True)
        if l.get("sku"):
            _text(page, 54, y + 14, l["sku"], 9, color="#777777")
        _text(page, 360, y, l["qty"], 11, right=True)
        _text(page, 460, y, money(l["price"], cur), 11, right=True)
        _text(page, 558, y, money(D(str(l["qty"])) * D(str(l["price"])), cur), 11, right=True)
        y += 38
    _rule(page, y)
    rate = f"Tax ({spec['tax_rate']}%)" if spec.get("tax_rate") else "Tax"
    for label, value in (("Subtotal", net), (rate, tax)):
        y += 24
        _text(page, 370, y, label, 10.5)
        _text(page, 558, y, money(value, cur), 10.5, right=True)
    y += 30
    _text(page, 370, y, f"Total {cur}", 13, True)
    _text(page, 558, y, money(total, cur), 14, True, right=True)
    _footer(page, spec, y + 56, tint)


def _plain(page, spec):
    tint, cur = spec.get("tint", "#2B3A67"), spec.get("currency", "USD")
    net, tax, total = totals(spec)
    _text(page, 306 - len(spec["vendor"]) * 5.4, 62, spec["vendor"], 20, True, tint)
    _text(page, 210, 80, spec.get("address", ""), 9.5, color="#666666")
    _rule(page, 96, color=tint)
    left = [("Invoice No", spec.get("number")), ("Date", spec.get("date")), ("Payment due", spec.get("due"))]
    right = [("PO Number", spec.get("po")), ("Delivery ref", spec.get("delivery")), ("Period", spec.get("period"))]
    for x, pairs in ((44, left), (340, right)):
        y = 126
        for label, value in pairs:
            if value:
                _text(page, x, y, f"{label}: {value}", 11)
                y += 20
    _text(page, 44, 206, f"Billed to: {spec.get('buyer', 'Haven Works')}", 11)
    _rule(page, 230)
    for x, label, r in ((44, "Item", 0), (330, "Quantity", 1), (450, "Rate", 1), (568, "Line total", 1)):
        _text(page, x, 248, label, 10, True, tint, r)
    _rule(page, 256)
    y = 278
    for l in spec["lines"]:
        _text(page, 44, y, l["item"], 11)
        _text(page, 330, y, l["qty"], 11, right=True)
        _text(page, 450, y, money(l["price"], cur), 11, right=True)
        _text(page, 568, y, money(D(str(l["qty"])) * D(str(l["price"])), cur), 11, right=True)
        y += 24
    _rule(page, y)
    for label, value, big in (("Net amount", net, 0), ("Sales tax", tax, 0), ("Amount due", total, 1)):
        y += 26
        _text(page, 400, y, label, 12 if big else 10.5, bool(big))
        _text(page, 568, y, money(value, cur), 12 if big else 10.5, bool(big), right=True)
    _footer(page, spec, y + 60, tint)


def _ledger(page, spec):
    tint, cur = spec.get("tint", "#5A3E2B"), spec.get("currency", "USD")
    net, tax, total = totals(spec)
    page.setFillColor(HexColor(tint))
    page.rect(0, H - 70, W, 70, stroke=0, fill=1)
    _text(page, 44, 44, spec["vendor"], 20, True, "#FFFFFF")
    _text(page, 568, 44, "Tax invoice", 14, False, "#FFFFFF", True)
    pairs = [("Invoice number", spec.get("number")), ("Issue date", spec.get("date")), ("Due", spec.get("due")),
             ("Customer", spec.get("buyer", "Haven Works")), ("Your order", spec.get("po")),
             ("Delivery note", spec.get("delivery")), ("Service period", spec.get("period"))]
    y = 104
    for label, value in pairs:
        if value:
            _text(page, 44, y, label, 10, color="#777777")
            _text(page, 160, y, value, 11, True)
            y += 19
    y += 16
    top = y
    for x, label, r in ((52, "SKU", 0), (140, "Description", 0), (380, "Units", 1), (470, "Unit cost", 1), (560, "Total", 1)):
        _text(page, x, y + 15, label, 9.5, True, tint, r)
    y += 24
    _rule(page, y, color=tint)
    for l in spec["lines"]:
        _text(page, 52, y + 18, l.get("sku", ""), 10)
        _text(page, 140, y + 18, l["item"], 10.5)
        _text(page, 380, y + 18, l["qty"], 10.5, right=True)
        _text(page, 470, y + 18, money(l["price"], cur), 10.5, right=True)
        _text(page, 560, y + 18, money(D(str(l["qty"])) * D(str(l["price"])), cur), 10.5, right=True)
        y += 28
        _rule(page, y)
    page.setStrokeColor(HexColor(tint))
    page.rect(44, H - y, 524, y - top, stroke=1, fill=0)
    for label, value in (("Subtotal", net), ("VAT" if cur != "USD" else "Tax", tax), ("Grand total", total)):
        y += 24
        _text(page, 400, y, label, 11, label.startswith("Grand"))
        _text(page, 560, y, money(value, cur), 11, label.startswith("Grand"), right=True)
    _footer(page, spec, y + 56, tint)


def statement(spec):
    """A vendor's statement of account. rows: [(date, what, number, amount)]"""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=(W, H), invariant=1)
    tint = "#1A3833"
    _text(page, 44, 58, spec["vendor"], 21, True, tint)
    _text(page, 44, 78, spec.get("address", ""), 9.5, color="#666666")
    _text(page, 568, 56, "STATEMENT", 18, True, tint, True)
    _text(page, 568, 78, spec["date"], 11, right=True)
    _rule(page, 100)
    _text(page, 44, 126, "Account of", 9, color="#6B746F")
    _text(page, 44, 145, "Haven Works", 12, True)
    y = 190
    for x, label, right in ((44, "Date", 0), (150, "Type", 0), (270, "Reference", 0), (568, "Amount", 1)):
        _text(page, x, y, label, 9, True, tint, bool(right))
    _rule(page, y + 8)
    for day, what, number, amount in spec["rows"]:
        y += 26
        _text(page, 44, y, day, 10.5)
        _text(page, 150, y, what, 10.5)
        _text(page, 270, y, number, 10.5, True)
        _text(page, 568, y, money(amount).replace("$-", "-$"), 10.5, right=True)
    _rule(page, y + 12)
    _text(page, 400, y + 36, "Balance due", 12, True)
    _text(page, 568, y + 36, money(sum(D(str(r[3])) for r in spec["rows"])), 12, True, right=True)
    page.showPage()
    page.save()
    return buffer.getvalue()


def sheet(title, vendor, rows, table=None):
    """A page that isn't a bill: a delivery note, or a loose list of goods."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=(W, H), invariant=1)
    _text(page, 44, 62, title, 22, True, "#1A3833")
    _text(page, 44, 88, vendor, 12, True)
    y = 120
    for r in rows:
        _text(page, 44, y, r, 11)
        y += 20
    if table:
        y += 20
        for x, label, right in ((44, "Item", 0), (360, "Quantity", 1), (460, "Unit price", 1), (568, "Amount", 1)):
            _text(page, x, y, label, 9.5, True, right=bool(right))
        _rule(page, y + 8)
        for item, qty, price in table:
            y += 26
            _text(page, 44, y, item, 11)
            for x, v in ((360, qty), (460, money(price)), (568, money(D(str(qty)) * D(str(price))))):
                _text(page, x, y, v, 11, right=True)
    page.showPage()
    page.save()
    return buffer.getvalue()


def join(*files):
    """Several PDFs in one file, as a vendor's scanner or mail program would send them."""
    return drawing.assemble(*((f, None) for f in files))


def to_scan(pdf, tilt=.7, seed=7, dpi=150):
    """Turn a clean PDF into a picture-only PDF with tilt, blur and noise, like an office scanner."""
    import numpy as np
    from PIL import Image, ImageFilter
    pages = []
    for image in drawing.draw(pdf, dpi):
        image = image.convert("L")
        image = image.rotate(tilt, expand=True, fillcolor=246, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(.6))
        noisy = np.asarray(image).astype("int16") + np.random.default_rng(seed).normal(0, 7, (image.height, image.width))
        pages.append(Image.fromarray(np.clip(noisy, 0, 255).astype("uint8")))
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=dpi, quality=72)
    return out.getvalue()


def to_photo(pdf, dpi=165):
    """Turn a clean PDF into a phone photo: seen at an angle, on a desk, with a shadow across it."""
    import cv2
    import numpy as np
    from PIL import Image
    flat = np.asarray(drawing.draw(pdf, dpi, first=1)[0])
    h, w = flat.shape[:2]
    corners = np.float32([[70, 60], [w + 30, 105], [w + 60, h + 50], [45, h + 15]])
    turned = cv2.warpPerspective(flat, cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), corners), (w + 130, h + 120), borderValue=(104, 82, 64))
    shade = np.linspace(1, .7, turned.shape[1])[None, :, None] * np.linspace(1, .88, turned.shape[0])[:, None, None]
    out = io.BytesIO()
    Image.fromarray(np.clip(turned * shade, 0, 255).astype("uint8")).save(out, "JPEG", quality=78)
    return out.getvalue()
