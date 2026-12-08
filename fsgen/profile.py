"""Client details the trial balance cannot supply (company, signatory, directors, ...)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Optional

from .readers.common import norm

CIN_RE = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")
DIN_RE = re.compile(r"^\d{8}$")
UDIN_RE = re.compile(r"^[A-Z0-9]{18}$")


@dataclass
class Person:
    name: str = ""
    din: str = ""


@dataclass
class ClientProfile:
    company: str = ""
    address: str = ""
    city: str = ""
    cin: str = ""
    fy_start: str = ""  # ISO yyyy-mm-dd
    fy_end: str = ""
    # Signatory. Values are always stored, so changing the default later never alters a saved client.
    ca_name: str = ""
    frn: str = ""
    m_no: str = ""
    overrides: dict = field(default_factory=dict)  # {"ca_name": True} when changed for this client
    udin: str = ""  # different for every client; never defaulted
    sign_place: str = ""
    sign_date: str = ""
    directors: list = field(default_factory=lambda: [Person(), Person()])
    shareholders: list = field(default_factory=lambda: ["", ""])
    related_parties: list = field(default_factory=list)
    mapping_overrides: dict = field(default_factory=dict)  # {"Group / Ledger": {"debit": line id, "credit": line id}}

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "ClientProfile":
        p = ClientProfile()
        for k in ("company", "address", "city", "cin", "fy_start", "fy_end", "ca_name", "frn", "m_no",
                  "udin", "sign_place", "sign_date"):
            if isinstance(d.get(k), str):
                setattr(p, k, d[k])
        if isinstance(d.get("overrides"), dict):
            p.overrides = {k: bool(v) for k, v in d["overrides"].items()}
        if isinstance(d.get("directors"), list):
            p.directors = [Person(str(x.get("name", "")), str(x.get("din", ""))) for x in d["directors"] if isinstance(x, dict)]
        if isinstance(d.get("shareholders"), list):
            p.shareholders = [str(x) for x in d["shareholders"]]
        if isinstance(d.get("related_parties"), list):
            p.related_parties = [str(x) for x in d["related_parties"]]
        if isinstance(d.get("mapping_overrides"), dict):
            p.mapping_overrides = {str(k): {"debit": v.get("debit"), "credit": v.get("credit")}
                                   for k, v in d["mapping_overrides"].items() if isinstance(v, dict)}
        return p


def fy_label(start: str, end: str) -> str:
    try:
        a, b = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        return ""
    return f"{a.year}-{str(b.year)[2:]}" if a.year != b.year else str(a.year)


_STATES = {x.lower() for x in (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana",
    "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
    "Mizoram", "Nagaland", "Odisha", "Orissa", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "Uttaranchal", "West Bengal", "Jammu and Kashmir", "Jammu & Kashmir", "Ladakh",
    "Puducherry", "Pondicherry", "Andaman and Nicobar Islands", "Lakshadweep")}


def _city_from_address(lines: list) -> str:
    """The place name just before the PIN code, skipping the state name and bracketed numbers."""
    text = ", ".join(l.strip().rstrip(",") for l in lines if l.strip())
    text = re.sub(r",?\s*India\s*$", "", text, flags=re.I)
    m = re.search(r"\b\d{6}\b", text)
    if not m:
        return ""
    segs = [x.strip() for x in text[:m.start()].rstrip(" -,").split(",") if x.strip()]
    while segs:
        cand = re.sub(r"\(\s*\d+\s*\)", "", segs[-1])        # "Agondh(107)" -> "Agondh"
        cand = re.sub(r"[()]", "", cand).strip(" -")
        if cand.lower() in _STATES or not re.search(r"[A-Za-z]{2}", cand):
            segs.pop()
            continue
        return cand
    return ""


def _clean_holder_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", "", name)).strip()


def prefill(tb, settings: dict, today: Optional[date] = None) -> ClientProfile:
    """Starting values for a new client: from the trial balance where it says something, else defaults."""
    today = today or date.today()
    p = ClientProfile()
    sig = settings.get("signatory", {})
    p.ca_name, p.frn, p.m_no = sig.get("ca_name", ""), sig.get("frn", ""), sig.get("m_no", "")
    p.sign_place = settings.get("last", {}).get("sign_place", "")
    p.sign_date = today.isoformat()
    if tb is not None:
        m = tb.meta
        p.company = m.company or ""
        p.address = ", ".join(a.strip().rstrip(",") for a in m.address)
        p.city = _city_from_address(m.address)
        if m.period_start and m.period_end:
            p.fy_start, p.fy_end = m.period_start.isoformat(), m.period_end.isoformat()
        holders = []
        for r in tb.rows:
            if r.is_group or r.parent is None:
                continue
            if norm(tb.rows[r.parent].name) == "capitalaccount":
                n = _clean_holder_name(r.name)
                if n and not re.search(r"(?i)reserve|surplus|drawing|profit|loss", n):
                    holders.append(n)
        if holders:
            p.shareholders = holders
    return p


def validate_profile(p: ClientProfile) -> list:
    """Items to fix before statements are generated. level 'error' blocks generation."""
    out = []

    def add(field_, level, msg):
        out.append({"field": field_, "level": level, "message": msg})

    for f, label in (("company", "Company name"), ("address", "Address"), ("city", "City")):
        if not getattr(p, f).strip():
            add(f, "error", f"{label} is required.")
    cin = p.cin.strip().upper()
    if not cin:
        add("cin", "error", "CIN is required.")
    elif not CIN_RE.match(cin):
        add("cin", "error", "CIN should be 21 characters, like U12345DL2024PTC123456.")

    try:
        a, b = date.fromisoformat(p.fy_start), date.fromisoformat(p.fy_end)
        if b <= a:
            add("fy_end", "error", "Financial year end must be after the start.")
        elif not (a.month == 4 and a.day == 1 and b.month == 3 and b.day == 31 and b.year == a.year + 1):
            add("fy_end", "warning", "This is not a 1 April to 31 March year. Check the dates.")
    except ValueError:
        add("fy_start", "error", "Financial year start and end dates are required.")

    for f, label in (("ca_name", "CA name"), ("frn", "FRN"), ("m_no", "Membership number")):
        if not getattr(p, f).strip():
            add(f, "error", f"{label} is required. Set the default or change it for this client.")
    if p.m_no.strip() and not re.fullmatch(r"\d{5,6}", p.m_no.strip()):
        add("m_no", "warning", "Membership numbers are usually 5 or 6 digits.")
    udin = p.udin.strip().upper()
    if not udin:
        add("udin", "error", "UDIN is required. It is different for every client.")
    elif not UDIN_RE.match(udin):
        add("udin", "error", "UDIN should be 18 letters and digits.")
    if not p.sign_place.strip():
        add("sign_place", "error", "Place of signing is required.")
    try:
        date.fromisoformat(p.sign_date)
    except ValueError:
        add("sign_date", "error", "Date of signing is required.")

    named = [d for d in p.directors if d.name.strip() or d.din.strip()]
    if not named:
        add("directors", "error", "Add at least one director.")
    for i, d in enumerate(named, 1):
        if not d.name.strip():
            add(f"directors.{i}", "error", f"Director {i}: name is missing.")
        if not DIN_RE.match(d.din.strip()):
            add(f"directors.{i}", "error", f"Director {i}: DIN should be 8 digits.")
    if 0 < len(named) < 2:
        add("directors", "warning", "A private company needs at least two directors.")
    holders = [h for h in p.shareholders if h.strip()]
    if not holders:
        add("shareholders", "error", "Add at least one shareholder.")
    elif len(holders) < 2:
        add("shareholders", "warning", "A private company needs at least two members.")
    return out
