"""PDF invoices made by the belfry itself (docs/sales.md §19; EV-77, SRV-98, SRV-99,
SRV-115…119): the second way of invoicing, next to Odoo.

An order made while its environment's invoicing was "pdf" (``o["invoicing"] == "pdf"``; its
``books`` are "none": nothing ever asks an Odoo for it) gets an invoice drawn here with fpdf2,
for people and organisations alike, with the belfry's own logo:

- a card order: when it is paid (``paid``), mailed as "Your invoice <number>" with the PDF;
- a transfer order: at the checkout (``issue`` from ``sales.wait_for_transfer``), with how to
  pay; the ticket or pass only once an admin marked it paid (EV-76), and no second invoice;
- an order that ends unpaid, or is marked refunded: a credit note (``credit``).

**What was issued never changes.** The number is taken and the document is kept (what it says
as JSON, and the PDF's bytes) in one transaction of the sales store (``Store.issue_document``):
a number is used exactly when its document exists, so the sequence has no gap, and every later
download is the stored bytes, whatever happened since to the settings, the logo, the order or
this code. Numbers: ``<PREFIX>/<YEAR>/<00001>``, one sequence per environment, kind and year
(UTC); credit notes ``<PREFIX>-CN/…``; the test environment ``TEST-<PREFIX>…`` with a TEST band
on the page.

The amounts are the order's own (``sales.lines_of``, ``o["total"]``): never recomputed by
country. A person's unit price has its VAT in it, an organisation's is before VAT, as the order
was made (docs/sales.md §4).
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import re
from pathlib import Path
from typing import Any

from fpdf import FPDF

from .core import Services

log = logging.getLogger(__name__)

FONTS = Path(__file__).parent / "fonts"
PREFIX_RE = re.compile(r"^[A-Z0-9]{1,10}$")
DEFAULT_PREFIX = "INV"
MAIL_KINDS = ("own_invoice", "own_credit")  # the mails that carry one of these documents
INK = (0x11, 0x11, 0x11)
GREY = (0x55, 0x55, 0x5A)
RULE = (0xC7, 0xC7, 0xCC)
SOFT = (0xF4, 0xF4, 0xF6)
ALERT = (0xB4, 0x23, 0x18)
PAGE_W, PAGE_H, EDGE = 210.0, 297.0, 18.0
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
TITLE = {"invoice": "Invoice", "credit": "Credit note"}
TEST_BAND = "TEST · not a real invoice · no real money"
REASONS = {
    "unpaid": "The order ended without a payment: this credit note cancels its invoice.",
    "refunded": "The order was refunded: this credit note cancels its invoice.",
}


# ── settings ────────────────────────────────────────────────────────────────────────────────
def clean_prefix(raw: Any) -> str:
    """The invoice number's prefix as typed: 1–10 capitals and digits; "" for anything else."""
    v = str(raw or "").strip().upper()
    return v if PREFIX_RE.match(v) else ""


def address_lines(raw: Any) -> list[str]:
    """The seller's address: at most four lines of 80 characters."""
    rows = raw if isinstance(raw, list | tuple) else str(raw or "").splitlines()
    out = [" ".join(str(x).split())[:80] for x in rows]
    return [x for x in out if x][:4]


def ready(st: dict[str, Any]) -> bool:
    """An invoice can be drawn: the seller's legal name, an address and a country are set."""
    return bool(st.get("inv_name") and st.get("inv_address") and st.get("inv_country"))


def prefix_of(st: dict[str, Any], env: str, kind: str) -> str:
    base = clean_prefix(st.get("inv_prefix")) or DEFAULT_PREFIX
    return ("TEST-" if env == "test" else "") + base + ("-CN" if kind == "credit" else "")


def own(o: dict[str, Any] | None) -> bool:
    """Whether the order's invoices are the belfry's own PDFs (fixed when it was made)."""
    return (o or {}).get("invoicing") == "pdf"


def current(o: dict[str, Any] | None) -> dict[str, Any]:
    """The order's own invoice of its current round ({} when it has none)."""
    inv = (o or {}).get("pdf_invoice") or {}
    return inv if inv.get("number") else {}


# ── what a document says ────────────────────────────────────────────────────────────────────
def _buyer(o: dict[str, Any]) -> dict[str, Any]:
    from . import sales

    b = o.get("billing") or {}
    town = " ".join(x for x in (b.get("zip"), b.get("city")) if x)
    rows = [b.get("street"), b.get("street2"), town, b.get("region"), b.get("country")]
    return {
        "kind": b.get("kind") or "person",
        "name": b.get("name") or o.get("name") or "",
        "lines": [str(x) for x in rows if x],
        "vat": b.get("vat") or "",
        "email": sales.invoice_address(o),
    }


def _rows(o: dict[str, Any]) -> list[dict[str, Any]]:
    """The order's lines as the invoice prints them: each at its full price, and what a code
    took off as a line of its own under it (as the receipt and Odoo's invoice do, §18.7)."""
    from . import sales

    kind = (o.get("billing") or {}).get("kind") or "person"
    code = (o.get("discount") or {}).get("code") or ""
    out: list[dict[str, Any]] = []
    for x in sales.lines_of(o):
        tot = x["total"]
        count, unit, rate = int(x["count"]), int(x["unit"]), x.get("vat_rate") or 0
        # the same function that priced the order, with nothing taken off
        full = x.get("full") or sales.split(unit * count, rate, 0, kind)
        out.append(
            {
                "text": str(x["name"]) + ("" if x.get("own", True) else " (to give away)"),
                "count": count,
                "unit": unit,
                "rate": float(rate),
                "net": int(full["net"]),
                "vat": int(full["vat"]),
                "gross": int(full["gross"]),
            }
        )
        if int(full["gross"]) != int(tot["gross"]) or int(full["net"]) != int(tot["net"]):
            pct = int(x.get("percent_off") or 0)
            named = x.get("code") or code
            label = f"Discount (code {named})" if named else "Discount"
            if pct and not x.get("off"):
                label = f"Discount {pct}%"
            out.append(
                {
                    "text": label,
                    "count": None,
                    "unit": None,
                    "rate": float(rate),
                    "net": int(tot["net"]) - int(full["net"]),
                    "vat": int(tot["vat"]) - int(full["vat"]),
                    "gross": int(tot["gross"]) - int(full["gross"]),
                }
            )
    return out


def _by_rate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sums: dict[float, list[int]] = {}
    for r in rows:
        s = sums.setdefault(r["rate"], [0, 0])
        s[0] += r["net"]
        s[1] += r["vat"]
    return [{"rate": k, "net": v[0], "vat": v[1]} for k, v in sorted(sums.items())]


def _paid(o: dict[str, Any]) -> dict[str, str] | None:
    paid = o.get("paid") or {}
    if o.get("state") not in ("paid", "active") or not paid:
        return None
    how = "card" if paid.get("how") == "card" else ("transfer" if o.get("pay") == "invoice" else "")
    return {"at": str(paid.get("at") or "")[:10], "how": how}


def document(
    svc: Services, o: dict[str, Any], kind: str = "invoice", reason: str = ""
) -> dict[str, Any]:
    """What the order's invoice (or the credit note of its current invoice) says, from the
    order and the settings as they are now. No number and no date yet: ``Store.issue_document``
    gives them."""
    from . import sales
    from .mailer import Mailer

    env = sales.env_of(o)
    st = sales.settings(svc, env)
    rows = _rows(o)
    tot = o["total"]
    doc: dict[str, Any] = {
        "kind": kind,
        "test": env == "test",
        "currency": st["currency"],
        "community": Mailer(svc.settings).name,
        "seller": {
            "name": st["inv_name"],
            "address": list(st["inv_address"]),
            "country": st["inv_country"],
            "vat": st["inv_vat"],
        },
        "buyer": _buyer(o),
        "order": o["id"],
        "reference": o.get("reference") or sales.reference_of(o["id"]),
        "unit_with_vat": ((o.get("billing") or {}).get("kind") or "person") != "organisation",
        "lines": rows,
        "rates": _by_rate(rows),
        "total": {"net": int(tot["net"]), "vat": int(tot["vat"]), "gross": int(tot["gross"])},
        "paid": None,
        "bank": None,
        "hold_until": None,
        "footer": st["inv_footer"],
    }
    if kind == "credit":
        inv = current(o)
        doc["cancels"] = {"number": inv["number"], "issued": str(inv.get("issued") or "")[:10]}
        doc["reason"] = reason if reason in REASONS else "unpaid"
        for r in rows:  # the same lines, taken back
            for k in ("net", "vat", "gross"):
                r[k] = -r[k]
        doc["rates"] = _by_rate(rows)
        doc["total"] = {k: -v for k, v in doc["total"].items()}
        return doc
    doc["paid"] = _paid(o)
    if doc["paid"] is None:
        doc["hold_until"] = str(o.get("hold_until") or "")[:10] or None
        if sales.bank_ready(svc):
            doc["bank"] = {
                "holder": st["bank_holder"],
                "iban": st["bank_iban"],
                "bic": st["bank_bic"],
            }
    return doc


def sample(svc: Services, env: str = "live") -> dict[str, Any]:
    """The preview's document: a made-up buyer and order, the seller as the settings are (the
    form's own values when PREVIEW passes them). Never anybody's data, never a real number."""
    from . import sales
    from .mailer import Mailer

    st = sales.settings(svc, env)
    year = sales.now().year
    rows = [
        {"text": "Two-week pass", "count": 1, "unit": 20000, "rate": 21.0}
        | {"net": 20000, "vat": 4200, "gross": 24200},
        {"text": "Day pass", "count": 2, "unit": 5000, "rate": 21.0}
        | {"net": 10000, "vat": 2100, "gross": 12100},
    ]
    return {
        "kind": "invoice",
        "test": env == "test",
        "sample": True,
        "number": f"{prefix_of(st, env, 'invoice')}/{year}/00000",
        "issued": sales.iso(sales.now()),
        "currency": st["currency"],
        "community": Mailer(svc.settings).name,
        "seller": {
            "name": st["inv_name"] or "Your legal name",
            "address": list(st["inv_address"]) or ["Your address"],
            "country": st["inv_country"] or "Your country",
            "vat": st["inv_vat"],
        },
        "buyer": {
            "kind": "organisation",
            "name": "Sample Buyer Ltd",
            "lines": ["1 Example Street", "1000 Sampletown", "BE"],
            "vat": "BE0123456789",
            "email": "buyer@example.org",
        },
        "order": "o_sample0000000000",
        "reference": "ORDER SAMP-LE00",
        "unit_with_vat": False,
        "lines": rows,
        "rates": _by_rate(rows),
        "total": {"net": 30000, "vat": 6300, "gross": 36300},
        "paid": None,
        "bank": (
            {"holder": st["bank_holder"], "iban": st["bank_iban"], "bic": st["bank_bic"]}
            if sales.bank_ready(svc)
            else None
        ),
        "hold_until": (sales.today() + dt.timedelta(days=sales.HOLD_DAYS)).isoformat(),
        "footer": st["inv_footer"],
    }


# ── drawing ─────────────────────────────────────────────────────────────────────────────────
def money(c: int, currency: str = "EUR") -> str:
    sign = "−" if c < 0 else ""
    body = f"{abs(int(c)) / 100:,.2f}"
    sym = SYMBOLS.get(currency)
    return f"{sign}{sym}{body}" if sym else f"{sign}{body} {currency}"


def _rate(rate: float) -> str:
    return f"{rate:g}%" if rate else "—"


def _spaced(iban: str) -> str:
    return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))


class _Page:
    """The page being drawn: a cursor and a few ways to put text, all in mm."""

    def __init__(self, doc: dict[str, Any]):
        pdf = FPDF(unit="mm", format="A4")
        pdf.set_auto_page_break(False)
        pdf.set_margin(0)
        pdf.set_compression(True)
        pdf.add_font("Inter", "", str(FONTS / "Inter-Regular.ttf"))
        pdf.add_font("Inter", "B", str(FONTS / "Inter-Bold.ttf"))
        pdf.add_font("InterSB", "", str(FONTS / "Inter-SemiBold.ttf"))
        pdf.set_title(f"{TITLE[doc['kind']]} {doc['number']}")
        pdf.set_author(doc["seller"]["name"])
        pdf.set_creator("Belfry")
        # the document's own date, so the same document is the same bytes
        pdf.set_creation_date(dt.datetime.fromisoformat(doc["issued"]))
        self.pdf, self.doc, self.y = pdf, doc, EDGE
        self.new_page()

    def new_page(self) -> None:
        self.pdf.add_page()
        self.y = EDGE
        if self.doc.get("test") or self.doc.get("sample"):
            words = "SAMPLE · not an invoice" if self.doc.get("sample") else TEST_BAND
            self.pdf.set_fill_color(*ALERT)
            self.pdf.rect(0, 0, PAGE_W, 9, style="F")
            self.text(EDGE, 6.1, words, "B", 9, (255, 255, 255))
            self.y = EDGE + 2

    def font(self, style: str, size: float, color: tuple[int, int, int] = INK) -> None:
        self.pdf.set_font(
            "InterSB" if style == "SB" else "Inter", "B" if style == "B" else "", size
        )
        self.pdf.set_text_color(*color)

    def width(self, text: str, style: str, size: float) -> float:
        self.font(style, size)
        return self.pdf.get_string_width(text)

    def text(
        self,
        x: float,
        baseline: float,
        text: str,
        style: str = "",
        size: float = 9.5,
        color: tuple[int, int, int] = INK,
        right: bool = False,
    ) -> None:
        self.font(style, size, color)
        if right:
            x -= self.pdf.get_string_width(text)
        self.pdf.text(x, baseline, text)

    def wrap(self, text: str, style: str, size: float, room: float) -> list[str]:
        """TEXT in lines no wider than ROOM (a word longer than that is cut)."""
        out, line = [], ""
        for word in str(text).split():
            while self.width(word, style, size) > room and len(word) > 1:
                cut = len(word)
                while cut > 1 and self.width(word[:cut], style, size) > room:
                    cut -= 1
                if line:
                    out.append(line)
                    line = ""
                out.append(word[:cut])
                word = word[cut:]
            trial = f"{line} {word}".strip()
            if line and self.width(trial, style, size) > room:
                out.append(line)
                line = word
            else:
                line = trial
        if line:
            out.append(line)
        return out or [""]

    def rule(self, y: float, x0: float = EDGE, x1: float = PAGE_W - EDGE, w: float = 0.2) -> None:
        self.pdf.set_draw_color(*RULE)
        self.pdf.set_line_width(w)
        self.pdf.line(x0, y, x1, y)

    def room(self, need: float) -> None:
        """A new page when NEED mm don't fit above the footer."""
        if self.y + need > PAGE_H - 30:
            self.new_page()


def _block(p: _Page, x: float, y: float, title: str, name: str, rows: list[str], w: float) -> float:
    p.text(x, y, title.upper(), "SB", 7.5, GREY)
    y += 5.5
    for line in p.wrap(name, "B", 10.5, w):
        p.text(x, y, line, "B", 10.5)
        y += 5
    for row in rows:
        for line in p.wrap(row, "", 9.5, w):
            p.text(x, y, line, "", 9.5, GREY)
            y += 4.6
    return y


# the table's columns: (title, right edge or left edge, aligned right)
_COLS = {
    "text": EDGE,
    "count": 106.0,
    "unit": 132.0,
    "rate": 147.0,
    "vat": 172.0,
    "net": PAGE_W - EDGE,
}


def _table_head(p: _Page, doc: dict[str, Any]) -> None:
    y = p.y
    unit = "Unit price (incl. VAT)" if doc["unit_with_vat"] else "Unit price (excl. VAT)"
    if not doc["total"]["vat"]:
        unit = "Unit price"
    p.text(_COLS["text"], y, "DESCRIPTION", "SB", 7.5, GREY)
    p.text(_COLS["count"], y, "QTY", "SB", 7.5, GREY, right=True)
    p.text(
        _COLS["unit"],
        y - 3.4 if len(unit) > 12 else y,
        unit.split(" (")[0].upper(),
        "SB",
        7.5,
        GREY,
        right=True,
    )
    if " (" in unit:
        p.text(_COLS["unit"], y, "(" + unit.split(" (")[1].upper(), "SB", 6.5, GREY, right=True)
    if doc["total"]["vat"]:
        p.text(_COLS["rate"], y, "VAT", "SB", 7.5, GREY, right=True)
        p.text(_COLS["vat"], y, "VAT AMOUNT", "SB", 7.5, GREY, right=True)
    p.text(
        _COLS["net"],
        y,
        "EXCL. VAT" if doc["total"]["vat"] else "AMOUNT",
        "SB",
        7.5,
        GREY,
        right=True,
    )
    p.rule(y + 2.4, w=0.35)
    p.y = y + 8


def render(doc: dict[str, Any], logo: tuple[bytes, float] | None = None) -> bytes:
    """The PDF of DOC (``document`` with its ``number`` and ``issued``). The same DOC and LOGO
    give the same bytes."""
    cur = doc["currency"]
    p = _Page(doc)
    pdf = p.pdf
    top = p.y
    # the logo and who it is from, the title and the document's own facts
    left = EDGE
    if logo and logo[0]:
        h = 13.0
        w = min(h * (logo[1] or 1.0), 45.0)
        h = w / (logo[1] or 1.0)
        try:
            pdf.image(io.BytesIO(logo[0]), x=EDGE, y=top, w=w, h=h)
            left = EDGE + w + 4
        except Exception as exc:  # noqa: BLE001 — an invoice goes out without a logo
            log.info("invoices: the logo was not drawn: %s", type(exc).__name__)
    for i, line in enumerate(p.wrap(doc["community"], "B", 13, 80 - (left - EDGE))[:2]):
        p.text(left, top + 8.2 + i * 5.6, line, "B", 13)
    right = PAGE_W - EDGE
    p.text(right, top + 6.5, TITLE[doc["kind"]], "B", 20, right=True)
    facts = [("Number", doc["number"]), ("Date", doc["issued"][:10])]
    if doc["kind"] == "credit":
        facts.append(("Cancels invoice", doc["cancels"]["number"]))
    facts.append(("Order", doc["reference"]))
    y = top + 13.5
    for label, value in facts:
        p.text(right, y, value, "SB", 9.5, right=True)
        p.text(right - p.width(value, "SB", 9.5) - 2.5, y, label, "", 9.5, GREY, right=True)
        y += 4.9
    p.y = max(y, top + 22) + 8
    # who sells, who buys
    s, b = doc["seller"], doc["buyer"]
    srows = [*s["address"], s["country"]] + (
        [f"VAT / company number: {s['vat']}"] if s["vat"] else []
    )
    brows = list(b["lines"]) + ([f"VAT / tax id: {b['vat']}"] if b["vat"] else [])
    if b["email"]:
        brows.append(b["email"])
    y0 = p.y
    ya = _block(p, EDGE, y0, "From", s["name"], srows, 78)
    yb = _block(p, 112, y0, "Billed to", b["name"], brows, 80)
    p.y = max(ya, yb) + 9
    # the lines
    _table_head(p, doc)
    for r in doc["lines"]:
        words = p.wrap(r["text"], "", 9.5, _COLS["count"] - 14 - EDGE)
        p.room(len(words) * 4.8 + 4)
        if p.y <= EDGE + 3:
            _table_head(p, doc)
        y = p.y
        for i, line in enumerate(words):
            p.text(_COLS["text"], y + i * 4.8, line, "", 9.5)
        if r["count"] is not None:
            p.text(_COLS["count"], y, str(r["count"]), "", 9.5, right=True)
            p.text(_COLS["unit"], y, money(r["unit"], cur), "", 9.5, right=True)
        if doc["total"]["vat"]:
            p.text(_COLS["rate"], y, _rate(r["rate"]), "", 9.5, GREY, right=True)
            p.text(_COLS["vat"], y, money(r["vat"], cur), "", 9.5, GREY, right=True)
            p.text(_COLS["net"], y, money(r["net"], cur), "", 9.5, right=True)
        else:
            p.text(_COLS["net"], y, money(r["gross"], cur), "", 9.5, right=True)
        p.y = y + (len(words) - 1) * 4.8 + 3
        p.rule(p.y)
        p.y += 5.6
    # the totals
    tot = doc["total"]
    rows: list[tuple[str, str, bool]] = []
    if tot["vat"]:
        rows.append(("Total excl. VAT", money(tot["net"], cur), False))
        for x in doc["rates"]:
            if x["vat"]:
                rows.append((f"VAT {_rate(x['rate'])}", money(x["vat"], cur), False))
    word = "Total" if doc["kind"] == "invoice" else "Total credited"
    rows.append((word + (" incl. VAT" if tot["vat"] else ""), money(tot["gross"], cur), True))
    p.room(len(rows) * 5.6 + 8)
    p.y += 1
    for label, value, strong in rows:
        if strong:
            p.rule(p.y - 4.2, x0=120, w=0.35)
            p.y += 1.6
        p.text(_COLS["vat"], p.y, label, "B" if strong else "", 11 if strong else 9.5, right=True)
        p.text(right, p.y, value, "B" if strong else "", 11 if strong else 9.5, right=True)
        p.y += 6.4 if strong else 5.6
    p.y += 6
    # paid, or how to pay; a credit note says why
    notes: list[tuple[str, str]] = []
    if doc["kind"] == "credit":
        notes.append(("", REASONS[doc.get("reason") or "unpaid"]))
        was = doc["cancels"]
        notes.append(("", f"It cancels invoice {was['number']} of {was['issued']} in full."))
    elif doc["paid"]:
        how = {"card": " by card", "transfer": " by bank transfer"}.get(doc["paid"]["how"], "")
        notes.append(("", f"Paid on {doc['paid']['at']}{how}. Nothing left to pay."))
    else:
        notes.append(
            (
                "",
                f"To pay: {money(tot['gross'], cur)}"
                + (f", by {doc['hold_until']}." if doc["hold_until"] else "."),
            )
        )
        bank = doc.get("bank")
        if bank:
            notes.append(("Account holder", bank["holder"]))
            notes.append(("IBAN", _spaced(bank["iban"])))
            if bank.get("bic"):
                notes.append(("BIC", bank["bic"]))
            notes.append(("Communication", doc["reference"]))
    h = 7 + len(notes) * 5.2
    p.room(h + 4)
    pdf.set_fill_color(*SOFT)
    pdf.rect(EDGE, p.y - 5, PAGE_W - 2 * EDGE, h, style="F", round_corners=True, corner_radius=2)
    y = p.y + 0.6
    for label, value in notes:
        if label:
            p.text(EDGE + 5, y, label, "", 9.5, GREY)
            p.text(EDGE + 38, y, value, "SB", 9.5)
        else:
            p.text(EDGE + 5, y, value, "SB", 9.5)
        y += 5.2
    p.y = y + 6
    # the foot of every page: the community's own line, the seller, the page
    pages = pdf.pages_count
    for n in range(1, pages + 1):
        pdf.page = n
        fy = PAGE_H - 17
        p.rule(fy - 4.5)
        if doc["footer"]:
            for i, line in enumerate(p.wrap(doc["footer"], "", 8, PAGE_W - 2 * EDGE)[:2]):
                p.text(EDGE, fy + i * 3.9, line, "", 8, GREY)
        legal = " · ".join(x for x in (s["name"], s["vat"]) if x)
        p.text(EDGE, PAGE_H - 8, legal[:110], "", 7.5, GREY)
        p.text(
            right, PAGE_H - 8, f"{doc['number']} · page {n} of {pages}", "", 7.5, GREY, right=True
        )
    return bytes(pdf.output())


def _logo(svc: Services) -> tuple[bytes, float] | None:
    """The belfry's own logo (SRV-99), as the printed cards find it: the one an admin set in
    the branding, else the theme folder's, else the default mark in the belfry's colours."""
    try:
        from . import cardspdf

        return cardspdf.logo(svc)
    except Exception as exc:  # noqa: BLE001 — never a reason to hold an invoice back
        log.info("invoices: no logo: %s", type(exc).__name__)
        return None


def preview(svc: Services, env: str = "live") -> bytes:
    """The console's "Preview": a sample invoice with the settings as saved. Nothing is kept."""
    return render(sample(svc, env), _logo(svc))


def filename(number: str, kind: str = "invoice") -> str:
    safe = re.sub(r"[^A-Za-z0-9-]+", "-", number).strip("-")
    return f"{TITLE.get(kind, 'Invoice')} {safe}.pdf"


# ── issuing ─────────────────────────────────────────────────────────────────────────────────
def _issue(svc: Services, o: dict[str, Any], kind: str, reason: str = "") -> dict[str, Any]:
    """The order's document of KIND for its current round: the one issued already, else a new
    one (numbered, drawn and kept in one transaction). Returns its row without the bytes."""
    from . import sales

    st = sales.store(svc)
    env = sales.env_of(o)
    rnd = int(o.get("invoice_round") or 1)
    got = st.document_for(o["id"], rnd, kind)
    if got is not None:
        return got
    doc = document(svc, o, kind, reason)
    logo = _logo(svc)  # fetched before the transaction: nothing waits on the network inside it
    issued = sales.now()
    prefix = prefix_of(sales.settings(svc, env), env, kind)

    def build(number: str) -> tuple[dict[str, Any], bytes]:
        full = {**doc, "number": number, "issued": sales.iso(issued)}
        return full, render(full, logo)

    row = st.issue_document(env, kind, prefix, issued, o["id"], rnd, build)
    log.info("sales: order %s: %s %s issued", o["id"], TITLE[kind].lower(), row["number"])
    return row


def issue(svc: Services, o: dict[str, Any]) -> dict[str, Any]:
    """The order's invoice, issued once per round and written on the order (``pdf_invoice``:
    number, issued, round, and whether it was paid when issued). Under the order's lock."""
    from . import sales

    st = sales.store(svc)
    with sales._order_lock(o["id"]):
        o = st.order(o["id"]) or o
        if not own(o) or not o["total"]["gross"]:
            return {}
        inv = current(o)
        if inv:
            return inv
        row = _issue(svc, o, "invoice")
        inv = {
            "number": row["number"],
            "issued": row["issued"],
            "round": row["round"],
            "paid_when_issued": o["state"] in ("paid", "active"),
        }
        st.update(o["id"], pdf_invoice=inv)
        return inv


def paid(svc: Services, o: dict[str, Any]) -> None:
    """The order is paid. A card order gets its invoice now, mailed with its PDF; one that had
    its invoice already (a transfer) gets no second one. Never raises: a paid order opens
    whatever happens here, and the tick (``round_``) comes back to it."""
    from . import sales, salesmail

    if not own(o) or not o["total"]["gross"]:
        return
    try:
        had = bool(current(sales.store(svc).order(o["id"]) or o))
        inv = issue(svc, o)
        if inv and not had:
            salesmail.queue(
                svc, "own_invoice", f"{o['id']}:{inv['round']}", sales.invoice_address(o)
            )
    except Exception as exc:  # noqa: BLE001 — the tick tries again
        log.warning("sales: order %s: its invoice waits: %s", o["id"], type(exc).__name__)


def for_transfer(svc: Services, o: dict[str, Any]) -> None:
    """A transfer order at the checkout: its invoice, with how to pay, mailed with its PDF."""
    from . import sales, salesmail

    inv = issue(svc, o)
    if inv:
        salesmail.queue(svc, "own_invoice", f"{o['id']}:{inv['round']}", sales.invoice_address(o))


def credit(svc: Services, o: dict[str, Any], reason: str) -> dict[str, Any]:
    """A credit note for the order's current invoice (it ended unpaid, or was refunded), once;
    mailed to where the invoice went. {} when there is nothing to credit."""
    from . import sales, salesmail

    st = sales.store(svc)
    with sales._order_lock(o["id"]):
        o = st.order(o["id"]) or o
        inv = current(o)
        if not inv or inv.get("credited"):
            return {}
        row = _issue(svc, o, "credit", reason)
        inv = {
            **inv,
            "credited": True,
            "credit_number": row["number"],
            "credit_issued": row["issued"],
        }
        st.update(o["id"], pdf_invoice=inv)
    salesmail.queue(svc, "own_credit", f"{o['id']}:{inv['round']}", sales.invoice_address(o))
    return inv


def to_credit(o: dict[str, Any]) -> bool:
    """An own invoice that stands (no credit note yet)."""
    inv = current(o)
    return bool(inv) and not inv.get("credited")


def round_(svc: Services) -> None:
    """The tick: what an order of this kind is still owed. A paid one without its invoice (the
    issue failed when it was paid), a refunded one without its credit note."""
    from . import sales

    for o in sales.store(svc).orders(("paid", "active")):
        if not own(o) or not o["total"]["gross"]:
            continue
        if not current(o):
            paid(svc, o)
        elif o.get("refunded") and to_credit(o):
            try:
                credit(svc, o, "refunded")
            except Exception as exc:  # noqa: BLE001 — next round
                log.warning(
                    "sales: order %s: its credit note waits: %s", o["id"], type(exc).__name__
                )


# ── reading ─────────────────────────────────────────────────────────────────────────────────
def pdf_of(svc: Services, o: dict[str, Any], kind: str = "invoice") -> tuple[str, bytes] | None:
    """(file name, the stored PDF) of the order's current invoice, or of its credit note."""
    from . import sales

    inv = current(o)
    number = inv.get("credit_number") if kind == "credit" else inv.get("number")
    if not number:
        return None
    row = sales.store(svc).document(number)
    if row is None:
        return None
    return filename(number, kind), row["pdf"]


def token(svc: Services, oid: str) -> str:
    from . import sales

    return sales.hmac_sign(svc, "invoice-pdf:" + oid)


def url(svc: Services, oid: str) -> str:
    """Where the buyer's page gets the PDF: the order's pay page address with a token that
    only the order's own (signed) answer carries."""
    from . import sales

    return f"{sales.pay_url(svc, oid)}/invoice.pdf?t={token(svc, oid)}"


def numbers(o: dict[str, Any]) -> list[tuple[str, str]]:
    """Every (kind, number) the order ever got: its current invoice and credit note, then the
    ones of earlier rounds (an order paid after it ended). For the console's row."""
    out: list[tuple[str, str]] = []
    for inv in [current(o), *reversed(o.get("history") or [])]:
        if not inv or not inv.get("number") or inv.get("move_id"):
            continue
        if "round" not in inv:
            continue  # an Odoo invoice of before
        out.append(("invoice", inv["number"]))
        if inv.get("credit_number"):
            out.append(("credit", inv["credit_number"]))
    return out


__all__ = [
    "MAIL_KINDS",
    "clean_prefix",
    "credit",
    "current",
    "document",
    "for_transfer",
    "issue",
    "own",
    "paid",
    "pdf_of",
    "preview",
    "ready",
    "render",
    "round_",
    "to_credit",
    "url",
]
