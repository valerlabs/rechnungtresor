# RechnungTresor by Valer Labs

Lokale Offline-Desktop-Software (Windows 10/11 & macOS) für die deutsche B2B-E-Rechnungspflicht (`Wachstumschancengesetz` / EN 16931):

- **ZUGFeRD 2.3 (EN 16931 / PDF/A-3b)**: Hybride E-Rechnungen lokal erzeugen, inkl. eingebetteter `factur-x.xml` und vollständiger Schriftart-Einbettung (`/CIDToGIDMap`).
- **XRechnung 3.0.2 (KoSIT Schematron BR-DE)**: Reine strukturierte XML-Rechnungen mit `BT-10` Leitweg-ID, SEPA-IBAN (`TypeCode 58`) und Umsatzsteuerkategorien (`S`, `AE`, `E`).
- **Dauerhaft kostenloser E-Rechnungs-Reader (`0 EUR`)**: Eingehende ZUGFeRD / Factur-X PDFs und CII / UBL XML-Dateien unbegrenzt lokal öffnen und prüfen — **0 KB Cloud-Upload**.
- **Offiziell geprüft mit Mustang-CLI 2.27.0**: Alle drei Referenzprofile (`ZUGFeRD_DEMO`, `ZUGFeRD_PRO`, `XRechnung_3.0`) erreichen `valid=true, rc=0, errors=0`.
- **Kein Abo (`49 EUR` einmalig für Pro)**: Ed25519-signierter Offline-Lizenzschlüssel schaltet die wasserzeichenfreie Ausgabe in 1 Sekunde frei (lokaler Server ausschließlich an `127.0.0.1` mit Session-CSRF, XXE- und Concurrency-Schutz).

## Direkt-Download (v1.0.4 — Windows 64-Bit ohne Python)

- **Windows 10/11 Portable `.exe` (kein Python erforderlich)**:
  https://rechnung.valerlabs.com/go/win/web_other
  - SHA-256: `39a7fa17f7881fa8c9e04630d71394a7449cc5e2a5efdc8b442050bd68876357`
  - Die EXE ist nicht signiert. Prüfen Sie vor dem Start die SHA-256-Prüfsumme. Alternativ können Sie den Quellcode verwenden.
- **macOS 13+ / Linux / Prüfbare Quell-ZIP (`35 KB`)**:
  https://rechnung.valerlabs.com/go/zip/web_other
- **Verifizierte Referenzdateien (Mustang-CLI 2.27.0, 0 Fehler)**:
  - `demo_zugferd_23.pdf`
  - `pro_xrechnung_30.xml`

## Pro kaufen und aktivieren

Wählen Sie in der App „Pro kaufen“ in der Lizenzleiste, beim XML-Export oder nach dem PDF-Export mit Wasserzeichen. Stripe öffnet sich in einem neuen Tab. Dort wird „FactGuard (Valer Labs)“ als Zahlungsempfänger für RechnungTresor Pro angezeigt. Kosten: einmalig 49 €, kein Abo.

Lassen Sie Ihren Entwurf geöffnet. Nach der Zahlungsprüfung erhalten Sie den Lizenzschlüssel per E-Mail. Fügen Sie ihn in der App ein, wählen Sie „Prüfen“ und exportieren Sie die Rechnung erneut. Rechnungsinhalte werden nicht an Stripe gesendet. [Datenschutz](https://rechnung.valerlabs.com/datenschutz.html)

## Schnellstart aus dem Quellcode (macOS / Linux / Windows)

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python launch_rechnungtresor.py
```

Selftest ohne Browser-Fenster (CI / Prüfscript):

```bash
python launch_rechnungtresor.py --self-test
```

## Technische Dokumentation & Leitfäden

- Online-Installations- und Nutzungsanleitung (DE/EN): https://rechnung.valerlabs.com/guide.html
- Technik-Praxisleitfaden (DE): [ZUGFeRD 2.3 PDF/A-3b & Mustang-CLI 2.27.0 Fehlerquellen in der Praxis](docs/zugferd-23-pdfa3b-mustang-cli-praxis.de.md)

## Lizenzmodell

- **Free Viewer & Demo (`0 EUR`)**: Dauerhaft kostenloses Einlesen & Prüfen eingehender E-Rechnungen; Test-Ausstellung eigener E-Rechnungen mit sichtbarem `MUSTER / DEMO`-Wasserzeichen.
- **Pro Einzellizenz (`49 EUR` einmalig, kein Abo)**: Schaltet die wasserzeichenfreie produktive ZUGFeRD-2.3- und XRechnung-3.0-Ausgabe dauerhaft lokal frei.

Website: https://rechnung.valerlabs.com/
Kontakt & Firmenrechnungen: work@valerlabs.com
