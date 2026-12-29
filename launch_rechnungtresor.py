#!/usr/bin/env python3
"""
RechnungTresor by Valer Labs — Windows/macOS Desktop Entrypoint
Double-click to start the 100% local offline e-invoice workbench and open your browser.
"""
import argparse
import datetime
from decimal import Decimal
import os
import socket
import sys
import tempfile
import threading
import time
import webbrowser

import rechnungtresor_core as rt


def pick_port(preferred: int = 8765) -> int:
    for p in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return preferred


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="RechnungTresor Local Offline E-Invoice Workbench")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        # Headless self-verification for clean-machine QA
        inv = rt.InvoiceData(
            invoice_number="RE-2027-SELFTEST",
            issue_date=datetime.date(2027, 1, 5),
            delivery_date=datetime.date(2027, 1, 4),
            seller=rt.Party(
                name="Musterwerk GmbH", street="Industriestrasse 42", postcode="80331",
                city="Muenchen", country="DE", vat_id="DE298765432",
                email="rechnung@musterwerk-example.de", phone="+49 89 5550192", contact_name="T. Weber",
            ),
            buyer=rt.Party(
                name="Nordlicht AG", street="Hafenweg 18", postcode="20457",
                city="Hamburg", country="DE", vat_id="DE112233445",
                email="eingang@nordlicht-example.de",
            ),
            lines=[
                rt.InvoiceLine(name="Industrie-Bauteil Typ A", quantity=Decimal("2"), unit_price_net=Decimal("150.00"), vat_rate=Decimal("19.00")),
            ],
            seller_iban="DE89370400440532013000",
            seller_bic="COBADEFFXXX",
            buyer_reference=rt.compute_leitweg_id("991", "12345"),
            payment_terms_text="Zahlbar innerhalb von 14 Tagen.",
        )
        out_path = os.path.join(tempfile.gettempdir(), "rt_selftest_demo.pdf")
        out_pdf = rt.generate_zugferd_pdf(inv, out_path, license_key="")
        inspected = rt.inspect_einvoice(out_path)
        assert inspected.get("invoice_number") == "RE-2027-SELFTEST", "inspect_einvoice failed"
        assert inspected.get("gross_total") == "357.00", f"unexpected gross_total: {inspected.get('gross_total')}"
        print("SELFTEST_PASS", out_pdf.get("mode"), inspected.get("invoice_number"), inspected.get("gross_total"))
        return

    port = args.port or pick_port(8765)
    url = f"http://{args.host}:{port}/"
    print("=" * 68)
    print("  RechnungTresor by Valer Labs (100% Lokal & Offline - Kein Abo)")
    print(f"  Lokale Werkbank aktiv unter: {url}")
    print("  Schliessen Sie dieses Fenster, um das Programm zu beenden.")
    print("  Website: https://rechnung-valerlabs.vercel.app/")
    print("  Support: work@valerlabs.com")
    print("=" * 68, flush=True)

    if not args.no_browser:
        def _open():
            time.sleep(1.2)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    rt.run_local_web_ui(host=args.host, port=port)


if __name__ == "__main__":
    main()
