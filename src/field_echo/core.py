"""Local request/response contract checks.

field-echo does not make network requests.  It compares JSON documents that
the caller already has, which makes it suitable for unit tests, CI fixtures,
and APIs you own or are authorised to test.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<missing>"


MISSING = _Missing()
CHECKS = {"equals", "number_equals", "present", "absent", "contains"}
SEVERITIES = {"error", "warning"}
NORMALIZERS = {"strip", "casefold"}
_PATH_TOKEN = re.compile(r"(?:^|\.)([^.\[\]]+)|\[(\d+)\]")


class RuleError(ValueError):
    """Raised when a rules document is malformed."""


@dataclass(frozen=True)
class Finding:
    code: str
    field: str
    request_path: str | None
    response_path: str
    severity: str
    message: str
    expected: Any = MISSING
    actual: Any = MISSING

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "field": self.field,
            "request_path": self.request_path,
            "response_path": self.response_path,
            "severity": self.severity,
            "message": self.message,
        }
        if self.expected is not MISSING:
            result["expected"] = self.expected
        if self.actual is not MISSING:
            result["actual"] = self.actual
        return result


def parse_path(path: str) -> tuple[str | int, ...]:
    """Parse ``agreement.items[0].id`` (an optional leading ``$`` is allowed).

    Keys containing dots or brackets are intentionally not supported; keeping
    the syntax small makes rules easy to review.
    """

    if not isinstance(path, str) or not path:
        raise RuleError("paths must be non-empty strings")
    if path == "$":
        return ()
    if path.startswith("$."):
        path = path[2:]
    elif path.startswith("$["):
        path = path[1:]

    parts: list[str | int] = []
    position = 0
    for match in _PATH_TOKEN.finditer(path):
        if match.start() != position:
            raise RuleError(f"invalid path: {path!r}")
        key, index = match.groups()
        parts.append(key if key is not None else int(index))
        position = match.end()
    if position != len(path) or not parts:
        raise RuleError(f"invalid path: {path!r}")
    return tuple(parts)


def get_path(document: Any, path: str) -> Any:
    """Return the value at *path*, or :data:`MISSING`."""

    current = document
    for part in parse_path(path):
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return MISSING
            current = current[part]
        else:
            if not isinstance(current, dict) or part not in current:
                return MISSING
            current = current[part]
    return current


def flatten(document: Any, prefix: str = "") -> list[tuple[str, Any]]:
    """Return leaf paths and values in document order."""

    if isinstance(document, dict) and document:
        leaves: list[tuple[str, Any]] = []
        for key, value in document.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            leaves.extend(flatten(value, path))
        return leaves
    if isinstance(document, list) and document:
        leaves = []
        for index, value in enumerate(document):
            leaves.extend(flatten(value, f"{prefix}[{index}]"))
        return leaves
    return [(prefix or "$", document)]


def _normalize(value: Any, normalizers: Iterable[str]) -> Any:
    names = tuple(normalizers)
    if isinstance(value, str):
        if "strip" in names:
            value = value.strip()
        if "casefold" in names:
            value = value.casefold()
        return value
    if isinstance(value, list):
        return [_normalize(item, names) for item in value]
    if isinstance(value, dict):
        return {key: _normalize(item, names) for key, item in value.items()}
    return value


def _strict_equal(left: Any, right: Any) -> bool:
    # bool is a subclass of int in Python, but true and 1 are different JSON.
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return Decimal(str(left)) == Decimal(str(right))
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _strict_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _strict_equal(left[key], right[key]) for key in left
        )
    return bool(left == right)


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def make_rules(request: Any, ignore: Iterable[str] = ()) -> dict[str, Any]:
    """Build same-path starter rules from a request document.

    This is a starting point, not a claim that every API should echo every
    field.  Delete server-generated or intentionally omitted fields and edit
    response paths where the API uses a different shape.
    """

    ignored = tuple(ignore)
    fields = []
    for path, _ in flatten(request):
        if any(path == item or path.startswith((f"{item}.", f"{item}[")) for item in ignored):
            continue
        fields.append(
            {"name": path, "request": path, "response": path, "check": "equals"}
        )
    return {"fields": fields}


def _validated_fields(rules: Any) -> list[dict[str, Any]]:
    if not isinstance(rules, dict) or not isinstance(rules.get("fields"), list):
        raise RuleError("rules must be an object with a 'fields' array")
    fields = rules["fields"]
    for number, field in enumerate(fields, 1):
        if not isinstance(field, dict):
            raise RuleError(f"field {number} must be an object")
        if "response" not in field:
            raise RuleError(f"field {number} needs a 'response' path")
        parse_path(field["response"])
        if field.get("request") is not None:
            parse_path(field["request"])
        check = field.get("check", "equals")
        if check not in CHECKS:
            raise RuleError(f"field {number} has unknown check {check!r}")
        if field.get("severity", "error") not in SEVERITIES:
            raise RuleError(f"field {number} has an unknown severity")
        normalizers = field.get("normalize", [])
        if not isinstance(normalizers, list) or not set(normalizers) <= NORMALIZERS:
            raise RuleError(f"field {number} has unknown normalizers")
        if check not in {"present", "absent"} and "request" not in field and "expected" not in field:
            raise RuleError(f"field {number} needs 'request' or 'expected'")
    return fields


def check_contract(
    request: Any, response: Any, rules: dict[str, Any] | None = None
) -> list[Finding]:
    """Check *response* against *request* and return all findings."""

    if rules is None:
        rules = make_rules(request)
    findings: list[Finding] = []

    for field in _validated_fields(rules):
        request_path = field.get("request")
        response_path = field["response"]
        name = str(field.get("name") or request_path or response_path)
        check = field.get("check", "equals")
        severity = field.get("severity", "error")
        actual = get_path(response, response_path)

        if "expected" in field:
            expected = field["expected"]
        elif request_path is not None:
            expected = get_path(request, request_path)
        else:
            expected = MISSING

        if expected is MISSING and check not in {"present", "absent"}:
            if field.get("required", True):
                findings.append(
                    Finding(
                        "request_missing", name, request_path, response_path,
                        severity, "the request does not contain the ruled field",
                    )
                )
            continue

        if check == "absent":
            if actual is not MISSING:
                findings.append(
                    Finding(
                        "unexpected", name, request_path, response_path, severity,
                        "the response contains a field the rules forbid",
                        actual=actual,
                    )
                )
            continue

        if actual is MISSING:
            findings.append(
                Finding(
                    "dropped", name, request_path, response_path, severity,
                    "the ruled field is missing from the response",
                    expected=expected,
                )
            )
            continue

        if check == "present":
            continue

        normalizers = field.get("normalize", [])
        wanted = _normalize(expected, normalizers)
        got = _normalize(actual, normalizers)
        passed: bool
        if check == "equals":
            passed = _strict_equal(wanted, got)
        elif check == "number_equals":
            wanted_number, got_number = _decimal(wanted), _decimal(got)
            passed = (
                wanted_number is not None
                and got_number is not None
                and wanted_number == got_number
            )
        else:  # contains
            if isinstance(got, list):
                passed = any(_strict_equal(wanted, item) for item in got)
            elif isinstance(got, dict):
                passed = isinstance(wanted, str) and wanted in got
            elif isinstance(got, str):
                passed = isinstance(wanted, str) and wanted in got
            else:
                passed = False

        if not passed:
            findings.append(
                Finding(
                    "changed", name, request_path, response_path, severity,
                    f"the response value does not satisfy '{check}'",
                    expected=expected, actual=actual,
                )
            )
    return findings
