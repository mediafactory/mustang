# Sync with mustangproject f4732d2

- Upstream: https://github.com/ZUGFeRD/mustangproject/commit/f4732d202924158d6fbc2609c3becbb33132aa11
- Commit date: 2026-12-27T21:05:13Z
- Previous commit: 125f8b7f10d000bef845363378cbaa79d3df15b2
- Mode: synced
- Created: 2026-12-28T14:25:51Z

## Validation artefacts and test resources

### `validator/src/main/resources/schema` (0 changes)

### `validator/src/main/resources/xslt` (0 changes)

### `validator/src/test/resources` (0 changes)

### Patched artefacts

- kept, not fixed upstream yet: `validator/src/main/resources/xslt/en16931schematron/EN16931-CII-validation.xslt` (`EN16931 1.3.17.1 instead of 1.3.17: BR-CO-09 rejects Greek VAT identifiers (EL), https://github.com/ConnectingEurope/eInvoicing-EN16931/issues/532`)
- kept, not fixed upstream yet: `validator/src/main/resources/xslt/en16931schematron/EN16931-UBL-validation.xslt` (`EN16931 1.3.17.1 instead of 1.3.17: BR-CO-09 rejects Greek VAT identifiers (EL), https://github.com/ConnectingEurope/eInvoicing-EN16931/issues/532`)

## Java code to port

- `Mustang-CLI/src/main/java/org/mustangproject/commandline/Main.java` -> src/mustang_validator/cli.py (validate options)
- `library/src/main/java/org/mustangproject/Item.java` -> src/mustang_validator/arithmetic.py (parse_item)
- `library/src/main/java/org/mustangproject/ZUGFeRD/IZUGFeRDExportableItem.java` -> src/mustang_validator/arithmetic.py (Item.is_calculation_relevant)
- `library/src/main/java/org/mustangproject/ZUGFeRD/ZUGFeRDInvoiceImporter.java` -> src/mustang_validator/arithmetic.py (parse_invoice, check_payable_total), src/mustang_validator/pdf_validator.py (extract_pdf_content)
- `validator/src/main/java/org/mustangproject/validator/XMLValidator.java` -> src/mustang_validator/xml_validator.py, src/mustang_validator/schematron.py

The complete diff is in `upstream/pending.diff`.
