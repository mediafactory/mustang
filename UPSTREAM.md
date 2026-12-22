# Upstream-Abgleich mit dem Mustang-Projekt

Dieses Paket ist eine Portierung des Moduls `validator` aus
[ZUGFeRD/mustangproject](https://github.com/ZUGFeRD/mustangproject) nach Python.
Änderungen im Upstream sollen fortlaufend übernommen werden. Dafür gilt:

- **Basis:** Der Upstream-Commit, auf dem Code und Artefakte beruhen, steht in
  `upstream/upstream.json` (`commit`) und im Paket als `mustang_validator.UPSTREAM_COMMIT`.
  Erstportierung: `125f8b7f10d000bef845363378cbaa79d3df15b2` (master vom 18.12.2026,
  Mustang 2.27.1-SNAPSHOT).
- **Artefakte unverändert übernehmen:** XML-Schemas und Schematron-XSLTs
  (`validator/src/main/resources/schema` und `/xslt`) sowie die Testdateien
  (`validator/src/test/resources`) werden 1:1 kopiert, nie von Hand geändert. Einzige
  Ausnahme sind vorgezogene offizielle Korrekturen, siehe unten.
- **Referenzkopien des Java-Codes:** `upstream/java/` enthält die Java-Dateien, auf denen
  die Portierung beruht, im Stand des Basis-Commits. Daraus entsteht beim Abgleich der
  Diff, der portiert werden muss.
- **Gleiche Struktur:** Jede Java-Klasse hat eine feste Entsprechung (Tabelle unten),
  Methoden heißen gleich (in snake_case), Abläufe und Meldungstexte sind identisch.
  So lassen sich Java-Diffs Zeile für Zeile nachziehen.

## Ablauf eines Abgleichs

```bash
python scripts/sync_upstream.py --check     # zeigt nur, was sich geändert hat (Exit-Code 10 = Änderungen)
python scripts/sync_upstream.py             # übernimmt Artefakte + Testdateien, erzeugt Bericht und Diff
```

Danach:

1. `upstream/SYNC_REPORT.md` lesen: geänderte Artefakte, geänderte Java-Dateien und die
   betroffenen Python-Module.
2. Ist der Status `port-pending`, den Diff in `upstream/pending.diff` in die genannten
   Python-Module übertragen. Neue Java-Dateien im Validator-Paket in
   `java_to_python` (upstream.json) eintragen.
3. Neue oder geänderte Java-Tests in `tests/` nachziehen und `pytest` laufen lassen.
4. `python scripts/sync_upstream.py --mark-ported` setzt den Status auf `ported` und
   `UPSTREAM_COMMIT` im Paket.
5. Alles zusammen committen, z. B. „Sync mit mustangproject 1a2b3c4“.

Der GitHub-Workflow `.github/workflows/upstream-sync.yml` macht Schritt 0 wöchentlich
automatisch und öffnet einen Pull Request mit Artefakten, Bericht und Diff.

## Offizielle Regeln beobachten

Mustang übernimmt die EN16931-Regeln mit Verzögerung aus
[ConnectingEurope/eInvoicing-EN16931](https://github.com/ConnectingEurope/eInvoicing-EN16931).
Der Abgleich schaut deshalb auch dort nach neuen Commits. Welche Dateien er beobachtet und
welcher Commit zuletzt gesehen wurde, steht in `upstream/upstream.json` unter `rule_sources`.

Gibt es dort etwas Neues, nennt der Bericht unter „Official rules“ die Versionen, die Commits
und einen Link zu den Änderungen. Kopiert wird nichts, auch wenn sich nur die offiziellen
Regeln geändert haben. Der Pull Request ist dann reine Information: Mergen heißt „gesehen“.
Eine wichtige Korrektur lässt sich wie im nächsten Abschnitt beschrieben vorziehen.

## Vorgezogene Korrekturen an Artefakten

Ist ein Fehler in einer Regeldatei bei deren Herausgeber schon behoben, in Mustang aber noch
nicht, kann die korrigierte Originaldatei vorab übernommen werden. Sie wird in
`upstream/upstream.json` unter `artifact_patches` eingetragen: Pfad im Upstream, SHA-256 der
fehlerhaften Upstream-Fassung (`replaces_sha256`), Quelle und Grund.

Der Abgleich lässt die Datei stehen, solange Mustang noch genau diese fehlerhafte Fassung
ausliefert. Sobald Mustang die Datei ändert, wird wieder deren Fassung übernommen, der Eintrag
entfällt und der Bericht weist mit „DROPPED“ darauf hin. Zu jeder Korrektur gehört ein Test,
der anschlägt, falls der Fehler dabei zurückkommt.

| Datei | Korrektur | Test |
|---|---|---|
| `EN16931-CII-validation.xslt`, `EN16931-UBL-validation.xslt` | EN16931 1.3.17.1 statt 1.3.17: BR-CO-09 lehnte griechische USt-IdNrn. mit `EL` ab ([Issue 532](https://github.com/ConnectingEurope/eInvoicing-EN16931/issues/532)) | `test_vat_identifier_prefix` |

## Zuordnung Java → Python

| Java (Upstream) | Python |
|---|---|
| `validator/.../ZUGFeRDValidator.java` | `zugferd_validator.py` |
| `validator/.../XMLValidator.java` | `xml_validator.py`, Schematron-Ausführung in `schematron.py` |
| `validator/.../PDFValidator.java` | `pdf_validator.py` |
| `validator/.../Validator.java` | `validator.py` |
| `validator/.../ValidationContext.java` | `context.py` |
| `validator/.../ValidationResultItem.java`, `ESeverity`, `EPart`, `IrrecoverableValidationError` | `model.py` |
| `library/.../ZUGFeRD/LineCalculator.java`, `TransactionCalculator.java`, `VATAmount.java` | `arithmetic.py` |
| `library/.../ZUGFeRD/ZUGFeRDInvoiceImporter.java` (Rechenteil von `extractInto`) | `arithmetic.py` (`parse_invoice`, `check_payable_total`) |
| `library/.../ZUGFeRD/ZUGFeRDImporter.java` / `ZUGFeRDInvoiceImporter.java` (PDF-Anhänge, XMP) | `pdf_validator.py` (`extract_pdf_content`) |
| `library/.../Item.java`, `Charge.java`, `Allowance.java`, `Product.java`, `util/NodeMap.java` | `arithmetic.py` |
| `library/.../XMLTools.java` | `xmltools.py`, `validator.py` (`get_schema`) |
| `Mustang-CLI/.../Main.java` (`--action validate`, `validateExpect*`) | `cli.py` |

Die vollständige, maschinenlesbare Liste steht in `upstream/upstream.json` (`java_to_python`).

## Bewusste Abweichungen vom Java-Original

| Thema | Java | Python | Grund |
|---|---|---|---|
| PDF/A-Prüfung | veraPDF als Bibliothek | veraPDF-CLI, wenn vorhanden (`MUSTANG_VERAPDF` oder `verapdf` im PATH); sonst Hinweis (notice, Abschnitt 7) und nur Prüfung der PDF/A-Kennung aus den XMP-Daten | veraPDF gibt es nur für Java |
| XSLT-Prozessor | Saxon-HE über ph-schematron | SaxonC-HE (`saxonche`) | gleiche Engine-Familie, XSLT 2.0/3.0 nötig |
| XML-Schema | Xerces | libxml2 (lxml) | Meldungstexte der Schemafehler unterscheiden sich, gemeldet wird wie in Java nur der erste Fehler |
| PDF lesen | PDFBox | pikepdf (qpdf) | Namensbäume eingebetteter Dateien werden beliebig tief durchsucht (Java: eine Ebene) |
| Rechenprüfung | kompletter Import der Rechnung | nur die rechenrelevanten Felder | Fehler beim Einlesen anderer Felder (z. B. ungültige Datumsangaben), die in Java die Rechenprüfung still überspringen, wirken sich hier nicht aus |
| Fehlendes Profil | NullPointerException → exception (Abschnitt 22) | gleiche Meldungsart mit lesbarem Text | |
| Fehlender `unitCode` bei UBL-Mengen | NullPointerException | ignoriert | für die Rechnung irrelevant, Schematron meldet es ohnehin |
| `<validator version="…">` im Bericht | Mustang-Version | Version dieses Pakets | |
| Gesamtergebnis mit `enableUseOfPdfValidityForCompleteValidity` (`--use-pdf-validity`) | ändert nur `wasCompletelyValid()`, das letzte `<summary>` im Bericht bleibt beim Ergebnis des XML-Teils | ändert beides | wer den Bericht auswertet, sieht dasselbe Ergebnis wie beim Exit-Code; ohne die Option ist der Bericht wie in Java |
| Exit-Code der CLI | `System.exit(-1)` | 255 | identisch auf Unix |
