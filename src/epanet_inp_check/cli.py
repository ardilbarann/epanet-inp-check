"""Command-line interface (``inpcheck``) for ``epanet-inp-check``."""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence

from epanet_inp_check._version import __version__
from epanet_inp_check.checker import CheckReport, check_file
from epanet_inp_check.diff import diff_files
from epanet_inp_check.formatters import format_diff, format_report
from epanet_inp_check.inp.encoding import UndecodableInputError

_SUBCOMMANDS = frozenset({"check", "diff"})
_TOP_LEVEL_FLAGS = frozenset({"-h", "--help", "-V", "--version"})


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inpcheck",
        description=(
            "Static linter, EPANET 2.2/2.3 compatibility checker, and semantic diff tool "
            "for EPANET .inp files."
        ),
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check one or more EPANET .inp files")
    p_check.add_argument("files", nargs="+", help="Path(s) to EPANET .inp file(s)")
    p_check.add_argument("--lang", choices=("en", "tr"), default="en", help="Output language")
    p_check.add_argument(
        "--target", choices=("2.2", "2.3"), default="2.2", help="Target EPANET version"
    )
    p_check.add_argument(
        "--format",
        dest="fmt",
        choices=("text", "json", "sarif", "markdown"),
        default="text",
        help="Output format",
    )
    p_check.add_argument(
        "--fail-on",
        choices=("error", "warning", "info"),
        default="error",
        help="Minimum finding severity that triggers exit code 1",
    )
    p_check.add_argument(
        "--encoding",
        default=None,
        help="Explicit input encoding (utf-8, utf-8-sig, cp1254, iso-8859-9)",
    )

    p_diff = sub.add_parser("diff", help="Compute a semantic diff between two .inp files")
    p_diff.add_argument("old_file", help="Path to the baseline .inp file")
    p_diff.add_argument("new_file", help="Path to the updated .inp file")
    p_diff.add_argument("--lang", choices=("en", "tr"), default="en", help="Output language")
    p_diff.add_argument(
        "--target", choices=("2.2", "2.3"), default="2.2", help="Target EPANET version"
    )
    p_diff.add_argument(
        "--format",
        dest="fmt",
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format",
    )
    p_diff.add_argument(
        "--float-tol",
        type=float,
        default=1e-9,
        help="Absolute tolerance for floating-point comparisons (default: 1e-9)",
    )
    p_diff.add_argument(
        "--ignore-zero-demands",
        action="store_true",
        help="Treat absent and zero base demands as equivalent",
    )
    p_diff.add_argument(
        "--encoding",
        default=None,
        help="Explicit input encoding for both files",
    )
    p_diff.add_argument(
        "--exit-code",
        action="store_true",
        help="Return exit code 1 when semantic differences are found",
    )
    return parser


def _normalize_argv(argv: Sequence[str]) -> list[str]:
    args = list(argv)
    if args and args[0] not in _SUBCOMMANDS and args[0] not in _TOP_LEVEL_FLAGS:
        return ["check", *args]
    return args


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning exit code 0 (clean), 1 (findings), or 2 (error)."""
    parser = _build_parser()
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    try:
        ns = parser.parse_args(_normalize_argv(raw_argv))
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2

    if ns.command == "check":
        reports: list[CheckReport] = []
        for file_arg in ns.files:
            try:
                reports.append(
                    check_file(
                        file_arg,
                        target=ns.target,
                        declared_encoding=ns.encoding,
                    )
                )
            except (OSError, UndecodableInputError) as exc:
                print(f"inpcheck: error reading '{file_arg}': {exc}", file=sys.stderr)
                return 2

        payload: CheckReport | list[CheckReport] = (
            reports[0] if len(reports) == 1 and ns.fmt == "json" else reports
        )
        print(format_report(payload, fmt=ns.fmt, lang=ns.lang, tool_version=__version__))
        return 1 if any(r.has_failures(ns.fail_on) for r in reports) else 0

    if not math.isfinite(ns.float_tol) or ns.float_tol < 0:
        print(
            f"inpcheck: --float-tol must be a finite non-negative number (got {ns.float_tol!r})",
            file=sys.stderr,
        )
        return 2

    try:
        result = diff_files(
            ns.old_file,
            ns.new_file,
            float_tol=ns.float_tol,
            ignore_zero_demands=ns.ignore_zero_demands,
            declared_encoding=ns.encoding,
            target=ns.target,
        )
    except (OSError, UndecodableInputError, ValueError) as exc:
        print(f"inpcheck: error reading diff inputs: {exc}", file=sys.stderr)
        return 2

    print(format_diff(result, fmt=ns.fmt, lang=ns.lang))
    if ns.exit_code and not result.is_equivalent:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
