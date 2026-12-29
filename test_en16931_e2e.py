#!/usr/bin/env python3
"""End-to-end real verification of RechnungTresor against official Mustang-CLI 2.27.0."""
import datetime
import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, "/Users/binxu/overseas-new-business/rechnungtresor")
import rechnungtresor_core as rt

JAVA = "/Users/binxu/overseas-new-business/tools/jre21/Contents/Home/bin/java"
MUSTANG = "/Users/binxu/overseas-new-business/tools/mustang/Mustang-CLI-2.27.0.jar"
OUT = "/Users/binxu/overseas-new-business/rechnungtresor/out_test"
os.makedirs(OUT, exist_ok=True)

inv = rt.InvoiceData(
    invoice_number="RE-2027-00142",
    issue_date=datetime.date(2027, 1, 5),
    delivery_date=datetime.date(2027, 1, 4),
    seller=rt.Party(
        name="Musterwerk Praezisionstechnik GmbH",
        street="Industriestrasse 42",
        postcode="80331",
        city="Muenchen",
        country="DE",
        vat_id="DE298765432",
        email="buchhaltung@musterwerk-example.de",
        phone="+49 89 5550192",
        contact_name="T. Weber",
    ),
    buyer=rt.Party(
        name="Nordlicht Maschinenbau AG",
        street="Hafenweg 18",
        postcode="20457",
        city="Hamburg",
        country="DE",
        vat_id="DE112233445",
        email="eingang@nordlicht-example.de",
    ),
    lines=[
        rt.InvoiceLine(name="CNC Aluminiumgehaeuse Typ A", quantity=Decimal("4"), unit_price_net=Decimal("185.00"), vat_rate=Decimal("19.00")),
        rt.InvoiceLine(name="Kalibrierung und Endpruefung EN-ISO", quantity=Decimal("1"), unit_price_net=Decimal("240.00"), vat_rate=Decimal("19.00")),
    ],
    seller_iban="DE89370400440532013000",
    seller_bic="COBADEFFXXX",
    buyer_reference=rt.compute_leitweg_id("991", "12345"),
    payment_terms_text="Zahlbar innerhalb von 14 Tagen ohne Abzug.",
)

demo_pdf = os.path.join(OUT, "demo_zugferd_23.pdf")
pro_pdf = os.path.join(OUT, "pro_zugferd_23.pdf")
xr_xml = os.path.join(OUT, "pro_xrechnung_30.xml")

pro_key = rt.generate_license_key("PRO1", "2027")
assert rt.verify_license_key(pro_key), "Valid key failed verify"
assert not rt.verify_license_key("RT27-FAKE-0000-0000"), "Fake key passed verify"
print("LICENSE_TEST: PASS (key format ok, fake rejected)")

r1 = rt.generate_zugferd_pdf(inv, demo_pdf, license_key="", java_bin=JAVA, mustang_jar=MUSTANG)
r2 = rt.generate_zugferd_pdf(inv, pro_pdf, license_key=pro_key, java_bin=JAVA, mustang_jar=MUSTANG)
r3 = rt.generate_xrechnung_xml(inv, xr_xml)
print("GEN_DEMO:", {k: v for k, v in r1.items() if k != "xml_bytes"})
print("GEN_PRO:", {k: v for k, v in r2.items() if k != "xml_bytes"})
print("GEN_XR:", {k: v for k, v in r3.items() if k != "xml_bytes"})

insp_pdf = rt.inspect_einvoice(pro_pdf)
insp_xml = rt.inspect_einvoice(xr_xml)
print("INSPECT_PDF:", insp_pdf.get("invoice_number"), insp_pdf.get("grand_total"), len(insp_pdf.get("lines", [])))
print("INSPECT_XML:", insp_xml.get("invoice_number"), insp_xml.get("grand_total"), len(insp_xml.get("lines", [])))

for label, fpath in [("ZUGFeRD_DEMO", demo_pdf), ("ZUGFeRD_PRO", pro_pdf), ("XRechnung_3.0", xr_xml)]:
    vres = rt.validate_with_mustang(fpath, JAVA, MUSTANG)
    print(f"MUSTANG [{label}]: valid={vres.get('valid')} rc={vres.get('returncode')} errors={len(vres.get('errors', []))}")
    if not vres.get("valid"):
        print("  DETAILS:", json.dumps(vres, ensure_ascii=False)[:1500])
