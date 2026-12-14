"""Command-line interface for field-echo."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from .core import Finding, RuleError, check_contract, make_rules

_SENSITIVE = re.compile(
    r"(password|passwd|secret|token|authorization|api[_-]?key|private[_-]?key|cookie)",
    re.IGNORECASE,
)


def _read_json(name: str) -> Any:
    text = sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")
    return json.loads(text)


def _display(finding: Finding, redact_all: bool) -> dict[str, Any]:
    result = finding.to_dict()
    label = " ".join(
        str(part) for part in (finding.field, finding.request_path, finding.response_path)
    )
    if redact_all or _SENSITIVE.search(label):
        for key in ("expected", "actual"):
            if key in result:
                result[key] = "<redacted>"
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="field-echo",
        description="Detect ruled JSON fields that a response dropped or changed. "
        "Local files only; no network requests are made.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="check a response against a request")
    check.add_argument("request", help="request JSON file, or - for stdin")
    check.add_argument("response", help="response JSON file")
    check.add_argument("--rules", help="rules JSON; omitted means same-path leaves")
    check.add_argument("--format", choices=("text", "json"), default="text")
    check.add_argument(
        "--fail-on", choices=("error", "warning"), default="error",
        help="lowest severity that makes the exit code 1",
    )
    check.add_argument(
        "--redact-all", action="store_true",
        help="redact every expected/actual value (sensitive names are always redacted)",
    )

    init = commands.add_parser("init", help="print starter rules from a request")
    init.add_argument("request", help="request JSON file, or - for stdin")
    init.add_argument("--ignore", action="append", default=[], metavar="PATH")
    init.add_argument("--output", help="write rules here instead of stdout")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            rendered = json.dumps(
                make_rules(_read_json(args.request), args.ignore), indent=2
            ) + "\n"
            if args.output:
                Path(args.output).write_text(rendered, encoding="utf-8")
            else:
                sys.stdout.write(rendered)
            return 0

        request = _read_json(args.request)
        response = _read_json(args.response)
        rules = _read_json(args.rules) if args.rules else None
        findings = check_contract(request, response, rules)
    except (OSError, UnicodeError, json.JSONDecodeError, RuleError) as exc:
        print(f"field-echo: {exc}", file=sys.stderr)
        return 2

    failed = bool(findings) if args.fail_on == "warning" else any(
        finding.severity == "error" for finding in findings
    )
    shown = [_display(finding, args.redact_all) for finding in findings]

    if args.format == "json":
        print(json.dumps({"ok": not failed, "findings": shown}, indent=2))
    elif not findings:
        print("PASS: every ruled field is present and unchanged")
    else:
        print(f"{'FAIL' if failed else 'PASS WITH WARNINGS'}: {len(findings)} finding(s)")
        for finding in shown:
            print(
                f"- [{finding['severity']}] {finding['code']} {finding['field']}: "
                f"{finding['message']} (response: {finding['response_path']})"
            )
            for key in ("expected", "actual"):
                if key in finding:
                    print(f"  {key}: {json.dumps(finding[key], ensure_ascii=False)}")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
