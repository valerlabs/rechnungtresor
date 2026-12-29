# RechnungTresor by Valer Labs

100% local, offline desktop workbench for Germany's 2027 mandatory B2B e-invoicing law (`Wachstumschancengesetz` / EN 16931):

- **ZUGFeRD 2.3 (EN 16931 / PDF/A-3b)** hybrid invoice generation
- **XRechnung 3.0.2 (KoSIT Schematron BR-DE)** pure XML generation
- **100% Free Unlimited Offline Viewer & Inspector** for incoming ZUGFeRD / Factur-X PDF and CII / UBL XML invoices
- **Official Mustang-CLI 2.27.0 Verified**: `ZUGFeRD_DEMO`, `ZUGFeRD_PRO`, and `XRechnung_3.0` all verified `valid=True, rc=0, errors=0`
- **Zero Cloud Uploads, Zero Subscriptions (`Kein Abo`)**

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python rechnungtresor_core.py ui --host 127.0.0.1 --port 8765
```

Or download the ready-to-run release bundle (`rechnungtresor-demo-v1.0.zip`) from Releases and double-click `start_mac.command` (macOS) or `start_windows.bat` (Windows 10/11).

## Licensing Model

- **Free Viewer & Demo (`0 EUR`)**: Unlimited local reading & inspection of incoming e-invoices; local test generation with visible `MUSTER / DEMO` watermark.
- **Pro Single License (`49 EUR` one-time, no subscription)**: Unlocks watermark-free ZUGFeRD 2.3 & XRechnung 3.0 output offline in 1 second via signed license key.

Official Website: https://rechnung-valerlabs.vercel.app/
Support & Licensing: work@valerlabs.com
