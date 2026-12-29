# ZUGFeRD 2.3 (PDF/A-3b) und XRechnung 3.0.2 lokal mit Mustang-CLI 2.27.0 fehlerfrei validieren

Stand: 29.12.2026

Ab dem 1. Januar 2027 endet die erste Übergangsfrist des Wachstumschancengesetzes: Unternehmen mit mehr als 800.000 EUR Vorjahresumsatz müssen im inländischen B2B-Geschäft strukturierte E-Rechnungen nach EN 16931 ausstellen (ab 1. Januar 2028 alle übrigen Betriebe). In der Praxis scheitern selbst viele etablierte Export-Skripte nicht an den Rechnungsbeträgen, sondern an strengen PDF/A-3b- und KoSIT-Schematron-Regeln.

Dieser technische Leitfaden dokumentiert die häufigsten Validierungsfehler in `Mustang-CLI 2.27.0` (dem Referenz-Validator auf Basis von veraPDF und KoSIT) und zeigt, wie sie vollständig offline ohne Cloud-Upload gelöst werden.

## 1. Lokale Prüfkette einrichten (Java 21 + Mustang-CLI 2.27.0)

`Mustang-CLI` kombiniert zwei Prüfkerne in einem Aufruf:

1. PDF/A-3-Konformität inkl. XMP-Erweiterungsschema (`pdfaExtension:schemas`) und Dateianhangs-Relation (`/AFRelationship /Alternative` bzw. `/Data`).
2. XML-Struktur- und Geschäftsregeln gegen EN 16931 CII sowie deutsche `BR-DE`-Erweiterungen (KoSIT XRechnung 3.0.2).

Kommando für eine hybride ZUGFeRD-2.3-PDF:

```bash
java -jar Mustang-CLI-2.27.0.jar --action validate --source invoice_zugferd_23.pdf
```

Kommando für eine reine XRechnung-3.0-XML:

```bash
java -jar Mustang-CLI-2.27.0.jar --action validate --source invoice_xrechnung_30.xml
```

Ein normkonformes Dokument endet mit Exit-Code `0` und `<summary status="valid"/>` ohne `<error>`-Knoten.

## 2. Typischer PDF/A-3b-Stolperstein: `/CIDToGIDMap` bei TrueType-Schriften

Viele leichtgewichtige PDF-Generatoren (etwa ReportLab oder ältere HTML-zu-PDF-Konverter) schreiben eingebettete TrueType-Fonts als `Type0` / `CIDFontType2` ohne expliziten `/CIDToGIDMap /Identity`-Eintrag oder mit fehlerhafter ToUnicode-Zuordnung. `veraPDF` (in Mustang-CLI eingebettet) meldet dann:

- ISO 19005-3 Regel `6.2.11.3.2-1`: Fehlende oder inkonsistente `CIDToGIDMap`-Angabe bei CIDFontType2.
- ISO 19005-3 Regel `6.2.11.4.1-1`: Abweichende Glyphenbreiten zwischen PDF-Wörterbuch und eingebettetem Font-Programm.

Lösungsweg in Python-Pipelines:

1. Keine Standard-14-Schriften (Helvetica/Times unembedded) verwenden, sondern eine lizenzfreie TrueType-Schrift vollständig einbetten (z. B. DejaVu Sans oder Liberation Sans).
2. Beim Zusammenbau des PDF/A-3b-Containers mit `pikepdf` sicherstellen, dass:
   - ein gültiger sRGB-`OutputIntent` (`/S /GTS_PDFA1`) eingebettet ist,
   - die Datei `factur-x.xml` als Embedded File mit `/Subtype /text#2Fxml`, `/AFRelationship /Alternative` und passender `Params/ModDate` eingetragen wird,
   - das XMP-Metadatenpaket das offizielle Factur-X/ZUGFeRD-Extension-Schema (`urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#`) mit exakter `DocumentFileName`-Angabe (`factur-x.xml`) und `ConformanceLevel` (`EN 16931`) deklariert,
   - jeder `CIDFontType2`-Eintrag im Objektbaum über ein gültiges `/CIDToGIDMap` verfügt.

## 3. Pflichtfelder für KoSIT XRechnung 3.0.2 (`BR-DE`)

Wer neben ZUGFeRD 2.3 auch reine XRechnung 3.0.2 erzeugt, stößt häufig auf `BR-DE`-Abweisungen, obwohl das Dokument nach EU-Basisprofil EN 16931 gültig wäre. Die vier häufigsten Ursachen:

1. **Guideline-URN (`BT-24`)**: Für XRechnung 3.0 muss exakt
   `urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0`
   gesetzt sein (für ZUGFeRD 2.3 EN 16931 stattdessen `urn:cen.eu:en16931:2017`).
2. **Leitweg-ID / Käuferreferenz (`BT-10`)**: `BR-DE-15` verlangt zwingend einen nicht-leeren `<ram:BuyerReference>`-Wert. Bei B2G-Auftraggebern ist dies die offizielle Leitweg-ID (z. B. `04011000-1234512345-06`), im B2B-Umfeld eine vereinbarte Kostenstelle oder Referenznummer.
3. **Verkäufer-Kontakt (`BR-DE-2`, `BR-DE-5`, `BR-DE-6`, `BR-DE-7`)**: XRechnung verlangt eine konkrete Ansprechperson (`SellerTradeParty/DefinedTradeContact`) inklusive Telefonnummer und E-Mail-Adresse — reine Firmenadressen reichen nicht aus.
4. **Zahlungsart (`BR-DE-1` / `BT-81`)**: Bei SEPA-Überweisung Code `58` inkl. gültiger IBAN in `PayeePartyCreditorFinancialAccount/IBANID`, plus eindeutigem Zahlungsziel oder Fälligkeitsdatum (`DueDateDateTime`).

## 4. Rundungs- und Summenprüfung (`BR-CO-10` bis `BR-CO-16`)

Vermeiden Sie IEEE-754-Gleitkommazahlen (`float`) in der gesamten Berechnungslogik. Alle Positionsbeträge, Rabatte, Steuerbasen und MwSt.-Summen sollten ausschließlich mit `decimal.Decimal` und `ROUND_HALF_UP` auf zwei Nachkommastellen gerechnet werden:

```python
from decimal import Decimal, ROUND_HALF_UP

def eur(value: str | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
```

Prüfen Sie vor dem XML-Export deterministisch:
- `TaxBasisTotalAmount == sum(LineTotalAmount) - AllowanceTotal + ChargeTotal`
- `TaxTotalAmount == sum(ApplicableTradeTax.CalculatedAmount)`
- `GrandTotalAmount == TaxBasisTotalAmount + TaxTotalAmount`

## 5. Offline-Referenzimplementierung

Eine schlanke, quelloffen prüfbare Desktop-Implementierung dieser Prüfkette (Windows 64-Bit portable `.exe` ohne Python-Installation sowie macOS/Linux-Skriptpaket, geprüft mit `Mustang-CLI 2.27.0` bei `0` Fehlern) steht unter https://github.com/valerlabs/rechnungtresor zur Verfügung.
