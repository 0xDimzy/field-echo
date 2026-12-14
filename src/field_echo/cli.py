"""Command-line interface for field-echo.

Exit codes are the contract CI depends on:

* ``0`` -- no finding reached the ``--fail-on`` threshold;
* ``1`` -- at least one finding did;
* ``2`` -- the run itself was wrong: unreadable or invalid input, bad
  rules, a malformed manifest, an unwritable output file.  A broken
  input is never reported as a passing check, and in a batch one broken
  case fails the whole run by name instead of being skipped quietly.

Errors go to stderr as one ``field-echo: ...`` line, without a traceback
and without echoing document content.  Local files only; no network
requests are made.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Sequence

from .core import check_contract, make_rules, validate_rules
from .jsonio import DEFAULT_MAX_BYTES, dumps_json, read_json
from .reports import FAIL_ON_CHOICES, RENDERERS, CaseResult, failed, render_report

_MANIFEST_KEYS = {"cases"}
_CASE_KEYS = {"name", "request", "response", "rules"}


class _CliError(ValueError):
    """A usage or manifest problem, reported like any other input error."""


def _version() -> str:
    # Lazy for the same reason as in reports: __init__ defines __version__,
    # so a module-level import here could turn circular.
    from field_echo import __version__

    return __version__


def _positive_int(text: str) -> int:
    try:
        value = int(text, 10)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def _report_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=RENDERERS, default="text")
    parser.add_argument(
        "--fail-on", choices=FAIL_ON_CHOICES, default="error",
        help="lowest severity that makes the exit code 1 "
        "(never: report without failing)",
    )
    parser.add_argument(
        "--redact-all", action="store_true",
        help="redact every expected/actual value (sensitive names are always redacted)",
    )
    _max_bytes(parser)
    parser.add_argument("--output", metavar="FILE", help="write the report here")


def _max_bytes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-bytes", type=_positive_int, default=DEFAULT_MAX_BYTES, metavar="N",
        help=f"reject any input file over N bytes (default {DEFAULT_MAX_BYTES})",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="field-echo",
        description="Detect ruled JSON fields that a response dropped or changed. "
        "Local files only; no network requests are made.",
    )
    parser.add_argument(
        "--version", action="version", version=f"field-echo {_version()}"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="check a response against a request")
    check.add_argument("request", help="request JSON file, or - for stdin")
    check.add_argument("response", help="response JSON file, or - for stdin")
    check.add_argument("--rules", help="rules JSON; omitted means same-path leaves")
    _report_options(check)

    batch = commands.add_parser(
        "batch", help="check every case in a manifest JSON file"
    )
    batch.add_argument(
        "manifest",
        help='manifest JSON ({"cases": [{"request": ..., "response": ...}]}), '
        "or - for stdin; case paths are relative to the manifest",
    )
    _report_options(batch)

    init = commands.add_parser("init", help="print starter rules from a request")
    init.add_argument("request", help="request JSON file, or - for stdin")
    init.add_argument("--ignore", action="append", default=[], metavar="PATH")
    init.add_argument("--output", help="write rules here instead of stdout")
    _max_bytes(init)

    validate = commands.add_parser("validate", help="check a rules file and stop")
    validate.add_argument("rules", help="rules JSON file, or - for stdin")
    _max_bytes(validate)
    return parser


def _only_one_stdin(inputs: Sequence[str | None]) -> None:
    if sum(1 for item in inputs if item == "-") > 1:
        raise _CliError("only one input may be '-' (stdin)")


def _emit(text: str, output: str | None) -> None:
    if output is not None:
        try:
            Path(output).write_text(text, encoding="utf-8")
        except OSError as exc:
            raise _CliError(f"{output}: {exc.strerror or exc}") from None
    else:
        sys.stdout.write(text)


def _check(args: argparse.Namespace) -> int:
    _only_one_stdin([args.request, args.response, args.rules])
    request = read_json(args.request, max_bytes=args.max_bytes)
    response = read_json(args.response, max_bytes=args.max_bytes)
    rules = read_json(args.rules, max_bytes=args.max_bytes) if args.rules else None
    case = CaseResult("", check_contract(request, response, rules))
    _emit(
        render_report(
            [case], args.format, args.fail_on, args.redact_all, single=True
        ),
        args.output,
    )
    return 1 if failed(case.findings, args.fail_on) else 0


def _manifest_cases(manifest: Any, source: str) -> list[dict[str, Any]]:
    """Validate the manifest shape strictly and return its cases.

    Unknown keys are an error, not a shrug: a misspelled ``"rules"`` that
    was silently ignored would check the case against the wrong contract
    and still look green.
    """

    if not isinstance(manifest, dict):
        raise _CliError(f"{source}: manifest must be a JSON object")
    unknown = sorted(set(manifest) - _MANIFEST_KEYS)
    if unknown:
        raise _CliError(f"{source}: unknown manifest key(s): {', '.join(unknown)}")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise _CliError(f"{source}: 'cases' must be a non-empty array")

    for number, case in enumerate(cases, 1):
        where = f"{source}: case {number}"
        if not isinstance(case, dict):
            raise _CliError(f"{where} must be an object")
        unknown = sorted(set(case) - _CASE_KEYS)
        if unknown:
            raise _CliError(f"{where} has unknown key(s): {', '.join(unknown)}")
        for key in ("request", "response"):
            if key not in case:
                raise _CliError(f"{where} needs a '{key}' path")
        for key in ("name", "request", "response", "rules"):
            if key in case and (not isinstance(case[key], str) or not case[key]):
                raise _CliError(f"{where}: '{key}' must be a non-empty string")
    return cases


def _case_path(value: str, base: Path) -> str:
    if value == "-":
        return value
    path = Path(value)
    return str(path if path.is_absolute() else base / path)


def _batch(args: argparse.Namespace) -> int:
    source = "<stdin>" if args.manifest == "-" else args.manifest
    manifest = read_json(args.manifest, max_bytes=args.max_bytes)
    cases = _manifest_cases(manifest, source)
    _only_one_stdin(
        [args.manifest]
        + [case.get(key) for case in cases for key in ("request", "response", "rules")]
    )
    # Paths belong to the manifest, not to wherever CI happened to cd.
    # A manifest from stdin has no directory, so the cwd is the base.
    base = Path.cwd() if args.manifest == "-" else Path(args.manifest).absolute().parent

    results: list[CaseResult] = []
    for number, case in enumerate(cases, 1):
        name = case.get("name") or (
            Path(case["response"]).name
            if case["response"] != "-" and Path(case["response"]).name
            else f"case-{number}"
        )
        try:
            request = read_json(_case_path(case["request"], base), max_bytes=args.max_bytes)
            response = read_json(
                _case_path(case["response"], base), max_bytes=args.max_bytes
            )
            rules = (
                read_json(_case_path(case["rules"], base), max_bytes=args.max_bytes)
                if case.get("rules")
                else None
            )
            findings = check_contract(request, response, rules)
        except ValueError as exc:  # input, rules, or a document limit
            raise _CliError(f"case {name!r}: {exc}") from None
        results.append(CaseResult(name, findings))

    _emit(
        render_report(results, args.format, args.fail_on, args.redact_all),
        args.output,
    )
    return 1 if any(failed(case.findings, args.fail_on) for case in results) else 0


def _init(args: argparse.Namespace) -> int:
    request = read_json(args.request, max_bytes=args.max_bytes)
    rules = make_rules(request, ignore=tuple(args.ignore))
    if not rules["fields"]:
        # Writing rules that validate would reject, and exiting 0, is the
        # quiet failure this tool exists to catch.
        raise _CliError("every field was ignored; there are no rules to write")
    _emit(dumps_json(rules, indent=2) + "\n", args.output)
    return 0


def _validate(args: argparse.Namespace) -> int:
    rules = read_json(args.rules, max_bytes=args.max_bytes)
    validate_rules(rules)
    fields = rules.get("fields") if isinstance(rules, dict) else None
    count = len(fields) if isinstance(fields, list) else 0
    print(f"OK: {count} field rule(s)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handlers = {
        "check": _check,
        "batch": _batch,
        "init": _init,
        "validate": _validate,
    }
    try:
        return handlers[args.command](args)
    except (ValueError, OSError, UnicodeError) as exc:
        # ValueError covers input and rules errors, _CliError, and the core's
        # own document limits (nesting, an oversized unordered_equals).
        print(f"field-echo: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
