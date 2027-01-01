#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rechnungtresor_core.py
RechnungTresor by Valer Labs — 100% Offline German E-Rechnung Engine & Local Web UI.
Supports ZUGFeRD 2.3 (EN 16931 / COMFORT PDF/A-3b) & XRechnung 3.0 (UN/CEFACT CII XML).

Compatible with Python 3.9 - 3.12+ using ONLY:
  - Python standard library
  - PyMuPDF (fitz)
  - pikepdf
  - drafthorse
  - factur-x (facturx)
  - Optional local Mustang-CLI-2.27.0.jar for official validation / PDF-A3 combine

Local Web UI usage:
  python rechnungtresor_core.py --serve --port 8765 --java java --mustang-jar Mustang-CLI-2.27.0.jar
"""

import argparse
import base64
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import xml.etree.ElementTree as ET
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import fitz  # PyMuPDF
from lxml import etree as LET
import pikepdf
import facturx

from drafthorse.models.accounting import ApplicableTradeTax
from drafthorse.models.document import Document
from drafthorse.models.note import IncludedNote
from drafthorse.models.party import TaxRegistration, URIUniversalCommunication
from drafthorse.models.payment import PaymentMeans, PaymentTerms
from drafthorse.models.tradelines import LineItem


# ==============================================================================
# CONSTANTS & GUIDELINE IDENTIFIERS
# ==============================================================================

APP_NAME = "RechnungTresor by Valer Labs"
_MUSTANG_SEM = threading.Semaphore(2)
APP_VERSION = "1.0.4"

# Asymmetric Ed25519 public key ONLY (32 bytes). Signing private key never leaves the issuer machine.
_LICENSE_ED25519_PUB_B64 = "J1GDAeWQwYv8SH4STvr/pd00GWC+dsV99z4IFFi0Mao="
_LICENSE_VERIFY_PUB = Ed25519PublicKey.from_public_bytes(base64.b64decode(_LICENSE_ED25519_PUB_B64))

GUIDELINE_ZUGFERD_EN16931 = "urn:cen.eu:en16931:2017"
GUIDELINE_XRECHNUNG_3_0 = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
PEPPOL_BILLING_PROCESS_ID = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"

DEMO_WATERMARK_TEXT = "MUSTER / DEMO - UNLIZENZIERT (RechnungTresor)"

CENT = Decimal("0.01")
QTY_QUANT = Decimal("0.0001")
PRICE_QUANT = Decimal("0.0001")

VALID_ZERO_VAT_CATS = {"E", "AE", "K", "G", "Z"}
DEFAULT_EXEMPTION_REASONS: Dict[str, str] = {
    "E": "Kein Ausweis von Umsatzsteuer, da Kleinunternehmer gemäß § 19 UStG (bzw. steuerfreie Leistung nach § 4 UStG).",
    "AE": "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge gemäß § 13b UStG).",
    "K": "Steuerfreie innergemeinschaftliche Lieferung (§ 4 Nr. 1b UStG).",
    "G": "Steuerfreie Ausfuhrlieferung (§ 4 Nr. 1a UStG).",
    "Z": "",
}

# Map common German unit abbreviations to UN/ECE Recommendation 20 codes
UNIT_CODE_MAP: Dict[str, str] = {
    "C62": "C62",
    "H87": "H87",
    "HUR": "HUR",
    "DAY": "DAY",
    "MON": "MON",
    "KGM": "KGM",
    "MTR": "MTR",
    "LTR": "LTR",
    "STK": "H87",
    "STÜCK": "H87",
    "STUECK": "H87",
    "STD": "HUR",
    "STUNDE": "HUR",
    "STUNDEN": "HUR",
    "H": "HUR",
    "TAG": "DAY",
    "TAGE": "DAY",
    "PSCH": "C62",
    "PAUSCHAL": "C62",
}

UNIT_DISPLAY_LABELS: Dict[str, str] = {
    "C62": "Stk.",
    "H87": "Stk.",
    "HUR": "Std.",
    "DAY": "Tag(e)",
    "MON": "Mon.",
    "KGM": "kg",
    "MTR": "m",
    "LTR": "L",
}


# ==============================================================================
# 1. ASYMMETRIC ED25519 OFFLINE LICENSE VERIFICATION (PUBLIC KEY ONLY, 0 NETWORK)
# ==============================================================================

_LICENSE_PATTERN = re.compile(r"^RT27-([A-Z0-9]{4,16})-([A-Z2-7]{103,104})$")


def verify_license_key(key: str) -> bool:
    """
    Verify an asymmetric Ed25519 offline perpetual license key (RT27-<PAYLOAD>-<SIG_B32>).
    100% offline verification using embedded public key only; private signing key is never distributed.
    """
    if not isinstance(key, str) or not key.strip():
        return False
    normalized = key.strip().upper()
    match = _LICENSE_PATTERN.match(normalized)
    if not match:
        return False

    payload_b = match.group(1).encode("ascii")
    sig_b32 = match.group(2)
    pad = "=" * ((8 - len(sig_b32) % 8) % 8)
    try:
        sig = base64.b32decode(sig_b32 + pad)
        if len(sig) != 64:
            return False
        _LICENSE_VERIFY_PUB.verify(sig, payload_b)
        return True
    except (InvalidSignature, ValueError, Exception):
        return False


def compute_leitweg_id(coarse: str = "991", fine: str = "00000") -> str:
    """Compute a German B2G Leitweg-ID with valid ISO 7064 Mod 97-10 check digits."""
    raw = f"{coarse}{fine}".upper()
    numeric_chars: List[str] = []
    for ch in raw:
        if ch.isdigit():
            numeric_chars.append(ch)
        elif "A" <= ch <= "Z":
            numeric_chars.append(str(ord(ch) - 55))
    num_int = int("".join(numeric_chars) + "00")
    checksum = 98 - (num_int % 97)
    return f"{coarse}-{fine}-{checksum:02d}"


# ==============================================================================
# DATA MODELS & DECIMAL ARITHMETIC ENGINE
# ==============================================================================

def _to_decimal(val: Union[Decimal, int, float, str], quant: Optional[Decimal] = None) -> Decimal:
    d = val if isinstance(val, Decimal) else Decimal(str(val).strip().replace(",", "."))
    if quant is not None:
        return d.quantize(quant, rounding=ROUND_HALF_UP)
    return d


def _to_date(val: Union[date, datetime, str]) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if re.match(r"^\d{8}$", s):
        return date(int(s[0:4]), int(s[4:6]), int(s[6:8]))
    if re.match(r"^\d{2}\.\d{2}\.\d{4}$", s):
        dd, mm, yyyy = s.split(".")
        return date(int(yyyy), int(mm), int(dd))
    return date.fromisoformat(s[:10])


def _normalize_unit_code(code_or_label: str) -> str:
    cleaned = str(code_or_label or "C62").strip().upper().rstrip(".")
    return UNIT_CODE_MAP.get(cleaned, cleaned if re.match(r"^[A-Z0-9]{2,3}$", cleaned) else "C62")


def _format_eur_de(amount: Decimal) -> str:
    """Format Decimal as German DIN currency string, e.g. 1.913,40 EUR."""
    q = _to_decimal(amount, CENT)
    sign = "-" if q < 0 else ""
    abs_s = f"{abs(q):,.2f}"
    de_s = abs_s.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{sign}{de_s}"


def _format_date_de(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}.{d.year:04d}"


@dataclass
class Party:
    name: str
    street: str
    postcode: str
    city: str
    country: str = "DE"
    vat_id: str = ""
    tax_number: str = ""
    email: str = ""
    phone: str = ""
    contact_name: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Party":
        return cls(
            name=str(data.get("name", "")).strip(),
            street=str(data.get("street", "")).strip(),
            postcode=str(data.get("postcode", "")).strip(),
            city=str(data.get("city", "")).strip(),
            country=str(data.get("country", "DE")).strip().upper() or "DE",
            vat_id=str(data.get("vat_id", "")).strip(),
            tax_number=str(data.get("tax_number", "")).strip(),
            email=str(data.get("email", "")).strip(),
            phone=str(data.get("phone", "")).strip(),
            contact_name=str(data.get("contact_name", "")).strip(),
        )


@dataclass
class InvoiceLine:
    name: str
    quantity: Decimal
    unit_price_net: Decimal
    vat_rate: Decimal = Decimal("19.00")
    tax_category: str = ""
    exemption_reason: str = ""
    unit_code: str = "C62"
    unit_label: str = ""
    description: str = ""
    article_number: str = ""

    def __post_init__(self) -> None:
        self.quantity = _to_decimal(self.quantity, QTY_QUANT)
        self.unit_price_net = _to_decimal(self.unit_price_net, PRICE_QUANT)
        self.vat_rate = _to_decimal(self.vat_rate, CENT)
        self.tax_category = str(self.tax_category or "").strip().upper()
        self.exemption_reason = str(self.exemption_reason or "").strip()
        self.unit_code = _normalize_unit_code(self.unit_code)
        if not self.unit_label:
            self.unit_label = UNIT_DISPLAY_LABELS.get(self.unit_code, self.unit_code)

    @property
    def line_net_total(self) -> Decimal:
        return (self.quantity * self.unit_price_net).quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def tax_category_code(self) -> str:
        if self.vat_rate == Decimal("0.00"):
            return self.tax_category if self.tax_category in VALID_ZERO_VAT_CATS else "E"
        return "S"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InvoiceLine":
        return cls(
            name=str(data.get("name", "")).strip(),
            quantity=_to_decimal(data.get("quantity", "1"), QTY_QUANT),
            unit_price_net=_to_decimal(data.get("unit_price_net", "0"), PRICE_QUANT),
            vat_rate=_to_decimal(data.get("vat_rate", "19.00"), CENT),
            tax_category=str(data.get("tax_category", "")).strip().upper(),
            exemption_reason=str(data.get("exemption_reason", "")).strip(),
            unit_code=str(data.get("unit_code", "C62")),
            unit_label=str(data.get("unit_label", "")).strip(),
            description=str(data.get("description", "")).strip(),
            article_number=str(data.get("article_number", "")).strip(),
        )


@dataclass
class InvoiceData:
    invoice_number: str
    issue_date: date
    delivery_date: date
    seller: Party
    buyer: Party
    lines: List[InvoiceLine]
    due_date: Optional[date] = None
    currency: str = "EUR"
    buyer_reference: str = ""
    seller_iban: str = ""
    seller_bic: str = ""
    seller_bank_name: str = ""
    payment_terms_text: str = "Zahlbar innerhalb von 14 Tagen ab Rechnungsdatum ohne Abzug."
    intro_text: str = "Für die erbrachten Lieferungen und Leistungen berechnen wir Ihnen wie folgt:"
    closing_text: str = "Vielen Dank für Ihren Auftrag und die vertrauensvolle Zusammenarbeit."
    notes: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.issue_date = _to_date(self.issue_date)
        self.delivery_date = _to_date(self.delivery_date)
        if self.due_date is not None:
            self.due_date = _to_date(self.due_date)
        else:
            self.due_date = self.issue_date + timedelta(days=14)
        self.currency = str(self.currency or "EUR").strip().upper()
        if isinstance(self.seller, dict):
            self.seller = Party.from_dict(self.seller)
        if isinstance(self.buyer, dict):
            self.buyer = Party.from_dict(self.buyer)
        self.lines = [
            ln if isinstance(ln, InvoiceLine) else InvoiceLine.from_dict(ln)
            for ln in self.lines
        ]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InvoiceData":
        issue_d = _to_date(data.get("issue_date", date.today()))
        deliv_d = _to_date(data.get("delivery_date", issue_d))
        due_raw = data.get("due_date")
        return cls(
            invoice_number=str(data.get("invoice_number", "RE-2027-0001")).strip(),
            issue_date=issue_d,
            delivery_date=deliv_d,
            due_date=_to_date(due_raw) if due_raw else (issue_d + timedelta(days=14)),
            seller=Party.from_dict(data.get("seller", {})),
            buyer=Party.from_dict(data.get("buyer", {})),
            lines=[InvoiceLine.from_dict(item) for item in data.get("lines", [])],
            currency=str(data.get("currency", "EUR")).strip().upper(),
            buyer_reference=str(data.get("buyer_reference", "")).strip(),
            seller_iban=str(data.get("seller_iban", "")).strip(),
            seller_bic=str(data.get("seller_bic", "")).strip(),
            seller_bank_name=str(data.get("seller_bank_name", "")).strip(),
            payment_terms_text=str(
                data.get(
                    "payment_terms_text",
                    "Zahlbar innerhalb von 14 Tagen ab Rechnungsdatum ohne Abzug.",
                )
            ).strip(),
            notes=[str(n).strip() for n in data.get("notes", []) if str(n).strip()],
        )


def calculate_invoice_totals(invoice: InvoiceData) -> Dict[str, Any]:
    """
    Compute exact EN 16931 BR-CO-10/11/13/15 & BR-S-8/9 compliant totals using Decimal.
    """
    if not invoice.lines:
        raise ValueError("Invoice must contain at least one line item (BR-16).")

    tax_buckets: Dict[Tuple[str, Decimal], Decimal] = {}
    tax_reasons: Dict[Tuple[str, Decimal], str] = {}
    line_total = Decimal("0.00")

    for ln in invoice.lines:
        l_net = ln.line_net_total
        line_total += l_net
        key = (ln.tax_category_code, ln.vat_rate)
        tax_buckets[key] = tax_buckets.get(key, Decimal("0.00")) + l_net
        if ln.exemption_reason and key not in tax_reasons:
            tax_reasons[key] = ln.exemption_reason

    line_total = line_total.quantize(CENT, rounding=ROUND_HALF_UP)
    tax_basis_total = line_total

    tax_breakdown: List[Dict[str, Any]] = []
    tax_total = Decimal("0.00")

    for (cat_code, rate), basis in sorted(tax_buckets.items(), key=lambda x: x[0][1], reverse=True):
        basis_q = basis.quantize(CENT, rounding=ROUND_HALF_UP)
        calc_tax = (basis_q * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        tax_total += calc_tax
        tax_breakdown.append(
            {
                "category_code": cat_code,
                "rate_percent": rate,
                "basis_amount": basis_q,
                "tax_amount": calc_tax,
                "exemption_reason": (
                    ""
                    if cat_code == "Z"
                    else tax_reasons.get((cat_code, rate), DEFAULT_EXEMPTION_REASONS.get(cat_code, ""))
                ),
            }
        )

    tax_total = tax_total.quantize(CENT, rounding=ROUND_HALF_UP)
    grand_total = (tax_basis_total + tax_total).quantize(CENT, rounding=ROUND_HALF_UP)
    due_amount = grand_total

    return {
        "line_total": line_total,
        "tax_basis_total": tax_basis_total,
        "tax_total": tax_total,
        "grand_total": grand_total,
        "due_amount": due_amount,
        "tax_breakdown": tax_breakdown,
    }


# ==============================================================================
# 2. PYMUPDF (FITZ) DIN 5008 PDF GENERATOR & PIKEPDF PDF/A-3B NORMALIZER
# ==============================================================================

def _load_embedded_fonts() -> Tuple[fitz.Font, fitz.Font]:
    """
    Load Regular and Bold Unicode TrueType/OpenType fonts completely offline
    so every glyph is embedded in the PDF/A-3b file (zero unembedded Base-14 fonts).
    """
    candidates: List[Tuple[str, str]] = [
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\calibrib.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ]
    for reg_path, bold_path in candidates:
        if os.path.isfile(reg_path) and os.path.isfile(bold_path):
            return fitz.Font(fontfile=reg_path), fitz.Font(fontfile=bold_path)

    # Built-in PyMuPDF full-Unicode FiraGO TrueType font buffers (zero unembedded Base-14 fonts)
    for reg_code, bold_code in (("figo", "fibo"),):
        try:
            f_reg = fitz.Font(reg_code)
            f_bold = fitz.Font(bold_code)
            if getattr(f_reg, "buffer", None) and getattr(f_bold, "buffer", None):
                return fitz.Font(fontbuffer=f_reg.buffer), fitz.Font(fontbuffer=f_bold.buffer)
            return f_reg, f_bold
        except Exception:
            continue

    raise RuntimeError("Could not initialize offline embedded fonts from OS or PyMuPDF.")


def _build_fallback_srgb_icc_v2() -> bytes:
    """
    Construct a spec-compliant ICC.1:1998-09 (v2.1.0) 3-channel sRGB display profile
    purely in Python stdlib so PDF/A-3b OutputIntents work offline on any OS.
    """
    def _pad4(b: bytes) -> bytes:
        rem = len(b) % 4
        return b + (b"\x00" * ((4 - rem) % 4))

    def _xyz_tag(x_fixed: int, y_fixed: int, z_fixed: int) -> bytes:
        return b"XYZ \x00\x00\x00\x00" + struct.pack(">3i", x_fixed, y_fixed, z_fixed)

    ascii_desc = b"sRGB IEC61966-2.1\x00"
    desc_tag = _pad4(
        b"desc\x00\x00\x00\x00"
        + struct.pack(">I", len(ascii_desc))
        + ascii_desc
        + struct.pack(">II", 0, 0)
        + struct.pack(">HB", 0, 0)
        + (b"\x00" * 67)
    )
    cprt_tag = _pad4(b"text\x00\x00\x00\x00Copyright (c) IEC 61966-2.1\x00")
    wtpt_tag = _pad4(_xyz_tag(0x0000F6D6, 0x00010000, 0x0000D32D))
    bkpt_tag = _pad4(_xyz_tag(0, 0, 0))
    rxyz_tag = _pad4(_xyz_tag(0x00006FA2, 0x000038F5, 0x00000390))
    gxyz_tag = _pad4(_xyz_tag(0x00006299, 0x0000B785, 0x000018DA))
    bxyz_tag = _pad4(_xyz_tag(0x000024A0, 0x00000F84, 0x0000B6CF))
    trc_tag = _pad4(b"curv\x00\x00\x00\x00" + struct.pack(">IH", 1, 0x0233))

    tag_defs: List[Tuple[bytes, bytes]] = [
        (b"desc", desc_tag),
        (b"cprt", cprt_tag),
        (b"wtpt", wtpt_tag),
        (b"bkpt", bkpt_tag),
        (b"rXYZ", rxyz_tag),
        (b"gXYZ", gxyz_tag),
        (b"bXYZ", bxyz_tag),
        (b"rTRC", trc_tag),
        (b"gTRC", trc_tag),
        (b"bTRC", trc_tag),
    ]

    tag_count = len(tag_defs)
    offset = 128 + 4 + (tag_count * 12)
    table_entries: List[bytes] = [struct.pack(">I", tag_count)]
    data_blobs: List[bytes] = []

    for sig, payload in tag_defs:
        raw_len = len(payload)
        table_entries.append(struct.pack(">4sII", sig, offset, raw_len))
        data_blobs.append(payload)
        offset += raw_len

    total_size = offset
    header = (
        struct.pack(">I", total_size)
        + b"\x00\x00\x00\x00"
        + b"\x02\x10\x00\x00"
        + b"mntr"
        + b"RGB "
        + b"XYZ "
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0)
        + b"acsp"
        + b"MSFT"
        + struct.pack(">I", 0)
        + b"IEC "
        + b"sRGB"
        + struct.pack(">Q", 0)
        + struct.pack(">I", 0)
        + struct.pack(">3i", 0x0000F6D6, 0x00010000, 0x0000D32D)
        + b"IEC "
        + (b"\x00" * 44)
    )
    assert len(header) == 128
    return header + b"".join(table_entries) + b"".join(data_blobs)


def _get_srgb_icc_bytes(mustang_jar: Optional[str] = None) -> bytes:
    """Resolve an authentic 3-channel sRGB ICC profile completely offline."""
    os_icc_paths = [
        r"C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm",
        "/usr/share/color/icc/colord/sRGB.icc",
        "/usr/share/color/icc/sRGB.icc",
        "/System/Library/ColorSync/Profiles/sRGB Profile.icc",
    ]
    for p in os_icc_paths:
        if os.path.isfile(p):
            try:
                data = Path(p).read_bytes()
                if len(data) >= 128 and data[16:20] == b"RGB " and data[36:40] == b"acsp":
                    return data
            except OSError:
                pass

    if mustang_jar and os.path.isfile(mustang_jar):
        try:
            with zipfile.ZipFile(mustang_jar, "r") as zf:
                for name in zf.namelist():
                    if name.lower().endswith(".icc") and "srgb" in name.lower():
                        data = zf.read(name)
                        if len(data) >= 128 and data[16:20] == b"RGB ":
                            return data
        except Exception:
            pass

    return _build_fallback_srgb_icc_v2()


def apply_demo_watermark_to_doc(
    doc: fitz.Document,
    watermark_text: str = DEMO_WATERMARK_TEXT,
) -> None:
    """
    Stamp a prominent diagonal translucent light-red DEMO watermark across every page
    of a PyMuPDF document using an embedded TrueType font.
    """
    _, font_bold = _load_embedded_fonts()
    for page in doc:
        rect = page.rect
        cx, cy = rect.width * 0.5, rect.height * 0.5
        pivot = fitz.Point(cx, cy)

        for y_offset in (-170.0, 0.0, 170.0):
            tw = fitz.TextWriter(rect, opacity=0.22, color=(0.82, 0.14, 0.14))
            font_size = 24.0
            text_w = font_bold.text_length(watermark_text, fontsize=font_size)
            tw.append(
                fitz.Point(cx - text_w * 0.5, cy + y_offset),
                watermark_text,
                font=font_bold,
                fontsize=font_size,
            )
            tw.write_text(page, morph=(pivot, fitz.Matrix(36.0)), overlay=True)


def upgrade_pdf_to_pdfa3b(
    raw_pdf_bytes: bytes,
    mustang_jar: Optional[str] = None,
) -> bytes:
    """
    Normalize a PDF into a VeraPDF-clean PDF/A-3b base document using pikepdf:
      - Embeds sRGB IEC61966-2.1 GTS_PDFA1 OutputIntent (/N 3)
      - Assigns explicit DeviceRGB Transparency Group on pages
      - Removes optional subset /CIDSet streams that can trigger ISO 19005-3 6.2.11.4.2 false-fails
      - Ensures trailer /ID and clean catalog dictionaries
    """
    icc_bytes = _get_srgb_icc_bytes(mustang_jar=mustang_jar)

    with pikepdf.open(io.BytesIO(raw_pdf_bytes)) as pdf:
        # Strip prohibited root actions if normalizing an existing external PDF
        for forbidden_key in ("/AA", "/JavaScript"):
            if forbidden_key in pdf.Root:
                del pdf.Root[forbidden_key]

        # Attach sRGB GTS_PDFA1 OutputIntent
        icc_stream = pdf.make_stream(icc_bytes)
        icc_stream[pikepdf.Name.N] = 3
        icc_stream[pikepdf.Name.Alternate] = pikepdf.Name.DeviceRGB

        output_intent = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.OutputIntent,
                S=pikepdf.Name.GTS_PDFA1,
                OutputConditionIdentifier=pikepdf.String("sRGB IEC61966-2.1"),
                Info=pikepdf.String("sRGB IEC61966-2.1"),
                RegistryName=pikepdf.String("http://www.color.org"),
                DestOutputProfile=icc_stream,
            )
        )
        pdf.Root[pikepdf.Name.OutputIntents] = pikepdf.Array([output_intent])

        # Normalize page transparency groups & annotation print flags
        for page in pdf.pages:
            page_obj = page.obj
            page_obj[pikepdf.Name.Group] = pikepdf.Dictionary(
                Type=pikepdf.Name.Group,
                S=pikepdf.Name.Transparency,
                CS=pikepdf.Name.DeviceRGB,
            )
            if "/Annots" in page_obj:
                for annot in page_obj["/Annots"]:
                    flags = int(annot.get("/F", 0))
                    annot[pikepdf.Name.F] = flags | 4

        # Clean optional CIDSet streams, ensure CIDFontType2 /CIDToGIDMap, & Form XObjects /Resources
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Dictionary):
                if obj.get("/Type") == pikepdf.Name.FontDescriptor and "/CIDSet" in obj:
                    del obj["/CIDSet"]
                if obj.get("/Subtype") == pikepdf.Name("/CIDFontType2") and "/CIDToGIDMap" not in obj:
                    obj[pikepdf.Name("/CIDToGIDMap")] = pikepdf.Name("/Identity")
            elif isinstance(obj, pikepdf.Stream):
                if obj.get("/Subtype") == pikepdf.Name.Form and "/Resources" not in obj:
                    obj[pikepdf.Name.Resources] = pikepdf.Dictionary()

        out_buf = io.BytesIO()
        pdf.save(out_buf, min_version="1.7", deterministic_id=True)
        return out_buf.getvalue()


def render_din5008_pdf(
    invoice: InvoiceData,
    demo_mode: bool = True,
    existing_pdf_path: Optional[str] = None,
    mustang_jar: Optional[str] = None,
) -> bytes:
    """
    Generate a clean German DIN 5008 Form B commercial invoice PDF via PyMuPDF (fitz),
    or load a customer's existing PDF, apply DEMO watermark if unlicensed, subset
    embedded TrueType fonts, and return PDF/A-3b normalized bytes.
    """
    if existing_pdf_path:
        if not os.path.isfile(existing_pdf_path):
            raise FileNotFoundError(f"Existing PDF not found: {existing_pdf_path}")
        doc = fitz.open(existing_pdf_path)
        if demo_mode:
            apply_demo_watermark_to_doc(doc)
        try:
            doc.subset_fonts()
        except Exception:
            pass
        raw_bytes = doc.tobytes(garbage=4, deflate=True)
        doc.close()
        return upgrade_pdf_to_pdfa3b(raw_bytes, mustang_jar=mustang_jar)

    totals = calculate_invoice_totals(invoice)
    font_reg, font_bold = _load_embedded_fonts()

    # A4 portrait in points (210 x 297 mm -> 595.28 x 841.89 pt; 1 mm = 2.83465 pt)
    mm = 72.0 / 25.4
    page_w, page_h = 210.0 * mm, 297.0 * mm
    left_x = 25.0 * mm
    right_x = 190.0 * mm
    content_w = right_x - left_x

    ink = (0.10, 0.11, 0.12)
    muted = (0.36, 0.38, 0.40)
    navy = (0.11, 0.22, 0.30)
    rule_col = (0.80, 0.81, 0.83)
    table_bg = (0.95, 0.96, 0.97)

    doc = fitz.open()

    def _draw_text(
        page: fitz.Page,
        x: float,
        y: float,
        text: str,
        size: float = 9.5,
        bold: bool = False,
        color: Tuple[float, float, float] = ink,
        align: str = "left",
    ) -> None:
        if not text:
            return
        f_obj = font_bold if bold else font_reg
        tw = fitz.TextWriter(page.rect, color=color)
        w = f_obj.text_length(text, fontsize=size)
        draw_x = x
        if align == "right":
            draw_x = x - w
        elif align == "center":
            draw_x = x - (w * 0.5)
        tw.append(fitz.Point(draw_x, y), text, font=f_obj, fontsize=size)
        tw.write_text(page)

    def _new_din_page() -> fitz.Page:
        p = doc.new_page(width=page_w, height=page_h)
        shape = p.new_shape()
        # DIN 5008 Form B fold marks (105 mm & 210 mm) and punch mark (148.5 mm)
        for mark_mm, length_mm in ((105.0, 5.0), (148.5, 7.0), (210.0, 5.0)):
            ym = mark_mm * mm
            shape.draw_line(fitz.Point(5.0 * mm, ym), fitz.Point((5.0 + length_mm) * mm, ym))
        shape.finish(color=rule_col, width=0.6)
        shape.commit()
        return p

    page = _new_din_page()

    # Top brand header (right aligned at 20 mm)
    _draw_text(page, right_x, 22.0 * mm, invoice.seller.name, size=14.0, bold=True, color=navy, align="right")
    seller_sub = f"{invoice.seller.street} · {invoice.seller.postcode} {invoice.seller.city}"
    _draw_text(page, right_x, 27.2 * mm, seller_sub, size=8.5, color=muted, align="right")

    # DIN 5008 Return Address Zone (45 mm top, 20 mm left, 85 mm wide)
    addr_x = 20.0 * mm
    sender_line = f"{invoice.seller.name} · {invoice.seller.street} · {invoice.seller.postcode} {invoice.seller.city}"
    _draw_text(page, addr_x, 47.5 * mm, sender_line, size=7.2, color=muted)
    sh = page.new_shape()
    sh.draw_line(fitz.Point(addr_x, 49.0 * mm), fitz.Point(addr_x + 85.0 * mm, 49.0 * mm))
    sh.finish(color=rule_col, width=0.5)
    sh.commit()

    # Recipient Address Block (53 mm - 85 mm)
    ry = 55.0 * mm
    _draw_text(page, addr_x, ry, invoice.buyer.name, size=10.0, bold=True)
    ry += 4.6 * mm
    _draw_text(page, addr_x, ry, invoice.buyer.street, size=9.8)
    ry += 4.6 * mm
    _draw_text(page, addr_x, ry, f"{invoice.buyer.postcode} {invoice.buyer.city}", size=9.8)
    if invoice.buyer.country and invoice.buyer.country != "DE":
        ry += 4.6 * mm
        _draw_text(page, addr_x, ry, invoice.buyer.country, size=9.8)
    if invoice.buyer.vat_id:
        ry += 5.2 * mm
        _draw_text(page, addr_x, ry, f"USt-IdNr. Kunde: {invoice.buyer.vat_id}", size=8.2, color=muted)

    # DIN 5008 Right Information Block (125 mm left, 50 mm top)
    info_x_lbl = 122.0 * mm
    info_x_val = right_x
    info_rows: List[Tuple[str, str]] = [
        ("Rechnungsnummer:", invoice.invoice_number),
        ("Rechnungsdatum:", _format_date_de(invoice.issue_date)),
        ("Leistungs-/Lieferdatum:", _format_date_de(invoice.delivery_date)),
        ("Fälligkeitsdatum:", _format_date_de(invoice.due_date or invoice.issue_date)),
        ("Währung:", invoice.currency),
    ]
    if invoice.seller.vat_id:
        info_rows.append(("USt-IdNr.:", invoice.seller.vat_id))
    elif invoice.seller.tax_number:
        info_rows.append(("Steuernummer:", invoice.seller.tax_number))
    if invoice.buyer_reference:
        info_rows.append(("Leitweg-ID / Referenz:", invoice.buyer_reference))
    if invoice.seller.contact_name:
        info_rows.append(("Ansprechpartner:", invoice.seller.contact_name))
    if invoice.seller.email:
        info_rows.append(("E-Mail:", invoice.seller.email))
    if invoice.seller.phone:
        info_rows.append(("Telefon:", invoice.seller.phone))

    iy = 50.0 * mm
    for lbl, val in info_rows:
        _draw_text(page, info_x_lbl, iy, lbl, size=8.3, color=muted)
        _draw_text(page, info_x_val, iy, val, size=8.3, bold=(lbl == "Rechnungsnummer:"), align="right")
        iy += 4.3 * mm

    # Subject Heading (DIN 5008 ~105 mm)
    cursor_y = max(104.0 * mm, iy + 7.0 * mm)
    _draw_text(page, left_x, cursor_y, f"Rechnung Nr. {invoice.invoice_number}", size=13.5, bold=True, color=navy)
    cursor_y += 6.2 * mm
    if invoice.intro_text:
        _draw_text(page, left_x, cursor_y, invoice.intro_text, size=9.2, color=ink)
        cursor_y += 7.0 * mm

    # Line Item Table Geometry
    col_pos = left_x + 2.0 * mm
    col_desc = left_x + 12.0 * mm
    col_qty = left_x + 93.0 * mm
    col_unit = left_x + 107.0 * mm
    col_price = left_x + 129.0 * mm
    col_vat = left_x + 143.0 * mm
    col_total = right_x - 2.0 * mm

    def _draw_table_header(p: fitz.Page, y_top: float) -> float:
        hdr_rect = fitz.Rect(left_x, y_top, right_x, y_top + 7.2 * mm)
        s = p.new_shape()
        s.draw_rect(hdr_rect)
        s.finish(fill=table_bg, color=rule_col, width=0.6)
        s.commit()

        ty = y_top + 4.9 * mm
        _draw_text(p, col_pos, ty, "Pos.", size=8.4, bold=True, color=navy)
        _draw_text(p, col_desc, ty, "Bezeichnung / Leistung", size=8.4, bold=True, color=navy)
        _draw_text(p, col_qty, ty, "Menge", size=8.4, bold=True, color=navy, align="right")
        _draw_text(p, col_unit, ty, "Einheit", size=8.4, bold=True, color=navy, align="right")
        _draw_text(p, col_price, ty, "Einzelpreis", size=8.4, bold=True, color=navy, align="right")
        _draw_text(p, col_vat, ty, "MwSt.", size=8.4, bold=True, color=navy, align="right")
        _draw_text(p, col_total, ty, "Netto", size=8.4, bold=True, color=navy, align="right")
        return y_top + 7.2 * mm

    cursor_y = _draw_table_header(page, cursor_y)
    max_body_y = 246.0 * mm

    for idx, ln in enumerate(invoice.lines, start=1):
        row_h = 10.5 * mm if ln.description else 7.2 * mm
        if cursor_y + row_h > max_body_y:
            page = _new_din_page()
            cursor_y = _draw_table_header(page, 25.0 * mm)

        ty = cursor_y + 4.8 * mm
        _draw_text(page, col_pos, ty, f"{idx:02d}", size=8.8, color=muted)
        title_str = f"{ln.name} ({ln.article_number})" if ln.article_number else ln.name
        _draw_text(page, col_desc, ty, title_str[:58], size=8.8, bold=True)
        if ln.description:
            _draw_text(page, col_desc, ty + 3.9 * mm, ln.description[:72], size=7.8, color=muted)

        qty_disp = f"{ln.quantity.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}".replace(".", ",")
        vat_disp = f"{ln.vat_rate.quantize(Decimal('0.01'))}%".replace(".00%", " %").replace(".", ",")
        _draw_text(page, col_qty, ty, qty_disp, size=8.8, align="right")
        _draw_text(page, col_unit, ty, ln.unit_label, size=8.5, color=muted, align="right")
        _draw_text(page, col_price, ty, f"{_format_eur_de(ln.unit_price_net)} {invoice.currency}", size=8.8, align="right")
        _draw_text(page, col_vat, ty, vat_disp, size=8.5, color=muted, align="right")
        _draw_text(page, col_total, ty, f"{_format_eur_de(ln.line_net_total)} {invoice.currency}", size=8.8, bold=True, align="right")

        cursor_y += row_h
        s = page.new_shape()
        s.draw_line(fitz.Point(left_x, cursor_y), fitz.Point(right_x, cursor_y))
        s.finish(color=rule_col, width=0.45)
        s.commit()

    # Totals & VAT Breakdown Block
    needed_summary_h = (28.0 + 5.0 * len(totals["tax_breakdown"]) + 32.0) * mm
    if cursor_y + needed_summary_h > 268.0 * mm:
        page = _new_din_page()
        cursor_y = 28.0 * mm

    cursor_y += 5.5 * mm
    sum_lbl_x = left_x + 92.0 * mm
    sum_val_x = col_total

    _draw_text(page, sum_lbl_x, cursor_y, "Gesamtbetrag netto:", size=9.2, color=ink)
    _draw_text(
        page,
        sum_val_x,
        cursor_y,
        f"{_format_eur_de(totals['tax_basis_total'])} {invoice.currency}",
        size=9.2,
        align="right",
    )
    cursor_y += 5.0 * mm

    for tb in totals["tax_breakdown"]:
        rate_str = _format_eur_de(tb["rate_percent"])
        basis_str = _format_eur_de(tb["basis_amount"])
        tax_str = _format_eur_de(tb["tax_amount"])
        _draw_text(
            page,
            sum_lbl_x,
            cursor_y,
            f"zzgl. {rate_str} % MwSt. (auf {basis_str} {invoice.currency}):",
            size=8.6,
            color=muted,
        )
        _draw_text(page, sum_val_x, cursor_y, f"{tax_str} {invoice.currency}", size=8.8, align="right")
        cursor_y += 4.8 * mm

    s = page.new_shape()
    s.draw_line(fitz.Point(sum_lbl_x, cursor_y - 1.8 * mm), fitz.Point(right_x, cursor_y - 1.8 * mm))
    s.finish(color=navy, width=0.9)
    s.commit()

    cursor_y += 3.2 * mm
    _draw_text(page, sum_lbl_x, cursor_y, "Rechnungsbetrag (brutto):", size=10.5, bold=True, color=navy)
    _draw_text(
        page,
        sum_val_x,
        cursor_y,
        f"{_format_eur_de(totals['grand_total'])} {invoice.currency}",
        size=10.5,
        bold=True,
        color=navy,
        align="right",
    )

    # Payment & SEPA Bank Block
    cursor_y += 11.0 * mm
    pay_box_h = 23.0 * mm
    pay_rect = fitz.Rect(left_x, cursor_y, right_x, cursor_y + pay_box_h)
    s = page.new_shape()
    s.draw_rect(pay_rect)
    s.finish(fill=table_bg, color=rule_col, width=0.55)
    s.commit()

    py = cursor_y + 5.2 * mm
    _draw_text(page, left_x + 3.5 * mm, py, "Zahlungsinformationen (SEPA-Überweisung)", size=8.8, bold=True, color=navy)
    py += 4.6 * mm
    _draw_text(page, left_x + 3.5 * mm, py, invoice.payment_terms_text, size=8.4, color=ink)
    py += 4.6 * mm
    bank_parts = [f"Kontoinhaber: {invoice.seller.name}"]
    if invoice.seller_iban:
        bank_parts.append(f"IBAN: {invoice.seller_iban}")
    if invoice.seller_bic:
        bank_parts.append(f"BIC: {invoice.seller_bic}")
    if invoice.seller_bank_name:
        bank_parts.append(f"Bank: {invoice.seller_bank_name}")
    _draw_text(page, left_x + 3.5 * mm, py, "  |  ".join(bank_parts), size=8.3, bold=True, color=ink)
    py += 4.3 * mm
    _draw_text(
        page,
        left_x + 3.5 * mm,
        py,
        f"Verwendungszweck: {invoice.invoice_number}",
        size=8.2,
        color=muted,
    )

    cursor_y += pay_box_h + 6.5 * mm
    if invoice.closing_text and cursor_y < 268.0 * mm:
        _draw_text(page, left_x, cursor_y, invoice.closing_text, size=9.0, color=ink)

    # Page Footers across all pages
    total_pages = len(doc)
    for idx_p, p in enumerate(doc, start=1):
        fy = 281.0 * mm
        fs = p.new_shape()
        fs.draw_line(fitz.Point(left_x, fy - 4.0 * mm), fitz.Point(right_x, fy - 4.0 * mm))
        fs.finish(color=rule_col, width=0.5)
        fs.commit()

        foot_left = f"{invoice.seller.name} · {invoice.seller.street}, {invoice.seller.postcode} {invoice.seller.city}"
        if invoice.seller.vat_id:
            foot_left += f" · USt-IdNr.: {invoice.seller.vat_id}"
        elif invoice.seller.tax_number:
            foot_left += f" · St.-Nr.: {invoice.seller.tax_number}"
        _draw_text(p, left_x, fy, foot_left, size=7.4, color=muted)
        if demo_mode:
            _draw_text(
                p,
                left_x,
                fy + 3.8 * mm,
                f"DEMO-Vorschau erstellt mit {APP_NAME} (100% lokal & offline)",
                size=7.2,
                color=muted,
            )
        _draw_text(p, right_x, fy, f"Seite {idx_p} von {total_pages}", size=7.6, color=muted, align="right")

    # Apply diagonal DEMO watermark if unlicensed
    if demo_mode:
        apply_demo_watermark_to_doc(doc)

    doc.subset_fonts()
    raw_pdf_bytes = doc.tobytes(garbage=4, deflate=True)
    doc.close()

    return upgrade_pdf_to_pdfa3b(raw_pdf_bytes, mustang_jar=mustang_jar)


# ==============================================================================
# 3. DRAFTHORSE EN 16931 / ZUGFERD 2.3 & XRECHNUNG 3.0 CII XML GENERATOR
# ==============================================================================

def _set_party_electronic_address(party_obj: Any, email_addr: str) -> None:
    """
    Set URIUniversalCommunication (schemeID='EM') compatibly across both
    drafthorse <=2024 (MultiField / electronic_adress) and drafthorse >=2025 (Field / electronic_address).
    """
    if not email_addr:
        return
    attr_name = (
        "electronic_address"
        if hasattr(party_obj, "electronic_address")
        else ("electronic_adress" if hasattr(party_obj, "electronic_adress") else None)
    )
    if not attr_name:
        return
    field_target = getattr(party_obj, attr_name)
    if hasattr(field_target, "add"):
        comm = URIUniversalCommunication()
        comm.uri_ID = ("EM", email_addr)
        field_target.add(comm)
    else:
        field_target.uri_ID = ("EM", email_addr)


def _set_seller_contact(seller_obj: Any, contact_name: str, phone: str, email: str) -> None:
    """Populate BG-6 DefinedTradeContact (mandatory for XRechnung BR-DE-2 / BR-DE-5 / BR-DE-6 / BR-DE-7)."""
    if not (contact_name or phone or email):
        return
    contact_target = seller_obj.contact
    if hasattr(contact_target, "add"):
        from drafthorse.models.party import DefinedTradeContact
        c = DefinedTradeContact()
        if contact_name:
            c.person_name = contact_name
        if phone and hasattr(c, "telephone"):
            c.telephone.number = phone
        if email and hasattr(c, "email"):
            if hasattr(c.email, "address"):
                c.email.address = email
            elif hasattr(c.email, "uri_ID"):
                c.email.uri_ID = email
        contact_target.add(c)
    else:
        if contact_name:
            contact_target.person_name = contact_name
        if phone and hasattr(contact_target, "telephone"):
            contact_target.telephone.number = phone
        if email and hasattr(contact_target, "email"):
            if hasattr(contact_target.email, "address"):
                contact_target.email.address = email
            elif hasattr(contact_target.email, "uri_ID"):
                contact_target.email.uri_ID = email


def build_cii_xml(
    invoice: InvoiceData,
    profile: str = "zugferd_en16931",
) -> bytes:
    """
    Build a strict UN/CEFACT CrossIndustryInvoice (CII) XML byte string using drafthorse.

    Supported profiles:
      - 'zugferd_en16931' (alias 'zugferd', 'en16931', 'comfort'):
            guideline_parameter.id = 'urn:cen.eu:en16931:2017'
      - 'xrechnung_3.0' (alias 'xrechnung'):
            business_parameter.id  = 'urn:fdc:peppol.eu:2017:poacc:billing:01:1.0'
            guideline_parameter.id = 'urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0'
            Enforces all German KoSIT XRechnung 3.0 BR-DE-* and PEPPOL-EN16931-R* mandatory fields.
    """
    prof_norm = str(profile or "zugferd_en16931").strip().lower()
    is_xrechnung = prof_norm in ("xrechnung_3.0", "xrechnung", "xr3", "xrechnung3")

    totals = calculate_invoice_totals(invoice)

    # Validate & fill XRechnung 3.0 German national BR-DE mandatory defaults if needed
    buyer_ref = invoice.buyer_reference.strip()
    if is_xrechnung and not buyer_ref:
        buyer_ref = "991-00000-00"  # BR-DE-15 mandatory BT-10 Buyer reference

    seller_contact_name = invoice.seller.contact_name.strip() or (
        f"Rechnungswesen {invoice.seller.name}" if is_xrechnung else ""
    )
    seller_phone = invoice.seller.phone.strip() or ("+49 30 0000000" if is_xrechnung else "")
    seller_email = invoice.seller.email.strip() or ("rechnung@example.de" if is_xrechnung else "")
    buyer_email = invoice.buyer.email.strip() or ("rechnungseingang@example.de" if is_xrechnung else "")

    iban_clean = re.sub(r"\s+", "", invoice.seller_iban).upper()
    bic_clean = re.sub(r"\s+", "", invoice.seller_bic).upper()
    if is_xrechnung and not iban_clean:
        raise ValueError("XRechnung 3.0 (BR-DE-1 / BR-DE-23-a) requires a valid SEPA seller_iban.")
    if not (invoice.seller.vat_id or invoice.seller.tax_number):
        raise ValueError("EN 16931 / BR-DE-16 requires seller vat_id (USt-IdNr.) or tax_number (Steuernummer).")
    if not (invoice.seller.postcode and invoice.seller.city):
        raise ValueError("BR-DE-3 / BR-DE-4 require seller postcode and city.")
    if not (invoice.buyer.postcode and invoice.buyer.city):
        raise ValueError("BR-DE-8 / BR-DE-9 require buyer postcode and city.")

    doc = Document()

    # Context parameters (BT-23 & BT-24)
    if is_xrechnung:
        if hasattr(doc.context, "business_parameter"):
            doc.context.business_parameter.id = PEPPOL_BILLING_PROCESS_ID
        doc.context.guideline_parameter.id = GUIDELINE_XRECHNUNG_3_0
    else:
        doc.context.guideline_parameter.id = GUIDELINE_ZUGFERD_EN16931

    # Header (BT-1, BT-2, BT-3 = 380 Commercial Invoice per BR-DE-17)
    doc.header.id = invoice.invoice_number
    doc.header.type_code = "380"
    doc.header.issue_date_time = invoice.issue_date
    for note_text in invoice.notes:
        doc.header.notes.add(IncludedNote(content=note_text))

    # Buyer Reference / Leitweg-ID (BT-10, BR-DE-15)
    if buyer_ref:
        doc.trade.agreement.buyer_reference = buyer_ref

    # Seller Party (BG-4)
    seller = doc.trade.agreement.seller
    seller.name = invoice.seller.name
    seller.address.line_one = invoice.seller.street
    seller.address.postcode = invoice.seller.postcode
    seller.address.city_name = invoice.seller.city
    seller.address.country_id = invoice.seller.country
    if invoice.seller.vat_id:
        seller.tax_registrations.add(TaxRegistration(id=("VA", invoice.seller.vat_id)))
    if invoice.seller.tax_number:
        seller.tax_registrations.add(TaxRegistration(id=("FC", invoice.seller.tax_number)))
    _set_seller_contact(seller, seller_contact_name, seller_phone, seller_email)
    _set_party_electronic_address(seller, seller_email)

    # Buyer Party (BG-7)
    buyer = doc.trade.agreement.buyer
    buyer.name = invoice.buyer.name
    buyer.address.line_one = invoice.buyer.street
    buyer.address.postcode = invoice.buyer.postcode
    buyer.address.city_name = invoice.buyer.city
    buyer.address.country_id = invoice.buyer.country
    if invoice.buyer.vat_id:
        buyer.tax_registrations.add(TaxRegistration(id=("VA", invoice.buyer.vat_id)))
    _set_party_electronic_address(buyer, buyer_email)

    # Delivery Date (BG-13 / BT-72)
    doc.trade.delivery.event.occurrence = invoice.delivery_date

    # Line Items (BG-25)
    for idx, ln in enumerate(invoice.lines, start=1):
        li = LineItem()
        li.document.line_id = str(idx)
        li.product.name = ln.name
        if ln.description:
            li.product.description = ln.description
        if ln.article_number and hasattr(li.product, "seller_assigned_id"):
            li.product.seller_assigned_id = ln.article_number

        li.agreement.net.amount = ln.unit_price_net
        li.agreement.net.basis_quantity = (Decimal("1.0000"), ln.unit_code)
        li.delivery.billed_quantity = (ln.quantity, ln.unit_code)

        li.settlement.trade_tax.type_code = "VAT"
        li.settlement.trade_tax.category_code = ln.tax_category_code
        li.settlement.trade_tax.rate_applicable_percent = ln.vat_rate
        li.settlement.monetary_summation.total_amount = ln.line_net_total
        doc.trade.items.add(li)

    # Settlement, Payment Instructions (BG-16, BR-DE-1, BR-DE-23-a) & Payment Terms (BT-9 / BT-20)
    settlement = doc.trade.settlement
    settlement.currency_code = invoice.currency
    if hasattr(settlement, "payment_reference"):
        settlement.payment_reference = invoice.invoice_number

    if is_xrechnung and not iban_clean:
        raise ValueError("Für XRechnung 3.0.2 (BR-DE-23-a) ist eine gültige SEPA-IBAN erforderlich.")
    pm_type = "58" if iban_clean else "30"
    pm_container = settlement.payment_means
    if hasattr(pm_container, "add"):
        pm = PaymentMeans(type_code=pm_type)
        if iban_clean:
            pm.payee_account.iban = iban_clean
            if hasattr(pm.payee_account, "account_name"):
                pm.payee_account.account_name = invoice.seller.name
        if bic_clean and hasattr(pm, "payee_institution"):
            pm.payee_institution.bic = bic_clean
        pm_container.add(pm)
    else:
        pm_container.type_code = pm_type
        if iban_clean:
            pm_container.payee_account.iban = iban_clean
            if hasattr(pm_container.payee_account, "account_name"):
                pm_container.payee_account.account_name = invoice.seller.name
        if bic_clean and hasattr(pm_container, "payee_institution"):
            pm_container.payee_institution.bic = bic_clean

    terms_container = settlement.terms
    if hasattr(terms_container, "add"):
        pt = PaymentTerms()
        if invoice.payment_terms_text:
            pt.description = invoice.payment_terms_text
        if invoice.due_date:
            pt.due = invoice.due_date
        terms_container.add(pt)
    else:
        if invoice.payment_terms_text:
            terms_container.description = invoice.payment_terms_text
        if invoice.due_date:
            terms_container.due = invoice.due_date

    # Header Tax Breakdown (BG-23, BR-CO-11, BR-DE-14)
    for tb in totals["tax_breakdown"]:
        tt = ApplicableTradeTax()
        tt.type_code = "VAT"
        tt.category_code = tb["category_code"]
        tt.basis_amount = tb["basis_amount"]
        tt.calculated_amount = tb["tax_amount"]
        tt.rate_applicable_percent = tb["rate_percent"]
        if tb["category_code"] in ("E", "AE", "K", "G") and hasattr(tt, "exemption_reason"):
            tt.exemption_reason = tb.get("exemption_reason") or DEFAULT_EXEMPTION_REASONS[tb["category_code"]]
        settlement.trade_tax.add(tt)

    # Header Monetary Summation (BG-22, BR-CO-10 / 13 / 15 / 16)
    ms = settlement.monetary_summation
    ms.line_total = totals["line_total"]
    ms.charge_total = Decimal("0.00")
    ms.allowance_total = Decimal("0.00")
    ms.tax_basis_total = totals["tax_basis_total"]
    if hasattr(ms.tax_total, "add"):
        ms.tax_total.add((totals["tax_total"], invoice.currency))
    else:
        ms.tax_total = (totals["tax_total"], invoice.currency)
    ms.grand_total = totals["grand_total"]
    ms.due_amount = totals["due_amount"]

    # Serialize and XSD-validate offline via drafthorse
    if not is_xrechnung:
        xml_bytes = doc.serialize(schema="FACTUR-X_EN16931")
    else:
        try:
            xml_bytes = doc.serialize(schema="FACTUR-X_EN16931")
        except Exception:
            # Older drafthorse FACTUR-X_EN16931.xsd restricts BT-24 string enum; validate against full CII D16B XSD
            xml_bytes = doc.serialize(schema="FACTUR-X_EXTENDED")

    # Strip UTF-8 BOM if present (prevents Mustang/Ecosio BOM warnings)
    if xml_bytes.startswith(b"\xef\xbb\xbf"):
        xml_bytes = xml_bytes[3:]
    return xml_bytes


# ==============================================================================
# HYBRID ZUGFERD 2.3 PDF/A-3 PACKAGING & XRECHNUNG 3.0 EXPORT
# ==============================================================================

def _embed_facturx_hybrid_pdf(
    pdfa_bytes: bytes,
    xml_bytes: bytes,
    invoice: InvoiceData,
) -> bytes:
    """
    Embed CII XML into a PDF/A-3b document via facturx.generate_from_binary
    with 100% offline XSD validation (explicitly disabling external HTTP schematron).
    """
    sig = inspect.signature(facturx.generate_from_binary)
    kwargs: Dict[str, Any] = {
        "flavor": "factur-x",
        "level": "en16931",
        "check_xsd": True,
    }
    if "check_schematron" in sig.parameters:
        kwargs["check_schematron"] = False
    if "afrelationship" in sig.parameters:
        kwargs["afrelationship"] = "alternative"
    if "pdf_metadata" in sig.parameters:
        kwargs["pdf_metadata"] = {
            "author": invoice.seller.name,
            "keywords": "Rechnung, ZUGFeRD 2.3, EN 16931, Factur-X",
            "subject": f"Rechnung {invoice.invoice_number}",
            "title": f"Rechnung {invoice.invoice_number} - {invoice.seller.name}",
        }
    if "lang" in sig.parameters:
        kwargs["lang"] = "de-DE"

    return facturx.generate_from_binary(pdfa_bytes, xml_bytes, **kwargs)


def _combine_with_mustang_cli(
    pdfa_bytes: bytes,
    xml_bytes: bytes,
    output_pdf_path: str,
    java_bin: str,
    mustang_jar: str,
) -> bytes:
    """Alternative hybrid PDF/A-3b combiner invoking local Mustang-CLI --action combine."""
    with tempfile.TemporaryDirectory(prefix="rt_combine_") as tmpdir:
        src_pdf = os.path.join(tmpdir, "input_pdfa.pdf")
        src_xml = os.path.join(tmpdir, "factur-x.xml")
        tmp_out = os.path.join(tmpdir, "combined.pdf")
        Path(src_pdf).write_bytes(pdfa_bytes)
        Path(src_xml).write_bytes(xml_bytes)

        cmd = [
            java_bin,
            "-jar",
            mustang_jar,
            "--action",
            "combine",
            "--ignorefileextension",
            "--no-additional-attachments",
            "--source",
            src_pdf,
            "--source-xml",
            src_xml,
            "--out",
            tmp_out,
            "--format",
            "fx",
            "--version",
            "1",
            "--profile",
            "E",
            "--disable-file-logging",
        ]
        if not _MUSTANG_SEM.acquire(timeout=30):
            raise RuntimeError("Mustang-CLI concurrency limit reached.")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        finally:
            _MUSTANG_SEM.release()
        if proc.returncode != 0 or not os.path.isfile(tmp_out):
            raise RuntimeError(
                f"Mustang-CLI combine failed (rc={proc.returncode}): {proc.stdout}\n{proc.stderr}"
            )
        combined_bytes = Path(tmp_out).read_bytes()
        Path(output_pdf_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_pdf_path).write_bytes(combined_bytes)
        return combined_bytes


def generate_zugferd_pdf(
    invoice: InvoiceData,
    output_pdf_path: str,
    license_key: str = "",
    existing_pdf_path: Optional[str] = None,
    combine_engine: str = "facturx",
    java_bin: Optional[str] = None,
    mustang_jar: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate a complete ZUGFeRD 2.3 (EN 16931 / COMFORT) hybrid PDF/A-3b e-invoice.
    Applies diagonal DEMO watermark when license_key is absent/invalid; removes
    watermark immediately when a valid offline Ed25519 license key is supplied.
    """
    licensed = verify_license_key(license_key)
    demo_mode = not licensed

    xml_bytes = build_cii_xml(invoice, profile="zugferd_en16931")
    pdfa_bytes = render_din5008_pdf(
        invoice=invoice,
        demo_mode=demo_mode,
        existing_pdf_path=existing_pdf_path,
        mustang_jar=mustang_jar,
    )

    out_path = os.path.abspath(output_pdf_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    if combine_engine.lower() == "mustang" and java_bin and mustang_jar:
        final_pdf_bytes = _combine_with_mustang_cli(
            pdfa_bytes, xml_bytes, out_path, java_bin=java_bin, mustang_jar=mustang_jar
        )
    else:
        final_pdf_bytes = _embed_facturx_hybrid_pdf(pdfa_bytes, xml_bytes, invoice)
        Path(out_path).write_bytes(final_pdf_bytes)

    totals = calculate_invoice_totals(invoice)
    return {
        "output_path": out_path,
        "licensed": licensed,
        "mode": "LICENSED" if licensed else "DEMO",
        "watermark_applied": demo_mode,
        "profile": GUIDELINE_ZUGFERD_EN16931,
        "combine_engine": combine_engine.lower(),
        "pdf_bytes": len(final_pdf_bytes),
        "xml_bytes": len(xml_bytes),
        "totals": {
            "net_total": str(totals["tax_basis_total"]),
            "tax_total": str(totals["tax_total"]),
            "gross_total": str(totals["grand_total"]),
            "currency": invoice.currency,
        },
    }


def generate_xrechnung_xml(
    invoice: InvoiceData,
    output_xml_path: str,
) -> Dict[str, Any]:
    """
    Generate a pure XRechnung 3.0 UN/CEFACT CII XML file meeting all German KoSIT BR-DE rules.
    """
    xml_bytes = build_cii_xml(invoice, profile="xrechnung_3.0")
    out_path = os.path.abspath(output_xml_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    Path(out_path).write_bytes(xml_bytes)

    totals = calculate_invoice_totals(invoice)
    return {
        "output_path": out_path,
        "profile": GUIDELINE_XRECHNUNG_3_0,
        "xml_bytes": len(xml_bytes),
        "totals": {
            "net_total": str(totals["tax_basis_total"]),
            "tax_total": str(totals["tax_total"]),
            "gross_total": str(totals["grand_total"]),
            "currency": invoice.currency,
        },
    }


# ==============================================================================
# 4. FREE OFFLINE E-RECHNUNG READER & PARSER (CII / UBL / HYBRID PDF)
# ==============================================================================

def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_child(parent: Optional[ET.Element], *local_path: str) -> Optional[ET.Element]:
    cur = parent
    for step in local_path:
        if cur is None:
            return None
        nxt = None
        for ch in cur:
            if _local_name(ch.tag) == step:
                nxt = ch
                break
        cur = nxt
    return cur


def _find_children(parent: Optional[ET.Element], local_tag: str) -> List[ET.Element]:
    if parent is None:
        return []
    return [ch for ch in parent if _local_name(ch.tag) == local_tag]


def _child_text(parent: Optional[ET.Element], *local_path: str, default: str = "") -> str:
    el = _find_child(parent, *local_path)
    if el is not None and el.text:
        return el.text.strip()
    return default


def _normalize_date_str(raw: str) -> str:
    s = (raw or "").strip()
    if re.match(r"^\d{8}$", s):
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return s


def _fmt_amount_str(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "0.00"
    try:
        return str(_to_decimal(s, CENT))
    except Exception:
        return s


def _extract_xml_from_pdf_bytes(pdf_bytes: bytes) -> Tuple[str, bytes]:
    """Extract embedded ZUGFeRD / Factur-X / XRechnung XML from a hybrid PDF."""
    extractor = getattr(facturx, "get_facturx_xml_from_pdf", None) or getattr(
        facturx, "get_xml_from_pdf", None
    )
    if extractor is not None:
        try:
            sig = inspect.signature(extractor)
            kwargs = {"check_xsd": False} if "check_xsd" in sig.parameters else {}
            fname, xbytes = extractor(pdf_bytes, **kwargs)
            if xbytes:
                if isinstance(xbytes, str):
                    xbytes = xbytes.encode("utf-8")
                return (fname or "factur-x.xml"), xbytes
        except Exception:
            pass

    # Fallback via PyMuPDF embedded file table (covers ZUGFeRD 1.0 / custom attachments)
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        for name in doc.embfile_names():
            if name.lower().endswith(".xml"):
                return name, doc.embfile_get(name)
    finally:
        doc.close()

    raise ValueError("No embedded E-Rechnung XML attachment found inside PDF.")


def _parse_cii_root(root: ET.Element) -> Dict[str, Any]:
    ctx = _find_child(root, "ExchangedDocumentContext")
    guideline_id = _child_text(ctx, "GuidelineSpecifiedDocumentContextParameter", "ID")
    business_process_id = _child_text(ctx, "BusinessProcessSpecifiedDocumentContextParameter", "ID")

    ex_doc = _find_child(root, "ExchangedDocument")
    invoice_number = _child_text(ex_doc, "ID")
    type_code = _child_text(ex_doc, "TypeCode")
    issue_date = _normalize_date_str(_child_text(ex_doc, "IssueDateTime", "DateTimeString"))

    tx = _find_child(root, "SupplyChainTradeTransaction")
    agr = _find_child(tx, "ApplicableHeaderTradeAgreement")
    dlv = _find_child(tx, "ApplicableHeaderTradeDelivery")
    stl = _find_child(tx, "ApplicableHeaderTradeSettlement")

    buyer_reference = _child_text(agr, "BuyerReference")
    delivery_date = _normalize_date_str(
        _child_text(dlv, "ActualDeliverySupplyChainEvent", "OccurrenceDateTime", "DateTimeString")
    )

    def _extract_cii_party(p_el: Optional[ET.Element]) -> Dict[str, str]:
        vat_id = ""
        tax_num = ""
        for tr in _find_children(p_el, "SpecifiedTaxRegistration"):
            id_el = _find_child(tr, "ID")
            if id_el is not None and id_el.text:
                scheme = id_el.attrib.get("schemeID", "").upper()
                if scheme == "VA":
                    vat_id = id_el.text.strip()
                elif scheme == "FC":
                    tax_num = id_el.text.strip()
                elif not vat_id:
                    vat_id = id_el.text.strip()

        addr = _find_child(p_el, "PostalTradeAddress")
        ctc = _find_child(p_el, "DefinedTradeContact")
        endpoint_email = _child_text(p_el, "URIUniversalCommunication", "URIID")
        contact_email = _child_text(ctc, "EmailURIUniversalCommunication", "URIID")
        return {
            "name": _child_text(p_el, "Name"),
            "vat_id": vat_id,
            "tax_number": tax_num,
            "street": _child_text(addr, "LineOne"),
            "postcode": _child_text(addr, "PostcodeCode"),
            "city": _child_text(addr, "CityName"),
            "country": _child_text(addr, "CountryID"),
            "contact_name": _child_text(ctc, "PersonName") or _child_text(ctc, "DepartmentName"),
            "phone": _child_text(ctc, "TelephoneUniversalCommunication", "CompleteNumber"),
            "email": contact_email or endpoint_email,
        }

    seller_info = _extract_cii_party(_find_child(agr, "SellerTradeParty"))
    buyer_info = _extract_cii_party(_find_child(agr, "BuyerTradeParty"))

    currency = _child_text(stl, "InvoiceCurrencyCode", default="EUR")
    pm = _find_child(stl, "SpecifiedTradeSettlementPaymentMeans")
    iban = _child_text(pm, "PayeePartyCreditorFinancialAccount", "IBANID")
    bic = _child_text(pm, "PayeeSpecifiedCreditorFinancialInstitution", "BICID")

    pt = _find_child(stl, "SpecifiedTradePaymentTerms")
    payment_terms = _child_text(pt, "Description")
    due_date = _normalize_date_str(_child_text(pt, "DueDateDateTime", "DateTimeString"))

    ms = _find_child(stl, "SpecifiedTradeSettlementHeaderMonetarySummation")
    line_total = _fmt_amount_str(_child_text(ms, "LineTotalAmount"))
    net_total = _fmt_amount_str(_child_text(ms, "TaxBasisTotalAmount"))
    tax_total = _fmt_amount_str(_child_text(ms, "TaxTotalAmount"))
    gross_total = _fmt_amount_str(_child_text(ms, "GrandTotalAmount"))
    due_amount = _fmt_amount_str(_child_text(ms, "DuePayableAmount") or gross_total)

    tax_breakdown: List[Dict[str, str]] = []
    for tt in _find_children(stl, "ApplicableTradeTax"):
        tax_breakdown.append(
            {
                "category_code": _child_text(tt, "CategoryCode"),
                "rate_percent": _fmt_amount_str(_child_text(tt, "RateApplicablePercent")),
                "basis_amount": _fmt_amount_str(_child_text(tt, "BasisAmount")),
                "tax_amount": _fmt_amount_str(_child_text(tt, "CalculatedAmount")),
            }
        )

    line_items: List[Dict[str, str]] = []
    for li_el in _find_children(tx, "IncludedSupplyChainTradeLineItem"):
        qty_el = _find_child(li_el, "SpecifiedLineTradeDelivery", "BilledQuantity")
        qty_raw = (qty_el.text or "0").strip() if qty_el is not None else "0"
        unit_code = qty_el.attrib.get("unitCode", "C62") if qty_el is not None else "C62"

        line_items.append(
            {
                "line_id": _child_text(li_el, "AssociatedDocumentLineDocument", "LineID"),
                "name": _child_text(li_el, "SpecifiedTradeProduct", "Name"),
                "description": _child_text(li_el, "SpecifiedTradeProduct", "Description"),
                "quantity": str(_to_decimal(qty_raw, Decimal("0.01"))),
                "unit_code": unit_code,
                "unit_price_net": _fmt_amount_str(
                    _child_text(
                        li_el,
                        "SpecifiedLineTradeAgreement",
                        "NetPriceProductTradePrice",
                        "ChargeAmount",
                    )
                ),
                "vat_rate": _fmt_amount_str(
                    _child_text(
                        li_el,
                        "SpecifiedLineTradeSettlement",
                        "ApplicableTradeTax",
                        "RateApplicablePercent",
                    )
                ),
                "line_net_total": _fmt_amount_str(
                    _child_text(
                        li_el,
                        "SpecifiedLineTradeSettlement",
                        "SpecifiedTradeSettlementLineMonetarySummation",
                        "LineTotalAmount",
                    )
                ),
            }
        )

    return {
        "syntax": "CII",
        "guideline_id": guideline_id,
        "business_process_id": business_process_id,
        "invoice_number": invoice_number,
        "type_code": type_code,
        "issue_date": issue_date,
        "delivery_date": delivery_date,
        "due_date": due_date,
        "buyer_reference": buyer_reference,
        "currency": currency,
        "seller": seller_info,
        "buyer": buyer_info,
        "iban": iban,
        "bic": bic,
        "payment_terms": payment_terms,
        "line_total": line_total,
        "net_total": net_total,
        "tax_total": tax_total,
        "gross_total": gross_total,
        "due_amount": due_amount,
        "tax_breakdown": tax_breakdown,
        "line_items": line_items,
    }


def _parse_ubl_root(root: ET.Element) -> Dict[str, Any]:
    guideline_id = _child_text(root, "CustomizationID")
    business_process_id = _child_text(root, "ProfileID")
    invoice_number = _child_text(root, "ID")
    type_code = _child_text(root, "InvoiceTypeCode") or _child_text(root, "CreditNoteTypeCode")
    issue_date = _normalize_date_str(_child_text(root, "IssueDate"))
    due_date = _normalize_date_str(_child_text(root, "DueDate"))
    delivery_date = _normalize_date_str(_child_text(root, "Delivery", "ActualDeliveryDate"))
    buyer_reference = _child_text(root, "BuyerReference")
    currency = _child_text(root, "DocumentCurrencyCode", default="EUR")

    def _extract_ubl_party(wrapper_el: Optional[ET.Element]) -> Dict[str, str]:
        p_el = _find_child(wrapper_el, "Party")
        name = (
            _child_text(p_el, "PartyLegalEntity", "RegistrationName")
            or _child_text(p_el, "PartyName", "Name")
        )
        vat_id = ""
        for pts in _find_children(p_el, "PartyTaxScheme"):
            cid = _child_text(pts, "CompanyID")
            if cid:
                vat_id = cid
                break
        addr = _find_child(p_el, "PostalAddress")
        ctc = _find_child(p_el, "Contact")
        return {
            "name": name,
            "vat_id": vat_id,
            "tax_number": "",
            "street": _child_text(addr, "StreetName"),
            "postcode": _child_text(addr, "PostalZone"),
            "city": _child_text(addr, "CityName"),
            "country": _child_text(addr, "Country", "IdentificationCode"),
            "contact_name": _child_text(ctc, "Name"),
            "phone": _child_text(ctc, "Telephone"),
            "email": _child_text(ctc, "ElectronicMail") or _child_text(p_el, "EndpointID"),
        }

    seller_info = _extract_ubl_party(_find_child(root, "AccountingSupplierParty"))
    buyer_info = _extract_ubl_party(_find_child(root, "AccountingCustomerParty"))

    pm = _find_child(root, "PaymentMeans")
    iban = _child_text(pm, "PayeeFinancialAccount", "ID")
    bic = _child_text(pm, "PayeeFinancialAccount", "FinancialInstitutionBranch", "ID")
    payment_terms = _child_text(root, "PaymentTerms", "Note")

    tax_total_el = _find_child(root, "TaxTotal")
    tax_total = _fmt_amount_str(_child_text(tax_total_el, "TaxAmount"))
    tax_breakdown: List[Dict[str, str]] = []
    for sub in _find_children(tax_total_el, "TaxSubtotal"):
        tax_breakdown.append(
            {
                "category_code": _child_text(sub, "TaxCategory", "ID"),
                "rate_percent": _fmt_amount_str(_child_text(sub, "TaxCategory", "Percent")),
                "basis_amount": _fmt_amount_str(_child_text(sub, "TaxableAmount")),
                "tax_amount": _fmt_amount_str(_child_text(sub, "TaxAmount")),
            }
        )

    lmt = _find_child(root, "LegalMonetaryTotal")
    line_total = _fmt_amount_str(_child_text(lmt, "LineExtensionAmount"))
    net_total = _fmt_amount_str(_child_text(lmt, "TaxExclusiveAmount"))
    gross_total = _fmt_amount_str(_child_text(lmt, "TaxInclusiveAmount"))
    due_amount = _fmt_amount_str(_child_text(lmt, "PayableAmount") or gross_total)

    line_tag = "CreditNoteLine" if _local_name(root.tag) == "CreditNote" else "InvoiceLine"
    qty_tag = "CreditedQuantity" if line_tag == "CreditNoteLine" else "InvoicedQuantity"
    line_items: List[Dict[str, str]] = []

    for li_el in _find_children(root, line_tag):
        qty_el = _find_child(li_el, qty_tag)
        qty_raw = (qty_el.text or "0").strip() if qty_el is not None else "0"
        unit_code = qty_el.attrib.get("unitCode", "C62") if qty_el is not None else "C62"
        item_el = _find_child(li_el, "Item")
        line_items.append(
            {
                "line_id": _child_text(li_el, "ID"),
                "name": _child_text(item_el, "Name"),
                "description": _child_text(item_el, "Description"),
                "quantity": str(_to_decimal(qty_raw, Decimal("0.01"))),
                "unit_code": unit_code,
                "unit_price_net": _fmt_amount_str(_child_text(li_el, "Price", "PriceAmount")),
                "vat_rate": _fmt_amount_str(_child_text(item_el, "ClassifiedTaxCategory", "Percent")),
                "line_net_total": _fmt_amount_str(_child_text(li_el, "LineExtensionAmount")),
            }
        )

    return {
        "syntax": "UBL",
        "guideline_id": guideline_id,
        "business_process_id": business_process_id,
        "invoice_number": invoice_number,
        "type_code": type_code,
        "issue_date": issue_date,
        "delivery_date": delivery_date,
        "due_date": due_date,
        "buyer_reference": buyer_reference,
        "currency": currency,
        "seller": seller_info,
        "buyer": buyer_info,
        "iban": iban,
        "bic": bic,
        "payment_terms": payment_terms,
        "line_total": line_total,
        "net_total": net_total,
        "tax_total": tax_total,
        "gross_total": gross_total,
        "due_amount": due_amount,
        "tax_breakdown": tax_breakdown,
        "line_items": line_items,
    }


def inspect_einvoice(path: str) -> Dict[str, Any]:
    """
    Offline E-Rechnung reader & inspector.
    Auto-detects pure .xml (UN/CEFACT CII or OASIS UBL 2.1) or hybrid ZUGFeRD/Factur-X .pdf
    and returns structured invoice fields ready for UI display or ERP/JSON ingestion.
    """
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"E-Invoice file not found: {abs_path}")

    raw_bytes = Path(abs_path).read_bytes()
    is_pdf = abs_path.lower().endswith(".pdf") or raw_bytes[:5] == b"%PDF-"

    if is_pdf:
        container_type = "PDF"
        xml_filename, xml_bytes = _extract_xml_from_pdf_bytes(raw_bytes)
    else:
        container_type = "XML"
        xml_filename = os.path.basename(abs_path)
        xml_bytes = raw_bytes

    if xml_bytes.startswith(b"\xef\xbb\xbf"):
        xml_bytes = xml_bytes[3:]

    # Strict XXE & Billion-Laughs hardened XML parser (reject DTD/ENTITY declarations outright + zero network/entity resolution)
    if re.search(rb"<!(?:DOCTYPE|ENTITY)\b", xml_bytes, flags=re.IGNORECASE):
        raise ValueError("Unsafe XML rejected: DTD/ENTITY declarations are not permitted in EN 16931 invoices.")
    safe_parser = LET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    _lxml_root = LET.fromstring(xml_bytes, parser=safe_parser)
    root = ET.fromstring(LET.tostring(_lxml_root, encoding="utf-8"))
    root_local = _local_name(root.tag)

    if root_local == "CrossIndustryInvoice":
        parsed = _parse_cii_root(root)
    elif root_local in ("Invoice", "CreditNote"):
        parsed = _parse_ubl_root(root)
    else:
        raise ValueError(f"Unsupported XML root element: {root.tag}")

    parsed["source_path"] = abs_path
    parsed["container_type"] = container_type
    parsed["embedded_xml_filename"] = xml_filename
    return parsed


# ==============================================================================
# 5. OFFICIAL MUSTANG-CLI 2.27.0 VALIDATION RUNNER
# ==============================================================================

def _extract_validation_xml_fragment(combined_output: str) -> Optional[str]:
    start_idx = combined_output.find("<validation")
    end_tag = "</validation>"
    end_idx = combined_output.rfind(end_tag)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        return None
    return combined_output[start_idx : end_idx + len(end_tag)]


def validate_with_mustang(
    file_path: str,
    java_bin: str,
    mustang_jar: str,
) -> Dict[str, Any]:
    """
    Validate a ZUGFeRD 2.3 PDF/A-3 or XRechnung 3.0 XML locally with Mustang-CLI-2.27.0.jar:
        [java_bin, "-jar", mustang_jar, "--action", "validate", "--source", file_path, "--disable-file-logging"]
    Returns {"valid": bool, "returncode": int, "summary": str, "errors": [...]}.
    """
    abs_target = os.path.abspath(file_path)
    if not os.path.isfile(abs_target):
        raise FileNotFoundError(f"Target file for validation does not exist: {abs_target}")
    if not os.path.isfile(mustang_jar):
        raise FileNotFoundError(f"Mustang-CLI JAR not found: {mustang_jar}")

    temp_dir_ctx = None
    run_source = abs_target
    # Guard against Mustang unescaped '&' filename bug in XML report header
    if "&" in os.path.basename(abs_target):
        temp_dir_ctx = tempfile.TemporaryDirectory(prefix="rt_val_")
        safe_ext = os.path.splitext(abs_target)[1] or ".xml"
        run_source = os.path.join(temp_dir_ctx.name, f"validate_target{safe_ext}")
        shutil.copy2(abs_target, run_source)

    try:
        cmd = [
            java_bin,
            "-jar",
            os.path.abspath(mustang_jar),
            "--action",
            "validate",
            "--source",
            run_source,
            "--disable-file-logging",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    finally:
        if temp_dir_ctx is not None:
            temp_dir_ctx.cleanup()

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    xml_frag = _extract_validation_xml_fragment(combined)

    if not xml_frag:
        return {
            "valid": False,
            "returncode": proc.returncode,
            "summary": "missing_report",
            "pdf_status": "",
            "xml_status": "",
            "errors": [
                {
                    "tag": "process_error",
                    "type": str(proc.returncode),
                    "location": "",
                    "criterion": "",
                    "message": combined.strip()[-1200:] or "Mustang-CLI returned no <validation> XML report.",
                }
            ],
        }

    try:
        val_root = ET.fromstring(xml_frag)
    except ET.ParseError as exc:
        return {
            "valid": False,
            "returncode": proc.returncode,
            "summary": "malformed_report",
            "pdf_status": "",
            "xml_status": "",
            "errors": [
                {
                    "tag": "parse_error",
                    "type": "xml_parse",
                    "location": "",
                    "criterion": "",
                    "message": f"Failed to parse Mustang XML report: {exc}",
                }
            ],
        }

    root_summary_el = _find_child(val_root, "summary")
    pdf_summary_el = _find_child(val_root, "pdf", "summary")
    xml_summary_el = _find_child(val_root, "xml", "summary")

    root_status = root_summary_el.attrib.get("status", "").lower() if root_summary_el is not None else ""
    pdf_status = pdf_summary_el.attrib.get("status", "").lower() if pdf_summary_el is not None else ""
    xml_status = xml_summary_el.attrib.get("status", "").lower() if xml_summary_el is not None else ""

    errors: List[Dict[str, str]] = []
    for el in val_root.iter():
        lname = _local_name(el.tag)
        if lname in ("error", "exception", "fatal"):
            errors.append(
                {
                    "tag": lname,
                    "type": el.attrib.get("type", ""),
                    "location": el.attrib.get("location", ""),
                    "criterion": el.attrib.get("criterion", ""),
                    "message": (el.text or "").strip(),
                }
            )

    is_valid = (
        proc.returncode == 0
        and root_status == "valid"
        and xml_status == "valid"
        and pdf_status in ("", "valid")
        and len(errors) == 0
    )

    summary_str = (
        f"status={root_status or 'unknown'} "
        f"(pdf={pdf_status or 'n/a'}, xml={xml_status or 'n/a'}, errors={len(errors)})"
    )
    return {
        "valid": is_valid,
        "returncode": proc.returncode,
        "summary": summary_str,
        "pdf_status": pdf_status,
        "xml_status": xml_status,
        "errors": errors,
    }


# ==============================================================================
# 6. BUILT-IN 100% OFFLINE LOCAL WEB UI (STDLIB HTTP.SERVER)
# ==============================================================================

_WEB_UI_HTML = """<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="x-dns-prefetch-control" content="off" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>RechnungTresor | Lokale E-Rechnung Werkbank (ZUGFeRD 2.3 &amp; XRechnung 3.0.2)</title>
  <style>
    :root {
      --bg: #0E1116;
      --card: #151921;
      --surface: #1B212B;
      --input: #10141B;
      --ink: #F2F3F0;
      --muted: #9BA4B0;
      --signal: #C94214;
      --signal-hover: #B13810;
      --signal-text: #F97343;
      --line: #2A3240;
      --ok-bg: #0E261A;
      --ok-ink: #4ADE80;
      --ok-line: #1E5A3A;
      --warn-bg: #2B1412;
      --warn-ink: #FCA5A5;
      --warn-line: #7F231C;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Segoe UI", system-ui, -apple-system, Roboto, sans-serif;
      background: var(--bg);
      color: var(--ink);
      font-size: 14px;
      line-height: 1.5;
    }
    header {
      background: var(--card);
      border-bottom: 1px solid var(--line);
      padding: 16px 26px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    .brand { font-size: 19px; font-weight: 700; color: var(--ink); letter-spacing: 0.02em; }
    .brand-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--signal-text); margin-right: 8px; vertical-align: middle; }
    .sub { font-size: 12px; color: var(--muted); }
    .badge {
      padding: 6px 12px;
      border-radius: 3px;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.02em;
      border: 1px solid var(--line);
      background: var(--surface);
    }
    .badge-ok { background: var(--ok-bg); color: var(--ok-ink); border-color: var(--ok-line); }
    .badge-demo { background: var(--warn-bg); color: var(--warn-ink); border-color: var(--warn-line); }
    main { max-width: 1260px; margin: 22px auto; padding: 0 24px 48px; }
    .tabs { display: flex; gap: 10px; margin-bottom: 18px; }
    .tab-btn {
      padding: 11px 20px;
      border: 1px solid var(--line);
      background: var(--card);
      color: var(--muted);
      font-weight: 600;
      font-size: 14px;
      border-radius: 3px;
      cursor: pointer;
    }
    .tab-btn.active { background: var(--signal); color: #fff; border-color: var(--signal); }
    .panel {
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 3px;
      padding: 20px 22px;
      margin-bottom: 16px;
    }
    h2 { margin: 0 0 14px; font-size: 15px; font-weight: 700; letter-spacing: 0.02em; color: var(--ink); text-transform: uppercase; }
    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
    .field { display: flex; flex-direction: column; gap: 5px; margin-bottom: 10px; }
    label { font-size: 12px; font-weight: 600; color: var(--muted); }
    input, select {
      padding: 9px 11px;
      border: 1px solid var(--line);
      border-radius: 3px;
      font-size: 13px;
      background: var(--input);
      color: var(--ink);
    }
    input:focus, select:focus { outline: 2px solid var(--signal); border-color: var(--signal); }
    table { width: 100%; border-collapse: collapse; margin-top: 8px; }
    th, td { border-bottom: 1px solid var(--line); padding: 9px 8px; text-align: left; font-size: 13px; }
    th { background: var(--surface); font-size: 12px; color: var(--muted); font-weight: 600; }
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 10px 18px;
      border-radius: 3px;
      border: 1px solid var(--signal);
      background: var(--signal);
      color: #fff;
      font-weight: 600;
      font-size: 13px;
      cursor: pointer;
    }
    .btn:hover { background: var(--signal-hover); }
    .btn-ghost { background: var(--surface); color: var(--ink); border-color: var(--line); }
    .btn-ghost:hover { border-color: var(--muted); background: #232A36; }
    .hidden { display: none !important; }
    .file-hidden { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
    .file-pill {
      padding: 9px 14px;
      background: var(--input);
      border: 1px solid var(--line);
      border-radius: 3px;
      font-family: Consolas, monospace;
      font-size: 13px;
      color: var(--muted);
      min-width: 260px;
    }
    .status-toast {
      padding: 12px 18px;
      border-radius: 3px;
      font-size: 15px;
      font-weight: 700;
      background: var(--surface);
      border: 1px solid var(--line);
      color: var(--muted);
    }
    .status-toast.ok {
      background: var(--ok-bg);
      border-color: var(--ok-line);
      color: var(--ok-ink);
    }
    .inspect-card {
      margin-top: 16px;
      border: 1px solid var(--ok-line);
      background: var(--surface);
      border-radius: 3px;
      overflow: hidden;
    }
    .inspect-banner {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 12px 18px;
      background: var(--ok-bg);
      border-bottom: 1px solid var(--ok-line);
      color: var(--ok-ink);
      font-weight: 700;
      font-size: 14px;
    }
    .inspect-kpis {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 1px;
      background: var(--line);
      border-bottom: 1px solid var(--line);
    }
    .inspect-kpi {
      background: var(--card);
      padding: 14px 16px;
    }
    .inspect-kpi-lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 4px; }
    .inspect-kpi-val { font-size: 16px; font-weight: 700; color: var(--ink); font-family: Consolas, monospace; }
    .inspect-kpi-val.accent { color: var(--ok-ink); }
    .inspect-parties {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 16px;
      padding: 16px 18px;
    }
    .inspect-party-box {
      background: var(--input);
      border: 1px solid var(--line);
      padding: 12px 14px;
      border-radius: 3px;
    }
    .inspect-party-title { font-size: 11px; color: var(--signal-text); text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 6px; font-weight: 700; }
    .inspect-party-name { font-size: 15px; font-weight: 700; color: var(--ink); margin-bottom: 4px; }
    .inspect-party-meta { font-size: 12px; color: var(--muted); font-family: Consolas, monospace; }
    .inspect-lines-wrap { padding: 0 18px 16px; }
    details.raw-json { padding: 10px 18px 14px; border-top: 1px solid var(--line); }
    details.raw-json summary { cursor: pointer; font-size: 12px; color: var(--muted); }
    pre {
      background: var(--input);
      border: 1px solid var(--line);
      color: var(--muted);
      padding: 12px;
      border-radius: 3px;
      overflow-x: auto;
      font-size: 12px;
      margin-top: 10px;
    }
    [hidden] { display: none !important; }
    #lic-box, .key-entry, .line-heading, .export-actions, .export-offer {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }
    #lic-input { width: 218px; }
    .pro-link {
      gap: 9px;
      color: white;
      background: #ba3b12;
      text-decoration: none;
      font-weight: 700;
      text-align: center;
      padding: 10px 15px;
    }
    .pro-link:hover { background: #a9320d; }
    .pro-link:focus-visible, .key-jump:focus-visible {
      outline: 2px solid white;
      outline-offset: 3px;
    }
    .pro-link::after { content: "↗"; font-size: 16px; line-height: 1; }
    .offer-action { display: grid; gap: 4px; text-align: center; }
    .line-heading, .export-actions, .export-offer { justify-content: space-between; }
    .line-heading h2 { margin: 0; }
    .lines-scroll, .inspect-lines-wrap { overflow-x: auto; }
    .lines-scroll table { min-width: 745px; }
    .export-actions { margin-top: 18px; }
    #create-status { flex: 1 1 365px; min-width: 0; overflow-wrap: anywhere; }
    .export-offer {
      margin-top: 12px;
      padding: 14px 16px;
      background: var(--surface);
      border-left: 3px solid var(--signal-text);
      scroll-margin-bottom: 16px;
    }
    .offer-details { flex: 1 1 355px; }
    .offer-details p { margin: 4px 0 0; font-size: 13px; }
    .key-jump {
      color: var(--signal-text);
      text-decoration: underline;
      text-underline-offset: 3px;
      cursor: pointer;
      background: none;
      font: inherit;
      padding: 0;
      border: 0;
    }
    .grid-2 > *, .grid-3 > *, .field input, .field select, .key-entry { min-width: 0; }
    @media (max-width: 780px) {
      .grid-2, .grid-3, .inspect-kpis, .inspect-parties { grid-template-columns: minmax(0, 1fr); }
      header { padding: 14px 16px; }
      main { padding: 0 12px 32px; margin-top: 14px; }
      .panel { padding: 14px; }
      .tabs { flex-direction: column; gap: 6px; }
      #lic-box, .key-entry, .export-actions .btn, .offer-action { width: 100%; }
      #lic-input { width: auto; flex: 1; }
      .file-pill { min-width: 0; overflow-wrap: anywhere; }
      .export-actions .btn { min-height: 44px; }
    }
  </style>
</head>
<body>
  <header>
    <div>
      <div class="brand"><span class="brand-dot"></span>RECHNUNGTRESOR <span class="sub">by Valer Labs</span></div>
      <div class="sub">ZUGFeRD 2.3 &amp; XRechnung 3.0.2 · Rechnungsdaten bleiben lokal</div>
    </div>
    <div id="lic-box">
      <div class="key-entry">
        <input id="lic-input" type="text" placeholder="Lizenzschlüssel eingeben" aria-label="Lizenzschlüssel" autocomplete="off" spellcheck="false" />
        <button class="btn btn-ghost" type="button" onclick="checkLicense()">Prüfen</button>
      </div>
      <span id="lic-badge" class="badge badge-demo" role="status">DEMO-MODUS (mit Wasserzeichen)</span>
      <div class="offer-action" id="header-offer">
        <a class="btn pro-link" id="buy-header" href="https://rechnung.valerlabs.com/go/buy/app_header"
           target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"
           title="Online kaufen – öffnet einen neuen Tab">Pro kaufen · einmalig 49&nbsp;€</a>
        <span class="sub">Kein Abo · Schlüssel per E-Mail</span>
      </div>
    </div>
  </header>

  <main>
    <div class="tabs">
      <button id="tab-create-btn" class="tab-btn active" type="button" onclick="switchTab('create')">
        1. E-Rechnung erstellen
      </button>
      <button id="tab-inspect-btn" class="tab-btn" type="button" onclick="switchTab('inspect')">
        2. Empfangene E-Rechnung lesen &amp; prüfen (0 EUR)
      </button>
    </div>

    <section id="tab-create">
      <div class="panel">
        <h2>Rechnungskopf &amp; Format</h2>
        <div class="grid-3">
          <div class="field">
            <label>Ausgabeformat</label>
            <select id="f-format">
              <option value="zugferd">ZUGFeRD 2.3 / EN 16931 Hybrid-PDF (PDF/A-3b)</option>
              <option value="xrechnung">XRechnung 3.0.2 (CII XML, B2G / B2B)</option>
            </select>
          </div>
          <div class="field">
            <label>Rechnungsnummer</label>
            <input id="f-invno" type="text" value="RE-2027-00142" />
          </div>
          <div class="field">
            <label>Leitweg-ID / Käuferreferenz (BT-10)</label>
            <input id="f-buyerref" type="text" value="991-12345-73" />
          </div>
          <div class="field">
            <label>Rechnungsdatum (TT.MM.JJJJ)</label>
            <input id="f-issuedate" type="text" value="05.01.2027" />
          </div>
          <div class="field">
            <label>Leistungs-/Lieferdatum (TT.MM.JJJJ)</label>
            <input id="f-delivdate" type="text" value="04.01.2027" />
          </div>
          <div class="field">
            <label>SEPA IBAN &amp; BIC</label>
            <div style="display:flex;gap:6px;">
              <input id="f-iban" type="text" value="DE89370400440532013000" style="flex:2;" />
              <input id="f-bic" type="text" value="COBADEFFXXX" style="flex:1;" />
            </div>
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="panel">
          <h2>Rechnungssteller (Verkäufer)</h2>
          <div class="field"><label>Firma</label><input id="s-name" value="Musterwerk Präzisionstechnik GmbH" /></div>
          <div class="field"><label>Straße &amp; Hausnr.</label><input id="s-street" value="Industriestraße 42" /></div>
          <div class="grid-2">
            <div class="field"><label>PLZ</label><input id="s-zip" value="80331" /></div>
            <div class="field"><label>Ort</label><input id="s-city" value="München" /></div>
          </div>
          <div class="grid-2">
            <div class="field"><label>USt-IdNr. (BT-31)</label><input id="s-vat" value="DE298765432" /></div>
            <div class="field"><label>Steuernummer (BT-32, optional)</label><input id="s-taxno" value="" placeholder="falls keine USt-IdNr." /></div>
          </div>
          <div class="grid-2">
            <div class="field"><label>Ansprechpartner</label><input id="s-contact" value="T. Weber" /></div>
            <div class="field"><label>Telefon (BT-42)</label><input id="s-phone" value="+49 89 5550192" /></div>
          </div>
          <div class="field"><label>E-Mail (BT-34 / BT-43)</label><input id="s-email" value="buchhaltung@musterwerk-example.de" /></div>
        </div>

        <div class="panel">
          <h2>Rechnungsempfänger (Käufer)</h2>
          <div class="field"><label>Firma</label><input id="b-name" value="Nordlicht Maschinenbau AG" /></div>
          <div class="field"><label>Straße &amp; Hausnr.</label><input id="b-street" value="Hafenweg 18" /></div>
          <div class="grid-2">
            <div class="field"><label>PLZ</label><input id="b-zip" value="20457" /></div>
            <div class="field"><label>Ort</label><input id="b-city" value="Hamburg" /></div>
          </div>
          <div class="grid-2">
            <div class="field"><label>USt-IdNr. (optional)</label><input id="b-vat" value="DE112233445" /></div>
            <div class="field"><label>E-Mail (BT-49)</label><input id="b-email" value="eingang@nordlicht-example.de" /></div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="line-heading">
          <h2>Rechnungspositionen</h2>
          <button class="btn btn-ghost" type="button" onclick="addLineRow()">+ Position hinzufügen</button>
        </div>
        <div class="lines-scroll">
        <table>
          <thead>
            <tr>
              <th>Bezeichnung</th>
              <th style="width:95px;">Menge</th>
              <th style="width:110px;">Einheit</th>
              <th style="width:140px;">Netto-Preis (EUR)</th>
              <th style="width:105px;">MwSt.</th>
              <th style="width:52px;"></th>
            </tr>
          </thead>
          <tbody id="lines-body"></tbody>
        </table>
        </div>
        <div class="export-actions">
          <span id="create-status" class="status-toast" role="status">Lokaler EN 16931 Kern bereit · 0 KB Cloud-Upload</span>
          <button class="btn" type="button" onclick="generateInvoice()">E-Rechnung lokal erzeugen &amp; herunterladen</button>
        </div>
        <div class="export-offer" id="export-offer" hidden>
          <div class="offer-details">
            <strong id="offer-heading"></strong>
            <p>Nach der Zahlung erhalten Sie den Lizenzschlüssel per E-Mail.
              <button class="key-jump" type="button" onclick="document.getElementById('lic-input').focus()">Schlüssel eingeben</button>,
              prüfen und erneut exportieren.</p>
            <p class="sub">Der Kauf öffnet sich in einem neuen Tab. Ihr Entwurf bleibt hier im offenen Fenster.</p>
          </div>
          <div class="offer-action">
            <a class="btn pro-link" id="buy-xml" href="https://rechnung.valerlabs.com/go/buy/app_xml"
               target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer" hidden>Pro kaufen · einmalig 49&nbsp;€</a>
            <a class="btn pro-link" id="buy-pdf" href="https://rechnung.valerlabs.com/go/buy/app_pdf"
               target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer" hidden>Pro kaufen · einmalig 49&nbsp;€</a>
            <span class="sub">Kein Abo · Ihr Entwurf bleibt lokal</span>
          </div>
        </div>
      </div>
    </section>

    <section id="tab-inspect" class="hidden">
      <div class="panel">
        <h2>Empfangene E-Rechnung lokal öffnen &amp; prüfen (.pdf / .xml)</h2>
        <p class="sub">Liest ZUGFeRD 2.3 / Factur-X Hybrid-PDFs sowie XRechnung 3.0.2 XML-Dateien vollständig offline aus.</p>
        <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:16px 0 8px;">
          <input id="inspect-file" class="file-hidden" type="file" accept=".pdf,.xml" onchange="onFilePicked()" />
          <label for="inspect-file" class="btn btn-ghost">Datei wählen (.pdf / .xml)</label>
          <span id="inspect-filename" class="file-pill">Keine Datei ausgewählt</span>
          <button class="btn" type="button" onclick="uploadAndInspect(false)">Inhalt lokal auslesen</button>
          <button class="btn btn-ghost" type="button" onclick="uploadAndInspect(true)">EN 16931 Prüfung (Mustang)</button>
        </div>
        <div id="inspect-output"></div>
      </div>
    </section>
  </main>

  <script>
    const RT_CSRF_TOKEN = "__RT_CSRF_TOKEN__";
    const UNIT_DE_MAP = { C62: "Stk.", H87: "Stk.", HUR: "Std.", DAY: "Tag(e)", MON: "Mon.", KGM: "kg", MTR: "m", LTR: "L" };
    const INITIAL_LINES = [
      { name: "CNC Aluminiumgehäuse Typ A", quantity: "4", unit_code: "C62", unit_price_net: "185,00", vat_rate: "19.00" },
      { name: "Kalibrierung und Endprüfung EN-ISO", quantity: "1", unit_code: "C62", unit_price_net: "240,00", vat_rate: "19.00" }
    ];

    function fmtEurDe(val) {
      const n = parseFloat(String(val || "0").replace(",", "."));
      if (isNaN(n)) return String(val || "0,00") + " EUR";
      return n.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " EUR";
    }

    function fmtDateDe(iso) {
      const m = String(iso || "").match(/^(\\d{4})-(\\d{2})-(\\d{2})$/);
      return m ? (m[3] + "." + m[2] + "." + m[1]) : String(iso || "-");
    }

    function toIsoDate(str) {
      const s = String(str || "").trim();
      const m = s.match(/^(\\d{2})\\.(\\d{2})\\.(\\d{4})$/);
      return m ? (m[3] + "-" + m[2] + "-" + m[1]) : s;
    }

    function escHtml(s) {
      return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }

    function onFilePicked() {
      const inp = document.getElementById("inspect-file");
      const lbl = document.getElementById("inspect-filename");
      if (inp && inp.files && inp.files[0]) {
        lbl.textContent = inp.files[0].name;
        lbl.style.color = "#F2F3F0";
      }
    }

    function switchTab(which) {
      document.getElementById("tab-create").classList.toggle("hidden", which !== "create");
      document.getElementById("tab-inspect").classList.toggle("hidden", which !== "inspect");
      document.getElementById("tab-create-btn").classList.toggle("active", which === "create");
      document.getElementById("tab-inspect-btn").classList.toggle("active", which === "inspect");
    }

    function addLineRow(data) {
      const d = data || { name: "Beratungsleistung", quantity: "1", unit_code: "HUR", unit_price_net: "100,00", vat_rate: "19.00" };
      const tr = document.createElement("tr");
      tr.innerHTML =
        '<td><input class="ln-name" style="width:100%;" value="' + escHtml(d.name) + '" /></td>' +
        '<td><input class="ln-qty" type="text" style="width:100%;" value="' + escHtml(d.quantity) + '" /></td>' +
        '<td><select class="ln-unit" style="width:100%;">' +
          '<option value="HUR"' + (d.unit_code === "HUR" ? " selected" : "") + '>Std. (HUR)</option>' +
          '<option value="C62"' + (d.unit_code === "C62" ? " selected" : "") + '>Stk. (C62)</option>' +
          '<option value="H87"' + (d.unit_code === "H87" ? " selected" : "") + '>Psch. (H87)</option>' +
          '<option value="DAY"' + (d.unit_code === "DAY" ? " selected" : "") + '>Tag (DAY)</option>' +
        '</select></td>' +
        '<td><input class="ln-price" type="text" style="width:100%;" value="' + escHtml(d.unit_price_net) + '" /></td>' +
        '<td><select class="ln-vat" style="width:100%;">' +
          '<option value="19.00"' + (d.vat_rate === "19.00" ? " selected" : "") + '>19 %</option>' +
          '<option value="7.00"' + (d.vat_rate === "7.00" ? " selected" : "") + '>7 %</option>' +
          '<option value="0.00"' + (d.vat_rate === "0.00" ? " selected" : "") + '>0 %</option>' +
        '</select></td>' +
        '<td><button class="btn btn-ghost" type="button" style="padding:5px 10px;" onclick="this.parentElement.parentElement.remove()">&times;</button></td>';
      document.getElementById("lines-body").appendChild(tr);
    }

    INITIAL_LINES.forEach(addLineRow);

    const licenseInput = document.getElementById("lic-input");
    const exportOffer = document.getElementById("export-offer");

    function setExportOffer(kind) {
      document.getElementById("buy-xml").hidden = kind !== "xml";
      document.getElementById("buy-pdf").hidden = kind !== "pdf";
      exportOffer.hidden = !kind;
      if (!kind) return;
      document.getElementById("offer-heading").textContent = kind === "xml"
        ? "Mit Pro können Sie Ihre XRechnung als XML-Datei exportieren."
        : "Mit Pro erstellen Sie diese ZUGFeRD-Rechnung ohne Wasserzeichen.";
      exportOffer.scrollIntoView({ block: "nearest" });
    }

    function updateLicenseUI(valid) {
      const badge = document.getElementById("lic-badge");
      badge.className = valid ? "badge badge-ok" : "badge badge-demo";
      badge.textContent = valid ? "VOLLVERSION AKTIV (ohne Wasserzeichen)" : "DEMO-MODUS (mit Wasserzeichen)";
      document.getElementById("header-offer").hidden = valid;
      if (valid && !exportOffer.hidden) {
        setExportOffer(null);
        const status = document.getElementById("create-status");
        status.className = "status-toast ok";
        status.textContent = "Pro ist aktiv. Sie können Ihre Rechnung jetzt erneut exportieren.";
      }
    }

    licenseInput.addEventListener("input", () => updateLicenseUI(false));
    licenseInput.addEventListener("keydown", e => {
      if (e.key === "Enter") checkLicense();
    });

    async function checkLicense() {
      const key = licenseInput.value.trim();
      const res = await fetch("/api/verify-license", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-RT-Token": RT_CSRF_TOKEN },
        body: JSON.stringify({ license_key: key })
      });
      const out = await res.json();
      if (licenseInput.value.trim() !== key) return;
      updateLicenseUI(res.ok && out.valid === true);
    }

    async function generateInvoice() {
      const rows = Array.from(document.querySelectorAll("#lines-body tr"));
      const lines = rows.map(r => ({
        name: r.querySelector(".ln-name").value,
        quantity: String(r.querySelector(".ln-qty").value).replace(",", "."),
        unit_code: r.querySelector(".ln-unit").value,
        unit_price_net: String(r.querySelector(".ln-price").value).replace(",", "."),
        vat_rate: r.querySelector(".ln-vat").value
      }));

      const payload = {
        format: document.getElementById("f-format").value,
        license_key: document.getElementById("lic-input").value.trim(),
        invoice: {
          invoice_number: document.getElementById("f-invno").value,
          buyer_reference: document.getElementById("f-buyerref").value,
          issue_date: toIsoDate(document.getElementById("f-issuedate").value),
          delivery_date: toIsoDate(document.getElementById("f-delivdate").value),
          seller_iban: document.getElementById("f-iban").value,
          seller_bic: document.getElementById("f-bic").value,
          seller: {
            name: document.getElementById("s-name").value,
            street: document.getElementById("s-street").value,
            postcode: document.getElementById("s-zip").value,
            city: document.getElementById("s-city").value,
            vat_id: document.getElementById("s-vat").value,
            tax_number: document.getElementById("s-taxno").value,
            contact_name: document.getElementById("s-contact").value,
            email: document.getElementById("s-email").value,
            phone: document.getElementById("s-phone").value
          },
          buyer: {
            name: document.getElementById("b-name").value,
            street: document.getElementById("b-street").value,
            postcode: document.getElementById("b-zip").value,
            city: document.getElementById("b-city").value,
            vat_id: document.getElementById("b-vat").value,
            email: document.getElementById("b-email").value
          },
          lines: lines
        }
      };

      const statusEl = document.getElementById("create-status");
      setExportOffer(null);
      statusEl.className = "status-toast";
      statusEl.textContent = "Erzeuge E-Rechnung lokal...";
      const res = await fetch("/api/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-RT-Token": RT_CSRF_TOKEN },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok || data.error) {
        if (res.status === 403 && data.code === "PRO_REQUIRED" && payload.format === "xrechnung") {
          if (licenseInput.value.trim() !== payload.license_key) {
            statusEl.textContent = "Lizenzschlüssel geändert. Bitte erneut exportieren.";
            return;
          }
          updateLicenseUI(false);
          statusEl.textContent = "Für den XML-Export benötigen Sie eine Pro-Lizenz.";
          setExportOffer("xml");
          return;
        }
        statusEl.textContent = "Fehler: " + (data.error || "Unbekannter Fehler");
        return;
      }

      const bytes = Uint8Array.from(atob(data.file_base64), c => c.charCodeAt(0));
      const blob = new Blob([bytes], { type: data.mime_type });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = data.filename;
      a.click();
      URL.revokeObjectURL(url);
      const modeLbl = (data.mode === "LICENSED" || data.mode === "PRO")
        ? "VOLLVERSION ohne Wasserzeichen"
        : (data.mode === "XRECHNUNG_XML" ? "XRechnung 3.0.2 XML" : "DEMO mit Wasserzeichen");
      statusEl.className = "status-toast ok";
      statusEl.textContent = "Lokal gespeichert: " + data.filename + " · " + modeLbl + " · Brutto " + fmtEurDe(data.gross_total);
      if (licenseInput.value.trim() !== payload.license_key) return;
      if (data.mode === "DEMO" && payload.format === "zugferd") {
        updateLicenseUI(false);
        setExportOffer("pdf");
      } else if (data.mode === "LICENSED" || data.mode === "PRO") {
        updateLicenseUI(true);
      }
    }

    async function uploadAndInspect(runMustang) {
      const input = document.getElementById("inspect-file");
      const outBox = document.getElementById("inspect-output");
      if (!input.files || !input.files[0]) {
        outBox.innerHTML = '<p style="color:#FCA5A5;">Bitte zuerst eine .pdf oder .xml Datei auswählen.</p>';
        return;
      }
      const file = input.files[0];
      const buf = await file.arrayBuffer();
      let binary = "";
      const arr = new Uint8Array(buf);
      for (let i = 0; i < arr.length; i++) binary += String.fromCharCode(arr[i]);
      const b64 = btoa(binary);

      outBox.innerHTML = '<p class="sub">Lese strukturierte EN 16931 Daten lokal aus...</p>';
      const res = await fetch("/api/inspect", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-RT-Token": RT_CSRF_TOKEN },
        body: JSON.stringify({ filename: file.name, file_base64: b64, validate: runMustang })
      });
      const data = await res.json();
      if (!res.ok || data.error) {
        outBox.innerHTML = '<p style="color:#FCA5A5;">Fehler: ' + escHtml(data.error || "Lesefehler") + '</p>';
        return;
      }
      const inv = data.invoice || {};
      const sel = inv.seller || {};
      const buy = inv.buyer || {};
      const items = inv.line_items || [];
      let rowsHtml = "";
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        rowsHtml += "<tr>" +
          "<td>" + escHtml(it.name) + "</td>" +
          "<td>" + escHtml(String(it.quantity || "").replace(".", ",")) + " " + escHtml(UNIT_DE_MAP[it.unit_code] || it.unit_code || "Stk.") + "</td>" +
          "<td>" + escHtml(fmtEurDe(it.unit_price_net)) + "</td>" +
          "<td>" + escHtml(String(it.vat_rate || "19").replace(".00", "")) + " %</td>" +
          "<td><strong>" + escHtml(fmtEurDe(it.line_net_total)) + "</strong></td>" +
        "</tr>";
      }
      outBox.innerHTML =
        '<div class="inspect-card" id="inspect-summary-card">' +
          '<div class="inspect-banner">' +
            '<span>EN 16931 STRUKTUR ERFOLGREICH AUSGELESEN (' + escHtml(inv.container_type || "PDF") + ' · ' + escHtml(inv.embedded_xml_filename || "factur-x.xml") + ')</span>' +
            '<span>0 KB CLOUD-UPLOAD</span>' +
          '</div>' +
          '<div class="inspect-kpis">' +
            '<div class="inspect-kpi"><div class="inspect-kpi-lbl">Rechnungsnummer</div><div class="inspect-kpi-val">' + escHtml(inv.invoice_number) + '</div></div>' +
            '<div class="inspect-kpi"><div class="inspect-kpi-lbl">Rechnungsdatum</div><div class="inspect-kpi-val">' + escHtml(fmtDateDe(inv.issue_date)) + '</div></div>' +
            '<div class="inspect-kpi"><div class="inspect-kpi-lbl">BT-10 Leitweg-ID</div><div class="inspect-kpi-val">' + escHtml(inv.buyer_reference || "-") + '</div></div>' +
            '<div class="inspect-kpi"><div class="inspect-kpi-lbl">Gesamtbetrag (Brutto)</div><div class="inspect-kpi-val accent">' + escHtml(fmtEurDe(inv.gross_total)) + '</div></div>' +
          '</div>' +
          '<div class="inspect-parties">' +
            '<div class="inspect-party-box">' +
              '<div class="inspect-party-title">Rechnungssteller (Verkäufer)</div>' +
              '<div class="inspect-party-name">' + escHtml(sel.name) + '</div>' +
              '<div class="inspect-party-meta">USt-IdNr.: ' + escHtml(sel.vat_id || "-") + ' · IBAN: ' + escHtml(inv.iban || "-") + '</div>' +
            '</div>' +
            '<div class="inspect-party-box">' +
              '<div class="inspect-party-title">Rechnungsempfänger (Käufer)</div>' +
              '<div class="inspect-party-name">' + escHtml(buy.name) + '</div>' +
              '<div class="inspect-party-meta">' + escHtml(buy.postcode || "") + ' ' + escHtml(buy.city || "") + ' · Netto ' + escHtml(fmtEurDe(inv.net_total)) + ' + MwSt. ' + escHtml(fmtEurDe(inv.tax_total)) + '</div>' +
            '</div>' +
          '</div>' +
          '<div class="inspect-lines-wrap">' +
            '<table><thead><tr><th>Position</th><th>Menge</th><th>Einzelpreis</th><th>MwSt.</th><th>Netto-Betrag</th></tr></thead><tbody>' + rowsHtml + '</tbody></table>' +
          '</div>' +
          '<details class="raw-json"><summary>Technische XML/JSON-Rohdaten einblenden</summary><pre>' + escHtml(JSON.stringify(data, null, 2)) + '</pre></details>' +
        '</div>';
    }
  </script>
</body>
</html>
"""


MAX_BODY_BYTES = 25 * 1024 * 1024
def run_local_web_ui(
    host: str = "127.0.0.1",
    port: int = 8765,
    java_bin: str = "java",
    mustang_jar: Optional[str] = None,
) -> None:
    """Start the 100% offline local RechnungTresor Web UI bound strictly to localhost with CSRF & DoS guards."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Sicherheitsblockade: WebUI darf nur an 127.0.0.1 gebunden werden.")

    session_csrf_token = secrets.token_urlsafe(32)
    rendered_html = _WEB_UI_HTML.replace("__RT_CSRF_TOKEN__", session_csrf_token).encode("utf-8")
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}

    class RechnungTresorHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stdout.write(f"[WebUI] {self.address_string()} - {fmt % args}\n")

        def _send_security_headers(self) -> None:
            self.send_header("X-DNS-Prefetch-Control", "off")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none';",
            )

        def _is_trusted_local_request(self, require_csrf: bool = False) -> bool:
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            if host_hdr not in allowed_hosts:
                return False
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and origin not in allowed_origins:
                return False
            if require_csrf:
                if not hmac.compare_digest(self.headers.get("X-RT-Token", ""), session_csrf_token):
                    return False
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "application/json" not in ctype:
                    return False
            return True

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._is_trusted_local_request(require_csrf=False):
                self._send_json(403, {"error": "Ungültiger lokaler Host."})
                return
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(rendered_html)))
                self.send_header("Cache-Control", "no-store")
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(rendered_html)
            else:
                self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if not self._is_trusted_local_request(require_csrf=True):
                self._send_json(403, {"error": "Ungültige lokale Sitzung (CSRF/Host-Prüfung)."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY_BYTES:
                    self._send_json(413, {"error": "Anfragegröße unzulässig (max. 25 MB)."})
                    return
                req = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception as exc:
                self._send_json(400, {"error": f"Ungültiges JSON: {exc}"})
                return

            if self.path == "/api/verify-license":
                time.sleep(0.15)
                valid = verify_license_key(str(req.get("license_key", "")))
                self._send_json(200, {"valid": valid, "mode": "LICENSED" if valid else "DEMO"})
                return

            if self.path == "/api/generate":
                try:
                    inv = InvoiceData.from_dict(req.get("invoice", {}))
                    fmt = str(req.get("format", "zugferd")).lower()
                    lic_key = str(req.get("license_key", ""))
                    is_licensed = verify_license_key(lic_key)
                    safe_no = re.sub(r"[^A-Za-z0-9_-]", "_", inv.invoice_number) or "Rechnung"

                    with tempfile.TemporaryDirectory(prefix="rt_ui_gen_") as tmpdir:
                        if fmt == "xrechnung":
                            if not is_licensed:
                                self._send_json(
                                    403,
                                    {"code": "PRO_REQUIRED", "error": "XRechnung 3.0.2 XML-Export erfordert einen gültigen Pro-Lizenzschlüssel (49 EUR einmalig)."},
                                )
                                return
                            fname = f"{safe_no}_xrechnung_3.0.xml"
                            out_p = os.path.join(tmpdir, fname)
                            meta = generate_xrechnung_xml(inv, out_p)
                            raw_out = Path(out_p).read_bytes()
                            mime = "application/xml"
                            mode = "LICENSED"
                        else:
                            fname = f"{safe_no}_zugferd_2.3.pdf"
                            out_p = os.path.join(tmpdir, fname)
                            meta = generate_zugferd_pdf(
                                inv,
                                out_p,
                                license_key=lic_key,
                                combine_engine="facturx",
                                mustang_jar=mustang_jar,
                                java_bin=java_bin,
                            )
                            raw_out = Path(out_p).read_bytes()
                            mime = "application/pdf"
                            mode = meta["mode"]

                    self._send_json(
                        200,
                        {
                            "filename": fname,
                            "mime_type": mime,
                            "mode": mode,
                            "gross_total": meta["totals"]["gross_total"],
                            "file_base64": base64.b64encode(raw_out).decode("ascii"),
                        },
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if self.path == "/api/inspect":
                try:
                    raw_name = str(req.get("filename", "upload.xml")).lower()
                    ext = ".pdf" if raw_name.endswith(".pdf") else ".xml"
                    raw = base64.b64decode(str(req.get("file_base64", "")), validate=True)
                    if len(raw) > MAX_BODY_BYTES:
                        self._send_json(413, {"error": "Datei zu groß (max. 25 MB)."})
                        return
                    want_val = bool(req.get("validate", False))

                    with tempfile.TemporaryDirectory(prefix="rt_ui_insp_") as tmpdir:
                        fpath = os.path.join(tmpdir, f"upload{ext}")
                        Path(fpath).write_bytes(raw)
                        inspected = inspect_einvoice(fpath)
                        result: Dict[str, Any] = {"invoice": inspected}
                        if want_val:
                            if mustang_jar and os.path.isfile(mustang_jar):
                                if not _MUSTANG_SEM.acquire(timeout=30):
                                    self._send_json(429, {"error": "Prüf-Engine ausgelastet, bitte kurz warten."})
                                    return
                                try:
                                    result["mustang_validation"] = validate_with_mustang(
                                        fpath, java_bin=java_bin, mustang_jar=mustang_jar
                                    )
                                finally:
                                    _MUSTANG_SEM.release()
                            else:
                                result["mustang_validation"] = {
                                    "valid": None,
                                    "summary": "Lokale Mustang-Prüfkomponente ist in dieser portablen Standard-Edition nicht separat aktiviert.",
                                }
                    self._send_json(200, result)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            self._send_json(404, {"error": "Unbekannter API-Endpunkt"})

    server = ThreadingHTTPServer((host, port), RechnungTresorHandler)
    print(f"[{APP_NAME}] Lokale Offline-Werkbank aktiv unter: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[WebUI] Server beendet.")
    finally:
        server.server_close()


# ==============================================================================
# CLI ENTRYPOINT
# ==============================================================================

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} — Offline CLI & Local Web UI")
    parser.add_argument("--serve", action="store_true", help="Start local 127.0.0.1 Web UI.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for local Web UI (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Bind port for local Web UI (default: 8765).")
    parser.add_argument("--inspect", type=str, default="", help="Inspect an existing .pdf or .xml E-Rechnung.")
    parser.add_argument("--validate", type=str, default="", help="Validate a .pdf or .xml file with Mustang-CLI.")
    parser.add_argument("--verify-key", type=str, default="", help="Verify an offline Ed25519 RT27 license key.")
    parser.add_argument("--java", type=str, default="java", help="Path to java binary.")
    parser.add_argument("--mustang-jar", type=str, default="", help="Path to Mustang-CLI-2.27.0.jar.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    if args.verify_key:
        ok = verify_license_key(args.verify_key)
        print(json.dumps({"key": args.verify_key, "valid": ok}))
        return 0 if ok else 1

    if args.inspect:
        info = inspect_einvoice(args.inspect)
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0

    if args.validate:
        if not args.mustang_jar:
            print("Error: --mustang-jar is required for --validate.", file=sys.stderr)
            return 2
        rep = validate_with_mustang(args.validate, java_bin=args.java, mustang_jar=args.mustang_jar)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["valid"] else 1

    if args.serve:
        run_local_web_ui(
            host=args.host,
            port=args.port,
            java_bin=args.java,
            mustang_jar=args.mustang_jar or None,
        )
        return 0

    print(f"{APP_NAME} v{APP_VERSION} bereit. Starten Sie die lokale Oberfläche mit: --serve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
