"""Reads an invoice the cheapest way that works: its own text, then OCR, then AI.

`suspicious` is a function the engine passes in. It says whether a reading would cause a hold, so that a scan is
read a second time before one misread digit looks like a changed bank account.
"""
import re
from decimal import Decimal as D

from .. import pdf
from . import ai, fields, packet, page
from .page import BadFile  # noqa: F401  (used by the engine)

CHECKED = ("number", "total", "account", "po", "delivery", "period", "date")
NAMES = {"number": "invoice number", "total": "total", "account": "bank account", "po": "PO number",
         "delivery": "delivery note", "period": "service period", "date": "invoice date"}
METHOD = {"text": "Read directly from the PDF's own text", "ocr": "Read by OCR on our server", "ai": "Read by AI"}


def _squash(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _seen(reading, phrases):
    """Which AI values can also be found among the words OCR saw. Uses OCR's position, which is more exact."""
    unseen = []
    for name, f in reading["fields"].items():
        want = _squash(f["value"] if name not in ("date", "due") else f["text"])
        hit = next((p for p in phrases if want and want in _squash(p["t"])), None)
        if hit:
            f.update(page=hit["page"], box=[round(hit[k], 4) for k in ("x0", "y0", "x1", "y1")])
        elif name in ("number", "date", "total", "account", "po"):
            unseen.append(name)
    return unseen


def read(data, images, suspicious=lambda reading: False, answers=None):
    """The reading, plus what the whole file says about itself (see fields.facts). A file with several documents comes
    back as {"packet": ...} instead, and each document is then read on its own."""
    phrases, method, trail, broken = [], "text", [], False
    if page.kind(data) == "application/pdf":
        try:
            phrases = page.from_text(data)
        except pdf.CantOpen:
            broken = True               # the pages can still be drawn, so read them the way a person would
    if sum(len(p["t"].split()) for p in phrases) < 12:
        method = "ocr"
        trail.append("The text inside this file is damaged, so OCR read the page instead." if broken else "The file is a picture with no text inside, so OCR read it.")
        phrases = page.from_ocr(images)
    everything, found = phrases, packet.split(phrases, len(images), answers)
    if found and (len(found["parts"]) > 1 or found["doubts"]):
        return dict(packet=found, fields={}, lines=[], top=[], method=method, trail=trail, confirm=[], is_invoice=True)
    support = found["parts"][0]["support"] if found else []
    if support:                                     # one bill and its delivery note: read the bill, keep the rest for show
        keep = found["parts"][0]["pages"]
        phrases, images = [p for p in phrases if p["page"] in keep], [images[n - 1] for n in keep]
    kind = fields.title_kind(phrases)
    if kind == "statement" and (got := fields.statement(phrases))["lines"]:
        reading = dict(fields.extract(phrases, method), lines=[], statement=got, method=method, trail=trail, confirm=[], is_invoice=True)
        reading["fields"] = {k: v for k, v in reading["fields"].items() if k in ("vendor", "buyer", "currency", "account")}
        if (day := got.pop("date")) and day["value"]:
            reading["fields"]["date"] = day
    else:
        done = kind == "delivery note"
        if kind == "credit note":
            done = all(fields.credit(phrases, fields.extract(phrases, method)).values())
        reading = _read(images, lambda r: suspicious(dict(r, **fields.facts(phrases, r))), phrases, method, trail, done)
        if support and reading["method"] == "ai":     # the AI counted from the first page it was given
            for f in [*reading["fields"].values(), *reading["lines"]]:
                f["page"] = keep[min(f["page"], len(keep)) - 1]
        if kind == "credit note":
            reading["credit"] = fields.credit(phrases if reading["method"] != "ai" else [], reading)
            if reading["credit"]["number"] and "number" in reading["fields"]:
                reading["fields"]["number"]["value"] = reading["credit"]["number"]
    reading.update(fields.facts(phrases, reading), support=support)
    reading["accounts"] = fields.facts(everything, reading)["accounts"]        # an account hidden on a page beside the bill counts too
    return reading


def _read(images, suspicious, phrases, method, trail, done):
    """phrases and page pictures -> a reading with "method", "trail" (what was tried) and "confirm" (values a person
    should look at because only the AI has seen them). `done` means the free reader found all this document needs."""
    reading = fields.extract(phrases, method)
    why = fields.problems(reading)
    reading.update(method=method, trail=trail, confirm=[], is_invoice=bool(why == [] or _looks_like_invoice(phrases)))
    if done:
        reading["is_invoice"] = reading["is_invoice"] and "delivery note" != fields.title_kind(phrases)
        return reading
    second_look = method == "ocr" and not why and suspicious(reading)
    if not why and not second_look:
        return reading
    trail.append(f"The free reader wasn't enough: {'; '.join(why)}." if why else
                 "This scan would be put on hold, so AI read it again to rule out a misread.")
    try:
        better = ai.read(images)
    except ai.Unavailable as error:
        trail.append(f"AI couldn't help ({error}).")
        reading["ai_missing"] = True
        return reading
    if second_look:
        for name in CHECKED:
            first, again = reading["fields"].get(name), better["fields"].get(name)
            if first and again and _squash(first["value"]) != _squash(again["value"]):
                first.update(sure=False, other=again["value"])
                trail.append(f"The two readings disagree on the {NAMES[name]}: {first['value']} or {again['value']}.")
        reading.update(model=better["model"], twice=True)
        if not any("disagree" in t for t in trail):
            trail.append("Both readings agree.")
        return reading
    unseen = _seen(better, phrases)
    if better["handwritten"]:       # OCR guesses at handwriting, so its agreement isn't proof
        unseen = [n for n in ("number", "date", "total", "account", "po") if n in better["fields"]]
        trail.append(f"AI read it ({better['model']}).")
        try:
            other = ai.read(images, skip="Gemini" if "gemini" in better["model"].lower() else "Groq")
            trail += _compare(better, other) or [f"A second AI ({other['model']}) read the same values."]
        except ai.Unavailable:
            trail.append("Only one AI could be reached, so nothing has double-checked the handwriting.")
        better.update(method="ai", trail=trail, confirm=unseen, top=reading["top"])
        return better
    better.update(method="ai", trail=trail + [f"AI read it ({better['model']})."], confirm=unseen, top=reading["top"])
    return better


def _compare(one, two):
    """Mark what two AIs read differently on a handwritten page, and say so. An AI often sounds sure when it is wrong."""
    notes = []
    for name in CHECKED:
        a, b = one["fields"].get(name), two["fields"].get(name)
        if a and b:
            same = D(a["value"]) == D(b["value"]) if name == "total" else _squash(a["value"]) == _squash(b["value"])
            if not same:
                a.update(sure=False, other=b["value"])
                notes.append(f"The two AIs disagree on the {NAMES[name]}: {a['value']} or {b['value']}.")
        elif a or b:
            one["fields"][name] = dict(a or b, sure=False)
            notes.append(f"Only one AI could read the {NAMES[name]}.")
    if len(one["lines"]) != len(two["lines"]):
        notes.append(f"The two AIs found a different number of lines: {len(one['lines'])} or {len(two['lines'])}.")
        for line in one["lines"]:
            line["sure"] = False
    else:
        for n, (a, b) in enumerate(zip(one["lines"], two["lines"]), 1):
            if any(D(a[k]) != D(b[k]) for k in ("qty", "price", "amount")):
                a["sure"] = False
                notes.append(f"The two AIs disagree on line {n}: {a['qty']} at {a['price']}, or {b['qty']} at {b['price']}.")
    return notes


def _looks_like_invoice(phrases):
    return any(re.search(r"\binvoice\b|\bamount due\b|\bbill to\b", p["t"], re.I) for p in phrases)
