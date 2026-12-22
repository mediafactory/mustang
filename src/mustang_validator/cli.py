"""Command line interface, modelled on ``--action validate`` and
``--action validateExpectValid|validateExpectInvalid`` of the Mustang CLI."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import List, Optional

from lxml import etree

from . import UPSTREAM_COMMIT, __version__
from .zugferd_validator import ZUGFeRDValidator


def _make_validator(args) -> ZUGFeRDValidator:
    verapdf = None if args.no_pdfa else (args.verapdf or "auto")
    zfv = ZUGFeRDValidator(verapdf=verapdf)
    if args.log_append:
        zfv.set_log_append(args.log_append)
    if args.no_notices:
        zfv.disable_notices()
    if args.no_arithmetic_check:
        zfv.disable_arithmetic_check()
    if args.fail_on_warnings:
        zfv.enable_fail_on_warnings()
    if args.use_pdf_validity:
        zfv.enable_use_of_pdf_validity_for_complete_validity()
    return zfv


def _write_utf8(text: str) -> None:
    """Write the report as UTF-8, as its XML declaration says, whatever the locale
    encoding of stdout is (e.g. cp1252 when redirected to a file on Windows)."""
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:  # e.g. replaced by a StringIO
        sys.stdout.write(text)
        return
    sys.stdout.flush()
    buffer.write(text.encode("utf-8"))
    buffer.flush()


def _status(report: str) -> str:
    try:
        root = etree.fromstring(report.encode("utf-8"))
        summary = root.find("summary")
        return summary.get("status") if summary is not None else "invalid"
    except etree.XMLSyntaxError:
        return "invalid"


def _expect(args, directory: str) -> int:
    expected = args.expect
    excluded = set(args.exclude or [])
    all_as_expected = True
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames.sort()
        for name in sorted(filenames):
            if name in excluded or not name.lower().endswith((".pdf", ".xml")):
                continue
            path = os.path.join(dirpath, name)
            status = _status(_make_validator(args).validate(path))
            ok = status == expected
            all_as_expected &= ok
            print("%-7s %s%s" % (status, path, "" if ok else "  (expected %s)" % expected))
    total = "valid" if all_as_expected else "invalid"
    print("Overall test result: " + total)
    return 0 if all_as_expected else 255


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mustang-validate",
        description="Validate ZUGFeRD/Factur-X/XRechnung/Order-X invoices (PDF or XML). "
        "Prints the XML validation report; the exit code is 255 if the file is invalid. "
        "By default the overall result (last <summary> of the report and exit code) is the result of the "
        "XML part only: a PDF with a valid XML is valid even if its PDF part is invalid, e.g. because of "
        "\"Not a PDF/A-3\". Use --use-pdf-validity to let the PDF part count as well.",
    )
    parser.add_argument("source", nargs="+", help="PDF or XML file(s); a directory together with --expect")
    parser.add_argument("--no-notices", action="store_true", help="refrain from reporting notices")
    parser.add_argument("--no-arithmetic-check", action="store_true", help="skip the arithmetic recalculation check")
    parser.add_argument("--fail-on-warnings", action="store_true", help="treat warnings as errors")
    parser.add_argument("--log-append", "--logAppend", metavar="TEXT", help="text to be added to the log line")
    parser.add_argument("--verapdf", metavar="PATH", help="veraPDF executable for the PDF/A validation "
                        "(default: $MUSTANG_VERAPDF or verapdf on the PATH)")
    parser.add_argument("--no-pdfa", action="store_true",
                        help="do not run veraPDF; the PDF/A identification in the XMP metadata is still checked")
    parser.add_argument("--use-pdf-validity", action="store_true",
                        help="let errors in the PDF part (e.g. \"Not a PDF/A-3\") make the overall result "
                        "invalid as well, both the last <summary> of the report and the exit code")
    parser.add_argument("--expect", choices=("valid", "invalid"),
                        help="validate the given directories recursively and check that every file has this result")
    parser.add_argument("--exclude", action="append", metavar="FILENAME", help="file name to skip with --expect")
    parser.add_argument("-v", "--verbose", action="store_true", help="log to stderr")
    parser.add_argument("--version", action="version",
                        version="%%(prog)s %s (mustangproject %s)" % (__version__, UPSTREAM_COMMIT[:7]))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.CRITICAL, stream=sys.stderr,
                        format="%(levelname)s %(name)s: %(message)s")

    if args.expect:
        result = 0
        for directory in args.source:
            result = max(result, _expect(args, directory))
        return result

    exit_code = 0
    for source in args.source:
        zfv = _make_validator(args)
        report = zfv.validate(source)
        _write_utf8(report if report.endswith("\n") else report + "\n")
        if zfv.has_options_error() and not os.path.isfile(source):
            print("File not found: %s" % source, file=sys.stderr)
        if not zfv.was_completely_valid():
            exit_code = 255
    return exit_code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
