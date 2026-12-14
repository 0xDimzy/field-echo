"""Report rendering: text, JSON, JUnit XML and SARIF.

All four formats go through the same redaction step, so a value hidden in
the terminal output is also hidden in the file a CI job uploads.  A
finding's expected/actual values are replaced with ``"<redacted>"`` when
the rule asked for it (``finding.redact``), when the caller asked for
everything to be redacted, or when the field name or either path looks
sensitive (password, token, api key, ...).  Sensitive keys nested inside
an otherwise ordinary object value are redacted too -- ruling on a whole
``user`` object should not print the password inside it.  Redaction covers
values only: field names, paths, case names and object keys are reported as
written, so a secret must not be spelled in any of those.

Nothing here invents locations.  field-echo compares documents, not source
files, so the SARIF report uses logical locations (the response path) and
never a made-up file or line number.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Iterable, Sequence

from .core import Finding
from .jsonio import dumps_json

FAIL_ON_CHOICES = ("error", "warning", "never")
REDACTED = "<redacted>"

# Deliberately broad: "token" also matches "tokenizer".  Hiding a harmless
# value costs a re-run with a narrower rule; printing a credential into a
# CI log costs a rotation.
_SENSITIVE = re.compile(
    r"(password|passwd|secret|token|authorization|api[\s_-]?key"
    r"|private[\s_-]?key|cookie|credential|session)",
    re.IGNORECASE,
)

# Characters XML 1.0 cannot represent at all, not even as a reference.
_XML_INVALID = re.compile(
    "[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)

_RULE_DESCRIPTIONS = {
    "dropped": "A ruled field is missing from the response",
    "changed": "A ruled field does not satisfy its check",
    "unexpected": "The response contains a field the rules forbid",
    "request_missing": "The request does not contain the ruled field",
}

_INFORMATION_URI = "https://github.com/0xDimzy/field-echo"
_SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"


def _version() -> str:
    # Imported here, not at module level: field_echo/__init__ defines
    # __version__, and this module must stay importable whatever order
    # the package wires its submodules up in.
    from field_echo import __version__

    return __version__


@dataclass
class CaseResult:
    """The findings for one request/response pair.

    An empty *name* means the single unnamed case of ``field-echo check``;
    batch cases always carry a name.
    """

    name: str
    findings: list[Finding] = dataclass_field(default_factory=list)

    def ok(self, fail_on: str = "error") -> bool:
        return not failed(self.findings, fail_on)


def failed(findings: Iterable[Finding], fail_on: str) -> bool:
    """Whether *findings* reach the *fail_on* threshold.

    ``"error"`` fails on errors only, ``"warning"`` on any finding, and
    ``"never"`` reports without failing (for a first, observe-only run).
    """

    if fail_on not in FAIL_ON_CHOICES:
        raise ValueError(f"fail_on must be one of {FAIL_ON_CHOICES}, not {fail_on!r}")
    if fail_on == "never":
        return False
    findings = list(findings)
    if fail_on == "warning":
        return bool(findings)
    return any(finding.severity == "error" for finding in findings)


def _sensitive(finding: Finding) -> bool:
    label = " ".join(
        str(part)
        for part in (finding.field, finding.request_path, finding.response_path)
        if part
    )
    return bool(_SENSITIVE.search(label))


def _redact_nested(value: Any, active: set[int] | None = None) -> Any:
    if not isinstance(value, (dict, list, tuple)):
        return value
    active = set() if active is None else active
    if id(value) in active:
        # A cycle cannot come from JSON, but an API caller can hand one to
        # an absent/present finding; say so instead of recursing forever.
        raise ValueError("circular reference is not valid JSON")
    active.add(id(value))
    try:
        if isinstance(value, dict):
            return {
                key: REDACTED
                if _SENSITIVE.search(str(key))
                else _redact_nested(item, active)
                for key, item in value.items()
            }
        return [_redact_nested(item, active) for item in value]
    finally:
        active.discard(id(value))


def _display(finding: Finding, redact_all: bool) -> dict[str, Any]:
    """The finding as a plain dict, with redaction applied.  Every format
    renders from this, never from the finding itself."""

    result = finding.to_dict()
    hide = redact_all or finding.redact or _sensitive(finding)
    for key in ("expected", "actual"):
        if key in result:
            result[key] = REDACTED if hide else _redact_nested(result[key])
    return result


def _case_name(case: CaseResult, number: int) -> str:
    return case.name or f"case-{number}"


def _headline(findings: Sequence[Finding], fail_on: str) -> str:
    if failed(findings, fail_on):
        return "FAIL"
    if findings and all(finding.severity == "warning" for finding in findings):
        return "PASS WITH WARNINGS"
    if findings:  # errors, but the threshold said not to fail on them
        return "PASS WITH FINDINGS"
    return "PASS"


def _finding_lines(shown: dict[str, Any]) -> list[str]:
    lines = [
        f"- [{shown['severity']}] {shown['code']} {shown['field']}: "
        f"{shown['message']} (response: {shown['response_path']})"
    ]
    for key in ("expected", "actual"):
        if key in shown:
            lines.append(f"  {key}: {dumps_json(shown[key], indent=None)}")
    return lines


def render_text(cases: Sequence[CaseResult], fail_on: str, redact_all: bool = False) -> str:
    """Human-readable report.

    One unnamed case keeps the original single-check shape; named cases
    get a heading each and a summary line at the end.
    """

    if len(cases) == 1 and not cases[0].name:
        case = cases[0]
        if not case.findings:
            return "PASS: every ruled field is present and unchanged\n"
        lines = [
            f"{_headline(case.findings, fail_on)}: {len(case.findings)} finding(s)"
        ]
        for finding in case.findings:
            lines.extend(_finding_lines(_display(finding, redact_all)))
        return "\n".join(lines) + "\n"

    blocks: list[str] = []
    for number, case in enumerate(cases, 1):
        name = _case_name(case, number)
        if not case.findings:
            blocks.append(f"{name}: PASS")
            continue
        lines = [
            f"{name}: {_headline(case.findings, fail_on)} "
            f"({len(case.findings)} finding(s))"
        ]
        for finding in case.findings:
            lines.extend(_finding_lines(_display(finding, redact_all)))
        blocks.append("\n".join(lines))

    every = [finding for case in cases for finding in case.findings]
    errors = sum(1 for finding in every if finding.severity == "error")
    passed = sum(1 for case in cases if case.ok(fail_on))
    blocks.append(
        f"Summary: {passed}/{len(cases)} case(s) passed, "
        f"{len(every)} finding(s) ({errors} error(s), {len(every) - errors} warning(s))"
    )
    return "\n\n".join(blocks) + "\n"


def render_json(
    cases: Sequence[CaseResult],
    fail_on: str,
    redact_all: bool = False,
    *,
    single: bool = False,
) -> str:
    """JSON report.  ``single=True`` keeps the original
    ``{"ok": ..., "findings": [...]}`` shape; otherwise findings are
    grouped under their case.  Decimal values keep their exact digits."""

    if single:
        if len(cases) != 1:
            raise ValueError("a single-case report needs exactly one case")
        case = cases[0]
        document: dict[str, Any] = {
            "ok": case.ok(fail_on),
            "findings": [_display(finding, redact_all) for finding in case.findings],
        }
    else:
        document = {
            "ok": all(case.ok(fail_on) for case in cases),
            "cases": [
                {
                    "name": _case_name(case, number),
                    "ok": case.ok(fail_on),
                    "findings": [
                        _display(finding, redact_all) for finding in case.findings
                    ],
                }
                for number, case in enumerate(cases, 1)
            ],
        }
    return dumps_json(document, indent=2) + "\n"


def _xml(text: str) -> str:
    return _XML_INVALID.sub("\ufffd", text)


def _detail_lines(shown: dict[str, Any]) -> str:
    lines = [
        f"severity: {shown['severity']}",
        f"field: {shown['field']}",
    ]
    if shown.get("request_path"):
        lines.append(f"request: {shown['request_path']}")
    lines.append(f"response: {shown['response_path']}")
    for key in ("expected", "actual"):
        if key in shown:
            lines.append(f"{key}: {dumps_json(shown[key], indent=None)}")
    return "\n".join(lines)


def render_junit(cases: Sequence[CaseResult], fail_on: str, redact_all: bool = False) -> str:
    """JUnit XML for CI test reporters.

    One testcase per finding, plus one passing testcase for a clean case
    (several ``<failure>`` elements in one testcase is where reporters
    start disagreeing).  A finding below the *fail_on* threshold is a
    passing testcase with the detail in ``<system-out>``, so the XML and
    the exit code never tell different stories.
    """

    suite = ET.Element("testsuite", {"name": "field-echo", "errors": "0", "skipped": "0"})
    tests = failures = 0
    used: set[tuple[str, str]] = set()

    def testcase(classname: str, name: str) -> ET.Element:
        # Reporters merge testcases that share a name.  Track the names
        # actually emitted: counting originals alone lets a finding whose
        # own name ends in " (2)" collide with a renamed duplicate.
        candidate, seen = name, 1
        while (classname, candidate) in used:
            seen += 1
            candidate = f"{name} ({seen})"
        name = candidate
        used.add((classname, name))
        return ET.SubElement(
            suite, "testcase", {"classname": _xml(classname), "name": _xml(name)}
        )

    for case in cases:
        classname = case.name or "field-echo"
        if not case.findings:
            testcase(classname, "contract")
            tests += 1
            continue
        for finding in case.findings:
            shown = _display(finding, redact_all)
            element = testcase(
                classname,
                f"{finding.code}: {finding.field} ({finding.response_path})",
            )
            tests += 1
            if failed([finding], fail_on):
                failures += 1
                detail = ET.SubElement(
                    element,
                    "failure",
                    {"message": _xml(finding.message), "type": _xml(finding.code)},
                )
            else:
                detail = ET.SubElement(element, "system-out")
            detail.text = _xml(_detail_lines(shown))

    suite.set("tests", str(tests))
    suite.set("failures", str(failures))
    root = ET.Element(
        "testsuites",
        {"tests": str(tests), "failures": str(failures), "errors": "0", "skipped": "0"},
    )
    root.append(suite)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8") + "\n"


def render_sarif(cases: Sequence[CaseResult], fail_on: str, redact_all: bool = False) -> str:
    """SARIF 2.1.0, minimal but structurally complete.

    *fail_on* does not filter results: SARIF consumers apply their own
    policy to ``level``, and the exit code is where field-echo applies
    its threshold.  Locations are logical (the response path) because a
    JSON document has no honest file/line to point at.
    """

    if fail_on not in FAIL_ON_CHOICES:
        raise ValueError(f"fail_on must be one of {FAIL_ON_CHOICES}, not {fail_on!r}")

    codes = sorted({finding.code for case in cases for finding in case.findings})
    rules = [
        {
            "id": code,
            "shortDescription": {
                "text": _RULE_DESCRIPTIONS.get(code, f"field-echo finding: {code}")
            },
        }
        for code in codes
    ]

    results: list[dict[str, Any]] = []
    for number, case in enumerate(cases, 1):
        for finding in case.findings:
            shown = _display(finding, redact_all)
            properties: dict[str, Any] = {}
            if case.name:
                properties["case"] = _case_name(case, number)
            properties.update({
                "field": finding.field,
                "code": finding.code,
                "requestPath": finding.request_path,
                "responsePath": finding.response_path,
            })
            for key in ("expected", "actual"):
                if key in shown:
                    properties[key] = shown[key]
            results.append(
                {
                    "ruleId": finding.code,
                    "level": "error" if finding.severity == "error" else "warning",
                    "message": {
                        "text": f"{finding.field}: {finding.message} "
                        f"(response: {finding.response_path})"
                    },
                    "locations": [
                        {
                            "logicalLocations": [
                                {
                                    "name": finding.response_path,
                                    "fullyQualifiedName": finding.response_path,
                                    "kind": "member",
                                }
                            ]
                        }
                    ],
                    "properties": properties,
                }
            )

    document = {
        "$schema": _SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "field-echo",
                        "version": _version(),
                        "informationUri": _INFORMATION_URI,
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }
    return dumps_json(document, indent=2) + "\n"


RENDERERS = ("text", "json", "junit", "sarif")


def render_report(
    cases: Sequence[CaseResult],
    report_format: str,
    fail_on: str,
    redact_all: bool = False,
    *,
    single: bool = False,
) -> str:
    if report_format == "text":
        return render_text(cases, fail_on, redact_all)
    if report_format == "json":
        return render_json(cases, fail_on, redact_all, single=single)
    if report_format == "junit":
        return render_junit(cases, fail_on, redact_all)
    if report_format == "sarif":
        return render_sarif(cases, fail_on, redact_all)
    raise ValueError(f"unknown report format: {report_format!r}")
