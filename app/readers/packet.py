"""One PDF, several documents. Works out which pages belong together, and says so when it can't tell.

Every page keeps the number it has in the original file. Nothing is decided here about paying.
"""
import re

from . import fields

SUPPORT = ("delivery note", "other")


def _look(n, phrases):
    """What one page says about itself."""
    text = " ".join(p["t"] for p in phrases)
    outside = [p for p in phrases if not any(p is h for h in fields._header(phrases).values())]
    find = lambda name: (fields._find(outside, *fields.LABELS[name], "text") or {}).get("value", "").upper() or None  # noqa: E731
    kind, number = fields.title_kind(phrases), find("number")
    if not number and (m := re.search(rf"\binvoice\s+(?:no\.?\s*)?({fields.CODE})\b.{{0,20}}\bpage\s*\d", text, re.I)):
        number = m[1].upper()
    if kind == "credit note":
        number = fields.credit(phrases, dict(fields={}))["number"]
    replaces = re.search(rf"(?:replaces|corrects|supersedes)\s+(?:invoice\s+)?({fields.CODE})", text, re.I)
    return dict(page=n, kind=kind, number=number, po=find("po"), delivery=find("delivery"), replaces=replaces and replaces[1].upper(), words=len(text.split()),
                table=bool(fields._header(phrases)), total=bool(fields._find(outside, *fields.LABELS["total"], "text")),
                goes_on=bool(re.search(r"\bpage\s*[2-9]\d*\s*(?:of|/)|continued from", text, re.I)))


def split(phrases, pages, answers=None):
    """None for an ordinary file. Otherwise {"parts": [...], "doubts": [page, ...]}, where a part is
    {kind, number, pages, po, delivery, replaces, support: [{page, kind, number}]}."""
    if pages < 2:
        return None
    parts, loose, answers = [], [], answers or {}
    start = lambda p, kind: parts.append(dict(kind=kind, number=p["number"], pages=[p["page"]], po=p["po"], delivery=p["delivery"], replaces=p["replaces"], total=p["total"], support=[]))  # noqa: E731
    for n in range(1, pages + 1):
        p = _look(n, [x for x in phrases if x["page"] == n])
        last = parts[-1] if parts else None
        if answers.get(str(n)) == "own":
            start(p, p["kind"] if p["kind"] not in (None, *SUPPORT) else "invoice")
        elif p["words"] < 3 or p["kind"] == "delivery note":
            loose.append(dict(p, kind=p["kind"] or "other"))
        elif p["kind"]:
            last["pages"].append(n) if last and last["kind"] == p["kind"] and p["goes_on"] else start(p, p["kind"])
        elif p["number"]:
            same = next((x for x in parts if x["number"] == p["number"] and x["kind"] == "invoice"), None)
            if same:
                same["pages"].append(n)
                same.update({k: same[k] or p[k] for k in ("po", "delivery", "replaces", "total")})
            else:
                start(p, "invoice")
        elif last and (p["goes_on"] or (p["total"] and not last["total"] and not p["table"])):
            last["pages"].append(n)
            last["total"] = last["total"] or p["total"]
        else:
            loose.append(dict(p, kind="other" if not (p["table"] or p["total"]) else "unclear"))
    if not parts or (len(parts) == 1 and not any(p["kind"] == "delivery note" for p in loose)):
        return None                                 # one document, however many pages it has
    doubts = []
    for p in loose:
        bills = [x for x in parts if x["kind"] == "invoice"]
        told = next((x for x in parts if answers.get(str(p["page"])) == f"with:{x['pages'][0]}"), None)
        named = next((x for x in bills if (p["number"] and x["number"] == p["number"]) or (p["delivery"] and x["delivery"] == p["delivery"])), None)
        by_order = [x for x in bills if p["po"] and x["po"] == p["po"]]
        home = told or named or (parts[0] if len(parts) == 1 else None) or (by_order[0] if len(by_order) == 1 else None)
        if not home and p["kind"] == "other" and p["words"] >= 3:        # plain text, such as terms, goes with what came before
            home = next((x for x in reversed(parts) if x["pages"][0] < p["page"]), None)
        if home and (p["kind"] == "unclear"):
            home["pages"] = sorted({*home["pages"], p["page"]})
        elif home:
            home["support"].append(dict(page=p["page"], kind=p["kind"], number=p["delivery"] if p["kind"] == "delivery note" else None))
        elif answers.get(str(p["page"])) != "skip" and p["words"] >= 3:
            doubts.append(p["page"])
    return dict(parts=parts, doubts=doubts, left_out=[p["page"] for p in loose if answers.get(str(p["page"])) == "skip" or p["words"] < 3])


def name(part):
    return f"{part['kind'].capitalize()} {part['number']}" if part["number"] else f"The {part['kind']} on page {part['pages'][0]}"


def question(found):
    """Ask about one unclear page at a time."""
    page = found["doubts"][0]
    options = [dict(value=f"with:{p['pages'][0]}", label=f"Part of {p['number'] or name(p)}", detail=f"The {p['kind']} on page {p['pages'][0]}") for p in found["parts"]]
    options += [dict(value="own", label="A separate document", detail="Check it on its own."), dict(value="skip", label="Leave it out", detail="It isn't needed. It stays in the original file.")]
    return dict(id=f"page:{page}", page=page, text=f"What does page {page} belong to?", options=options)
