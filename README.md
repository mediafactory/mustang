# mustang-validator (Python)

Python-Portierung des E-Rechnungs-Validators aus dem
[Mustang-Projekt](https://github.com/ZUGFeRD/mustangproject).
Prüft ZUGFeRD 1/2, Factur-X, XRechnung (CII und UBL), EN 16931 UBL und Order-X,
als XML-Datei oder eingebettet in ein PDF/A-3, und erzeugt denselben XML-Prüfbericht
wie der Java-Validator.

Geprüft werden:

- XML-Schema (XSD) passend zu Format und Profil
- Schematron-Regeln (Factur-X/ZUGFeRD, EN 16931, XRechnung 1.2–3.0, Order-X, französische CTC-Regeln)
- Neuberechnung der Rechnung (Zahlbetrag, Unterpositionen GROUP/DETAIL), Abweichungen als Warnung
- bei PDFs: XMP-Metadaten, eingebettete XML, Zusatzdaten (`additional_data*`),
  PDF/A-3-Konformität über veraPDF (optional, siehe unten)

## Installation

Voraussetzung: Python 3.9 oder neuer, als 64-Bit-Version (Linux, macOS oder Windows). 32-Bit-Python
wird nicht unterstützt, weil es `saxonche` dafür nicht gibt.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
```

Unter Windows (PowerShell oder Eingabeaufforderung):

```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[test]"
.venv\Scripts\mustang-validate rechnung.pdf > bericht.xml
```

Ob die installierte Python-Version 64 Bit hat, zeigt
`python -c "import platform; print(platform.architecture()[0])"` (Ausgabe `64bit`). Die Angabe „win32“
beim Start von Python steht auch bei 64-Bit-Versionen und sagt darüber nichts.

Abhängigkeiten: `lxml` (XML-Schema), `saxonche` (Schematron, XSLT 2.0/3.0), `pikepdf` (PDF).

### PDF/A-Prüfung mit veraPDF (optional)

Die PDF/A-Konformität prüft – wie im Java-Original – veraPDF. Ist das veraPDF-Kommandozeilenprogramm
installiert (`verapdf` im PATH oder Pfad in `MUSTANG_VERAPDF`), wird es automatisch genutzt und sein
Bericht in den Prüfbericht übernommen. Ohne veraPDF enthält der Bericht einen Hinweis (notice), und es
wird nur die PDF/A-Kennung aus den XMP-Metadaten geprüft.

## Benutzung

Kommandozeile:

```bash
mustang-validate rechnung.pdf
mustang-validate --no-notices --fail-on-warnings rechnung.xml
mustang-validate --expect valid testdaten/        # wie validateExpectValid der Mustang-CLI
```

Der Bericht wird auf stdout ausgegeben; der Exit-Code ist 0 bei gültiger und 255 bei ungültiger Datei.

### Gesamtergebnis bei PDF-Dateien

Der Bericht zu einem PDF enthält drei Ergebnisse: `<summary>` in `<pdf>`, in `<xml>` und am Ende das
Gesamtergebnis. **Ohne weitere Option gilt das Gesamtergebnis – wie im Java-Original – nur für den
XML-Teil.** Eine PDF-Rechnung mit gültiger XML ist damit insgesamt `valid` (Exit-Code 0), auch wenn der
PDF-Teil `invalid` ist, zum Beispiel wegen „Not a PDF/A-3“.

Mit `--use-pdf-validity` zählt der PDF-Teil mit. Ist er ungültig, sind das letzte `<summary>` im Bericht
`invalid` und der Exit-Code 255:

| PDF-Teil | XML-Teil | Gesamt | Gesamt mit `--use-pdf-validity` |
|---|---|---|---|
| valid | valid | valid (0) | valid (0) |
| invalid | valid | valid (0) | **invalid (255)** |
| valid | invalid | invalid (255) | invalid (255) |
| invalid | invalid | invalid (255) | invalid (255) |

`--no-pdfa` schaltet nur veraPDF ab. Die PDF/A-Kennung in den XMP-Metadaten wird weiterhin geprüft,
„Not a PDF/A-3“ kann also auch damit gemeldet werden.

Python:

```python
from mustang_validator import ZUGFeRDValidator

validator = ZUGFeRDValidator()
report = validator.validate("rechnung.pdf")     # auch: validator.validate(bytes, "name.pdf")
print(report)
print(validator.was_completely_valid())         # entspricht dem letzten <summary> im Bericht

# PDF-Teil beim Gesamtergebnis berücksichtigen (wie --use-pdf-validity), vor validate() aufrufen:
validator.enable_use_of_pdf_validity_for_complete_validity()
```

## Tests

```bash
.venv/bin/pytest
```

Die Tests sind aus den JUnit-Tests des Mustang-Validators portiert und nutzen dieselben Testdateien.

## Upstream-Abgleich

Wie Änderungen aus dem Mustang-Projekt übernommen werden und welche Java-Klasse welchem
Python-Modul entspricht, steht in [UPSTREAM.md](UPSTREAM.md).

## Lizenz

Apache License 2.0 wie das Mustang-Projekt (siehe `LICENSE` und `NOTICE`). Die Validierungsartefakte
unter `src/mustang_validator/resources` stammen aus dem Mustang-Projekt und unterliegen den Lizenzen
ihrer jeweiligen Herausgeber (u. a. FNFE-MPE/FeRD für Factur-X/ZUGFeRD, CEN/ConnectingEurope für
EN 16931, KoSIT für XRechnung, OASIS für UBL).
