# RechnungTresor by Valer Labs

Lokale Offline-Desktop-Software (Windows 10/11 & macOS) für die deutsche B2B-E-Rechnungspflicht (`Wachstumschancengesetz` / EN 16931):

- **ZUGFeRD 2.3 (EN 16931 / PDF/A-3b)**: Hybride E-Rechnungen lokal erzeugen, inkl. eingebetteter `factur-x.xml` und vollständiger Schriftart-Einbettung (`/CIDToGIDMap`).
- **XRechnung 3.0.2 (KoSIT Schematron BR-DE)**: Reine strukturierte XML-Rechnungen mit `BT-10` Leitweg-ID, SEPA-IBAN (`TypeCode 58`) und Umsatzsteuerkategorien (`S`, `AE`, `E`).
- **Dauerhaft kostenloser E-Rechnungs-Reader (`0 EUR`)**: Eingehende ZUGFeRD / Factur-X PDFs und CII / UBL XML-Dateien unbegrenzt lokal öffnen und prüfen — **0 KB Cloud-Upload**.
- **Offiziell geprüft mit Mustang-CLI 2.27.0**: Alle drei Referenzprofile (`ZUGFeRD_DEMO`, `ZUGFeRD_PRO`, `XRechnung_3.0`) erreichen `valid=true, rc=0, errors=0`.
- **Kein Abo (`49 EUR` einmalig für Pro)**: Ed25519-signierter Offline-Lizenzschlüssel schaltet die wasserzeichenfreie Ausgabe in 1 Sekunde frei (lokaler Server ausschließlich an `127.0.0.1` mit Session-CSRF, XXE- und Concurrency-Schutz).

## Direkt-Download (v1.0.3 — Windows 64-Bit ohne Python)

- **Windows 10/11 Portable `.exe` (kein Python erforderlich)**:
  https://github.com/valerlabs/rechnungtresor/releases/download/v1.0.3/RechnungTresor_Win64_v1.0.3.exe
  - SHA-256: `d39f31970e266e275a1e3913d048cb4686bff4230fdadf7410a712b8af82457d`
  - Hinweis zu Windows SmartScreen (Erstveröffentlichung ohne kostenpflichtiges EV-Zertifikat): Klicken Sie im blauen Dialog auf **„Weitere Informationen“ -> „Trotzdem ausführen“**, oder prüfen Sie den offenen Quelltext in `rechnungtresor_core.py` bzw. starten Sie das portable ZIP-Paket direkt.
- **macOS 13+ / Linux / Prüfbare Quell-ZIP (`35 KB`)**:
  https://github.com/valerlabs/rechnungtresor/releases/download/v1.0.3/rechnungtresor-demo-v1.0.3.zip
- **Verifizierte Referenzdateien (Mustang-CLI 2.27.0, 0 Fehler)**:
  - `demo_zugferd_23.pdf`
  - `pro_xrechnung_30.xml`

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

- Online-Installations- und Nutzungsanleitung (DE/EN): https://rechnung-valerlabs.vercel.app/guide.html
- Technik-Praxisleitfaden (DE): [ZUGFeRD 2.3 PDF/A-3b & Mustang-CLI 2.27.0 Fehlerquellen in der Praxis](docs/zugferd-23-pdfa3b-mustang-cli-praxis.de.md)

## Lizenzmodell

- **Free Viewer & Demo (`0 EUR`)**: Dauerhaft kostenloses Einlesen & Prüfen eingehender E-Rechnungen; Test-Ausstellung eigener E-Rechnungen mit sichtbarem `MUSTER / DEMO`-Wasserzeichen.
- **Pro Einzellizenz (`49 EUR` einmalig, kein Abo)**: Schaltet die wasserzeichenfreie produktive ZUGFeRD-2.3- und XRechnung-3.0-Ausgabe dauerhaft lokal frei.

Website: https://rechnung-valerlabs.vercel.app/
Kontakt & Firmenrechnungen: work@valerlabs.com
