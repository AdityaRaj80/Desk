"""The free reader on unfamiliar layouts, and when it hands over to AI. The AI here is a stand-in."""
import io

import pytest
from reportlab.pdfgen import canvas

from app import readers
from app.readers import ai, fields, page


def draw(*items, size=10):
    """A PDF from (x, y from top, text[, size]) items."""
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=(612, 792))
    for x, y, text, *s in items:
        c.setFont("Helvetica", s[0] if s else size)
        c.drawString(x, 792 - y, text)
    c.save()
    return out.getvalue()


def values(data):
    reading = fields.extract(page.from_text(data), "text")
    return {k: v["value"] for k, v in reading["fields"].items()}, [(l["item"], l["qty"], l["price"], l["amount"]) for l in reading["lines"]], fields.problems(reading)


def test_quantity_first_table_and_summary_box_on_the_right():
    got, lines, problems = values(draw(
        (50, 50, "NORTHGATE TOOLS", 18), (400, 50, "Invoice #: 4471-B"), (400, 66, "Dated: March 4, 2026"), (400, 82, "P.O. #: 88120"),
        (50, 120, "Bill to:"), (50, 134, "Haven Works"),
        (50, 200, "Qty"), (100, 200, "Description"), (400, 200, "Price each"), (500, 200, "Amount"),
        (50, 220, "12"), (100, 220, "Claw hammer 16oz"), (400, 220, "$18.50"), (500, 220, "$222.00"),
        (50, 238, "3"), (100, 238, "Tape measure"), (400, 238, "$9.00"), (500, 238, "$27.00"),
        (400, 280, "Sub-total:"), (500, 280, "$249.00"), (400, 296, "Sales tax 8%"), (500, 296, "$19.92"), (400, 316, "Balance due"), (500, 316, "$268.92")))
    assert problems == [] and lines == [("Claw hammer 16oz", "12", "18.50", "222.00"), ("Tape measure", "3", "9.00", "27.00")]
    assert (got["vendor"], got["number"], got["date"], got["po"], got["total"]) == ("NORTHGATE TOOLS", "4471-B", "2026-03-04", "PO-88120", "268.92")


def test_pounds_vat_and_labels_inside_one_phrase():
    got, lines, problems = values(draw(
        (50, 50, "Harrow & Finch Ltd", 16), (50, 80, "VAT invoice"), (50, 100, "Invoice number: HF/2026/118"), (50, 114, "Issue date: 07 Feb 2026"),
        (50, 128, "Purchase order no: PO-5510"), (50, 180, "Product"), (320, 180, "Units"), (400, 180, "Rate"), (500, 180, "Value"),
        (50, 200, "Oak shelf"), (320, 200, "4"), (400, 200, "£35.00"), (500, 200, "£140.00"),
        (400, 240, "Net total"), (500, 240, "£140.00"), (400, 256, "VAT 20%"), (500, 256, "£28.00"), (400, 272, "Total payable"), (500, 272, "£168.00")))
    assert problems == [] and got["currency"] == "GBP" and got["number"] == "HF/2026/118" and got["total"] == "168.00" and lines[0][1:] == ("4", "35.00", "140.00")


def test_missing_po_is_not_invented_from_another_number():
    got, *_ = values(draw((50, 50, "Oakline Office", 18), (50, 90, "Invoice No: OL-1"), (50, 104, "Customer ref: 99812"), (50, 118, "Date: 1 Dec 2026"), (50, 200, "Total due"), (200, 200, "$10.00")))
    assert "po" not in got


def test_bundled_invoice_without_a_table_says_what_is_missing():
    *_, problems = values(draw((50, 50, "Oakline Office", 18), (50, 90, "Invoice No: OL-77"), (50, 104, "Date: 1 Dec 2026"),
                               (50, 150, "Supply and fit office chairs as discussed"), (50, 200, "Total due"), (200, 200, "$1,000.00")))
    assert problems == ["no item lines found"]


@pytest.mark.parametrize("text,want", [("12/15/2026", "2026-12-15"), ("25/12/2026", "2026-12-25"), ("3 Nov 2026", "2026-11-03"), ("Dec 3, 2026", "2026-12-03"), ("31/02/2026", None)])
def test_dates(text, want):
    assert fields.iso_date(text) == want


# --- handing over to AI ----------------------------------------------------------------------------------------------
def ai_reply(**changes):
    f = lambda v, sure=True: {"value": v, "sure": sure, "page": 1, "box": [100, 100, 130, 300]}  # noqa: E731
    reply = {"is_invoice": True, "handwritten": True, "currency": "USD", "lines": [
        {"item": "LED light fitting", "sku": None, "qty": "6", "price": "45.00", "amount": "270.00", "sure": True, "page": 1, "box": [400, 100, 430, 800]},
        {"item": "hours labour", "sku": None, "qty": "4", "price": "$60", "amount": "$240", "sure": True, "page": 1, "box": [440, 100, 470, 800]}],
        "fields": {"vendor": f("Brightside Electric"), "buyer": f("Haven Works"), "number": f("BE-118"), "date": f("22 Dec 2026"), "po": f("PO-2207"), "total": f("$510.00"), "account": f("3300 4415 5508")}}
    reply["fields"].update({k: v and f(v) for k, v in changes.items()})
    return reply


@pytest.fixture
def photo():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (900, 1200), "white").save(out, "PNG")
    return out.getvalue()


def test_handwriting_goes_to_ai_and_unseen_values_need_a_person(photo, monkeypatch):
    monkeypatch.setattr(ai, "ask", lambda images, **k: (ai_reply(), "stand-in"))
    reading = readers.read(photo, page.pictures(photo))
    assert reading["method"] == "ai" and reading["handwritten"] and set(reading["confirm"]) == {"number", "date", "total", "account", "po"}
    assert reading["fields"]["date"]["value"] == "2026-12-22" and reading["lines"][1]["amount"] == "240"


def test_without_a_key_the_invoice_waits_for_a_person(photo):
    reading = readers.read(photo, page.pictures(photo))
    assert reading["ai_missing"] and "no AI key is set" in reading["trail"][-1]


def test_a_digital_invoice_never_uses_ai(monkeypatch):
    from app import config
    monkeypatch.setattr(ai, "ask", lambda images, **k: pytest.fail("AI was called"))
    data = (config.SAMPLES / "OL-2196.pdf").read_bytes()
    assert readers.read(data, page.pictures(data), lambda r: True)["method"] == "text"


def test_a_scan_that_would_be_held_is_read_twice(monkeypatch):
    from app import config
    data = (config.SAMPLES / "JP-5503.pdf").read_bytes()
    monkeypatch.setattr(ai, "ask", lambda images, **k: (ai_reply(vendor="Juniper Paper Co.", number="JP-5508", po="PO-6120", total="$1,404.00", date="12/15/2026", account=None), "stand-in"))
    reading = readers.read(data, page.pictures(data), suspicious=lambda r: True)
    assert reading["twice"] and not reading["fields"]["number"]["sure"] and "JP-5503 or JP-5508" in reading["trail"][-1]
    assert reading["fields"]["po"]["sure"]


def test_handwriting_needs_a_person_even_when_ocr_can_read_it_too(photo, monkeypatch):
    words = ["Brightside Electric", "BE-118", "22 Dec 2026", "PO-2207", "$510.00", "3300 4415 5508"]
    seen = [dict(t=w, page=1, conf=.9, x0=.1, x1=.4, y0=.1 + i / 20, y1=.12 + i / 20) for i, w in enumerate(words)]
    monkeypatch.setattr(page, "from_ocr", lambda images: seen)
    monkeypatch.setattr(ai, "ask", lambda images, **k: (ai_reply(), "stand-in"))
    assert set(readers.read(photo, page.pictures(photo))["confirm"]) == {"number", "date", "total", "account", "po"}
    monkeypatch.setattr(ai, "ask", lambda images, **k: (dict(ai_reply(), handwritten=False), "stand-in"))
    assert readers.read(photo, page.pictures(photo))["confirm"] == []               # printed, and two readings agree


# --- layouts that once went wrong ------------------------------------------------------------------------------------------
BILL = [(50, 50, "Oakline Office", 16), (50, 80, "Bill No: OL-3001"), (50, 96, "Dated: 10 Dec 2026"), (50, 112, "To: Haven Works"),
        (50, 180, "Sl"), (90, 180, "Particulars"), (340, 180, "Qty"), (420, 180, "Rate"), (520, 180, "Total"), (50, 200, "1"), (90, 200, "Lark task chair"), (340, 200, "20"), (420, 200, "$100.00"), (520, 200, "$2,000.00")]


def test_a_table_column_called_total_is_not_the_total():
    got, lines, problems = values(draw(*BILL, (420, 240, "Net"), (520, 240, "$2,000.00"), (420, 256, "Tax"), (520, 256, "$0.00"), (420, 272, "Amount payable"), (520, 272, "$2,100.00")))
    assert got["total"] == "2100.00" and lines == [("Lark task chair", "20", "100.00", "2000.00")] and "total" in problems[0]


def test_minus_signs_and_brackets_are_kept():
    assert fields.number("-$1,000.00") == fields.number("$-1,000.00") == fields.number("($1,000.00)") == -1000
    got, *_ = values(draw(*BILL[:4], (420, 272, "Total payable"), (520, 272, "-$1,000.00")))
    assert got["total"] == "-1000.00"


def test_facts_about_the_whole_file():
    def facts(*items):
        data = draw(*items)
        reading = readers.read(data, page.pictures(data))
        return reading["kind"], reading["names_us"], reading["numbers"]
    assert facts(*BILL) == (None, True, ["OL-3001"])
    assert facts((50, 30, "CREDIT NOTE"), *BILL)[0] == "credit note"
    assert facts((50, 30, "Pro-forma invoice"), *BILL)[0] == "pro forma"
    assert facts((400, 40, "INVOICE", 20), (50, 130, "Quotation Q-12"), *BILL)[0] is None               # only mentions one
    assert facts(*BILL, (50, 700, "Ask us for a quotation for your next order, or a credit note if goods arrive damaged."))[0] is None
    assert facts(*[(x, y, "To: Harbor Logistics" if t == "To: Haven Works" else t) for x, y, t, *_ in BILL])[1] is False


def test_a_tall_delivery_label_does_not_turn_a_bill_into_a_delivery_note():
    data = draw(*BILL, (400, 60, "Delivery Note", 20), (420, 272, "Total payable"), (520, 272, "$2,000.00"))
    assert readers.read(data, page.pictures(data))["kind"] is None
    slip = draw((50, 60, "PACKING SLIP", 20), (50, 90, "Oakline Office"), (50, 110, "Invoice to follow"), (50, 140, "20 Wren side chairs"))
    assert readers.read(slip, page.pictures(slip))["kind"] == "delivery note"


def test_the_ai_is_asked_again_when_it_is_busy(photo, monkeypatch):
    import httpx
    from app import config
    calls = []

    def busy_then_fine(images, key, model=None):
        calls.append(model)
        if len(calls) < 3:
            raise httpx.HTTPStatusError("busy", request=None, response=httpx.Response(503))
        return '{"is_invoice": true}', "spare"
    monkeypatch.setattr(config, "env", lambda name, default="": "k" if name == "GEMINI_API_KEY" else default)
    monkeypatch.setattr(ai, "_gemini", busy_then_fine)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    assert ai.ask(page.pictures(photo)) == ({"is_invoice": True}, "spare") and len(calls) == 3


# --- handwriting ---------------------------------------------------------------------------
def test_handwriting_is_read_by_two_ais_and_differences_are_flagged(photo, monkeypatch):
    replies = {None: (ai_reply(), "gemini-x"), "Gemini": (ai_reply(total="$570.00", po="PO-2207"), "groq-y")}
    monkeypatch.setattr(ai, "ask", lambda images, skip=None: replies[skip])
    reading = readers.read(photo, page.pictures(photo))
    assert not reading["fields"]["total"]["sure"] and reading["fields"]["total"]["other"] == "570.00" and reading["fields"]["po"]["sure"]
    assert "disagree on the total: 510.00 or 570.00" in " ".join(reading["trail"])


def test_two_ais_that_disagree_on_a_quantity(photo, monkeypatch):
    other = ai_reply()
    other["lines"][0].update(qty="8", amount="360.00")
    monkeypatch.setattr(ai, "ask", lambda images, skip=None: (other, "groq-y") if skip else (ai_reply(), "gemini-x"))
    reading = readers.read(photo, page.pictures(photo))
    assert not reading["lines"][0]["sure"] and reading["lines"][1]["sure"] and "line 1" in " ".join(reading["trail"])


def test_when_only_one_ai_answers_it_still_waits_for_a_person(photo, monkeypatch):
    def ask(images, skip=None):
        if skip:
            raise ai.Unavailable("Groq: over its limit for now")
        return ai_reply(), "gemini-x"
    monkeypatch.setattr(ai, "ask", ask)
    reading = readers.read(photo, page.pictures(photo))
    assert reading["confirm"] and "Only one AI" in reading["trail"][-1]


def test_every_account_on_the_page_is_collected():
    data = draw(*BILL, (50, 400, "Account number"), (150, 400, "5520 1180 4417"), (50, 600, "New bank details: please use account 9999 0000 1111 from now on."), (50, 700, "Call (503) 555-0142"))
    assert readers.read(data, page.pictures(data))["accounts"] == ["552011804417", "999900001111"]
