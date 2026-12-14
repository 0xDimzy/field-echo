"""Local request/response contract checks.

field-echo does not make network requests.  It compares JSON documents that
the caller already has, which makes it suitable for unit tests, CI fixtures,
and APIs you own or are authorised to test.

Documents are ordinary Python values shaped like JSON: ``dict`` with string
keys, ``list``, ``str``, ``bool``, ``None`` and numbers (``int``, ``float`` or
:class:`decimal.Decimal`).  Floats are compared through ``Decimal(str(value))``
so ``0.1`` means the decimal a reader would expect; callers who need exact
JSON numbers should parse with ``json.loads(..., parse_float=Decimal)``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MIN_EMIN,
    ROUND_FLOOR,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    Underflow,
    localcontext,
)
from typing import Any, Iterable


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<missing>"


MISSING = _Missing()
CHECKS = {
    "equals",
    "number_equals",
    "present",
    "absent",
    "contains",
    "unordered_equals",
    "one_of",
    "type_is",
    "matches",
}
SEVERITIES = {"error", "warning"}
NORMALIZERS = {"strip", "casefold"}
COERCIONS = {"numeric_strings", "bool_strings"}
TYPE_NAMES = {"null", "boolean", "number", "integer", "string", "array", "object"}

#: Deepest nesting compared, normalised or flattened.  Anything deeper raises
#: ``ValueError`` instead of hitting Python's recursion limit with an unclear
#: error; this also terminates self-referential Python objects.
MAX_DEPTH = 200

#: Longest regular expression a ``matches`` rule may carry.
MAX_PATTERN_LENGTH = 500

#: Most items an ``unordered_equals`` check will pair up.  Pairing is a
#: bipartite matching over pairwise comparisons, so its cost grows faster
#: than the list; beyond this the check raises ``ValueError`` (CLI exit 2)
#: instead of hanging or running out of stack.
MAX_UNORDERED_ITEMS = 500

_TOP_KEYS = {"version", "name", "description", "$schema", "fields"}
_FIELD_KEYS = {
    "name",
    "request",
    "response",
    "expected",
    "check",
    "required",
    "severity",
    "normalize",
    "tolerance",
    "redact",
    "coerce",
}
_COERCE_CHECKS = {"equals", "unordered_equals", "one_of", "contains"}
_NUMERIC_STRING = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_SEVERITY_RANK = {"warning": 1, "error": 2}


class RuleError(ValueError):
    """Raised when a rules document or a path is malformed."""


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
    redact: bool = False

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


@dataclass(frozen=True)
class Match:
    """One value a path resolved to.

    ``path`` is concrete (no wildcards), ``captures`` holds the dict keys and
    list indexes the wildcards bound, in path order, and ``value`` is the
    value found there.
    """

    path: str
    captures: tuple[str | int, ...]
    value: Any


class ContractError(AssertionError):
    """Raised by :func:`assert_contract` when findings reach the threshold.

    ``findings`` holds only the findings at or above the threshold.  The
    message names fields and paths but never expected or actual values, so a
    failing test does not print a secret into a CI log.
    """

    def __init__(self, findings: Iterable[Finding], *, fail_on: str = "error") -> None:
        self.findings = list(findings)
        shown = "; ".join(
            f"[{item.severity}] {item.code} {item.field} (response: {item.response_path})"
            for item in self.findings[:5]
        )
        if len(self.findings) > 5:
            shown += f"; and {len(self.findings) - 5} more"
        super().__init__(
            f"{len(self.findings)} contract finding(s) at or above {fail_on!r}: {shown}"
        )


# --------------------------------------------------------------------------
# Paths
#
# Two syntaxes share one parsed form:
#
# * dot syntax -- ``items[0].id``, an optional leading ``$`` (``$``, ``$.a``,
#   ``$[0]``), and wildcards as a whole segment: ``*`` or ``[*]``.  Keys may
#   not contain ``.``, ``[`` or ``]``.
# * JSON Pointer (RFC 6901) -- anything starting with ``/``.  ``~1`` is ``/``
#   and ``~0`` is ``~``; ``*`` is a literal key here, never a wildcard.
#
# A parsed segment is ("key", str), ("index", int), ("wildcard", None) or
# ("pointer", str).  Pointer segments stay strings until they meet a node,
# because "0" is an index into a list but a key in a dict.  A concrete
# segment, once resolved, is just a ``str`` key or an ``int`` index.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _ParsedPath:
    raw: str
    segments: tuple[tuple[str, Any], ...]
    pointer: bool

    @property
    def wildcards(self) -> int:
        return sum(1 for kind, _ in self.segments if kind == "wildcard")


def _parse_pointer(path: str) -> _ParsedPath:
    segments = []
    for token in path[1:].split("/"):
        if re.search(r"~(?![01])", token):
            raise RuleError(f"invalid '~' escape in JSON Pointer: {path!r}")
        # RFC 6901 order: ~1 first, then ~0, so "~01" reads as "~1".
        segments.append(("pointer", token.replace("~1", "/").replace("~0", "~")))
    return _ParsedPath(path, tuple(segments), True)


def _index_digits(text: str) -> int | None:
    """A digit string as an int, or ``None`` when it is absurdly long.

    ``int()`` refuses strings over 4300 digits with a plain ``ValueError``;
    a path should get a ``RuleError`` or a plain miss, never a traceback.
    Leading zeros do not count towards the length.
    """

    stripped = text.lstrip("0") or "0"
    return int(stripped) if len(stripped) <= 4300 else None


def _parse_dot(path: str) -> _ParsedPath:
    rest = path
    if rest.startswith("$."):
        rest = rest[2:]
    elif rest.startswith("$["):
        rest = rest[1:]
    segments: list[tuple[str, Any]] = []
    position = 0
    need_segment = True  # true at the start and right after a dot
    while position < len(rest):
        char = rest[position]
        if char == "[":
            if need_segment and segments:
                raise RuleError(f"invalid path: {path!r}")
            end = rest.find("]", position)
            if end == -1:
                raise RuleError(f"invalid path: {path!r}")
            inside = rest[position + 1 : end]
            if inside == "*":
                segments.append(("wildcard", None))
            elif inside.isascii() and inside.isdigit():
                index = _index_digits(inside)
                if index is None:
                    raise RuleError(f"list index in path is too large: {path!r}")
                segments.append(("index", index))
            else:
                raise RuleError(f"invalid path: {path!r}")
            position = end + 1
            need_segment = False
        elif char == ".":
            if need_segment:
                raise RuleError(f"invalid path: {path!r}")
            position += 1
            need_segment = True
        else:
            if not need_segment:
                raise RuleError(f"invalid path: {path!r}")
            end = position
            while end < len(rest) and rest[end] not in ".[]":
                end += 1
            key = rest[position:end]
            if not key:
                raise RuleError(f"invalid path: {path!r}")
            segments.append(("wildcard", None) if key == "*" else ("key", key))
            position = end
            need_segment = False
    if need_segment or not segments:
        raise RuleError(f"invalid path: {path!r}")
    return _ParsedPath(path, tuple(segments), False)


def _parse_path(path: Any) -> _ParsedPath:
    if not isinstance(path, str) or not path:
        raise RuleError("paths must be non-empty strings")
    if path == "$":
        return _ParsedPath(path, (), False)
    if path.startswith("/"):
        return _parse_pointer(path)
    return _parse_dot(path)


def parse_path(path: str) -> tuple[str | int, ...]:
    """Parse a path into simple segments, mainly to check that it is valid.

    Wildcards come back as ``"*"`` and JSON Pointer segments as strings, so
    this is a summary; :func:`resolve_path` is the exact reader.
    """

    return tuple(
        "*" if kind == "wildcard" else value for kind, value in _parse_path(path).segments
    )


def _dot_safe(key: str) -> bool:
    # A key that would not read back as itself in dot syntax forces the whole
    # concrete path to be rendered as a JSON Pointer.
    return (
        bool(key)
        and key != "*"
        and not any(char in key for char in ".[]")
        and not key.startswith(("$", "/"))
    )


def _render_path(segments: Iterable[str | int], *, pointer: bool = False) -> str:
    concrete = tuple(segments)
    if not concrete:
        return "$"
    if pointer or any(isinstance(item, str) and not _dot_safe(item) for item in concrete):
        return "".join(
            "/" + (item.replace("~", "~0").replace("/", "~1") if isinstance(item, str) else str(item))
            for item in concrete
        )
    rendered = ""
    for item in concrete:
        if isinstance(item, int):
            rendered += f"[{item}]"
        else:
            rendered += f".{item}" if rendered else item
    return rendered


def _sorted_keys(node: dict) -> list[str]:
    keys = list(node)
    if not all(isinstance(key, str) for key in keys):
        raise ValueError("JSON object keys must be strings")
    return sorted(keys)


def _resolve(document: Any, parsed: _ParsedPath) -> list[Match]:
    # Iterative, so a long path never meets the recursion limit.  Each state
    # is (node, concrete segments, captures); order is preserved, which for
    # wildcards means sorted dict keys and ascending list indexes.
    states: list[tuple[Any, tuple[str | int, ...], tuple[str | int, ...]]] = [
        (document, (), ())
    ]
    for kind, value in parsed.segments:
        following: list[tuple[Any, tuple[str | int, ...], tuple[str | int, ...]]] = []
        for node, concrete, captures in states:
            if kind == "wildcard":
                if isinstance(node, dict):
                    children: Iterable[str | int] = _sorted_keys(node)
                elif isinstance(node, list):
                    children = range(len(node))
                else:
                    continue
                for child in children:
                    following.append(
                        (node[child], concrete + (child,), captures + (child,))
                    )
            elif kind == "pointer":
                if isinstance(node, dict):
                    if value in node:
                        following.append((node[value], concrete + (value,), captures))
                elif isinstance(node, list):
                    if value == "-" or (len(value) > 1 and value[0] == "0" and value.isdigit()):
                        raise RuleError(
                            f"{value!r} is not a valid array index in JSON Pointer "
                            f"{parsed.raw!r}"
                        )
                    if value.isascii() and value.isdigit():
                        index = _index_digits(value)
                        if index is not None and index < len(node):
                            following.append((node[index], concrete + (index,), captures))
            elif kind == "index":
                if isinstance(node, list) and value < len(node):
                    following.append((node[value], concrete + (value,), captures))
            else:  # key
                if isinstance(node, dict) and value in node:
                    following.append((node[value], concrete + (value,), captures))
        states = following
        if not states:
            break
    return [
        Match(
            # A concrete path is reported exactly as written; a wildcard
            # match is rendered from what it bound.
            parsed.raw if not parsed.wildcards else _render_path(concrete),
            captures,
            node,
        )
        for node, concrete, captures in states
    ]


def resolve_path(document: Any, path: str) -> list[Match]:
    """Resolve *path* against *document* and return every :class:`Match`.

    A concrete path that exists gives one match with no captures; a path that
    does not exist gives ``[]``.  Wildcards (dot syntax only) match every dict
    value in sorted-key order or every list element in index order.  A JSON
    Pointer segment that meets a list must be a plain index: ``-`` and leading
    zeros raise :class:`RuleError`, any other non-index simply does not exist.
    """

    return _resolve(document, _parse_path(path))


def get_path(document: Any, path: str) -> Any:
    """Return the value at a concrete *path*, or ``MISSING``.

    Wildcards raise :class:`RuleError`; use :func:`resolve_path` for those.
    """

    parsed = _parse_path(path)
    if parsed.wildcards:
        raise RuleError(f"get_path needs a concrete path, not a wildcard: {path!r}")
    matches = _resolve(document, parsed)
    return matches[0].value if matches else MISSING


def _leaves(document: Any, depth: int = 0) -> list[tuple[tuple[str | int, ...], Any]]:
    if depth > MAX_DEPTH:
        raise ValueError(f"document is nested deeper than {MAX_DEPTH} levels")
    if isinstance(document, dict) and document:
        leaves = []
        for key in document:
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be strings")
            leaves.extend(
                ((key,) + segments, value)
                for segments, value in _leaves(document[key], depth + 1)
            )
        return leaves
    if isinstance(document, list) and document:
        leaves = []
        for index, item in enumerate(document):
            leaves.extend(
                ((index,) + segments, value)
                for segments, value in _leaves(item, depth + 1)
            )
        return leaves
    return [((), document)]


def flatten(document: Any) -> list[tuple[str, Any]]:
    """Return leaf paths and values in document order.

    Leaves are scalars, ``None`` and empty dicts or lists.  A key that dot
    syntax cannot spell (``.[]``, empty, ``*``, leading ``$`` or ``/``) makes
    that leaf's whole path a JSON Pointer.
    """

    return [(_render_path(segments), value) for segments, value in _leaves(document)]


# --------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------


def _normalize(value: Any, normalizers: Iterable[str], depth: int = 0) -> Any:
    names = tuple(normalizers)
    if not names:
        return value
    if depth > MAX_DEPTH:
        raise ValueError(f"document is nested deeper than {MAX_DEPTH} levels")
    if isinstance(value, str):
        if "strip" in names:
            value = value.strip()
        if "casefold" in names:
            value = value.casefold()
        return value
    if isinstance(value, list):
        return [_normalize(item, names, depth + 1) for item in value]
    if isinstance(value, dict):
        # String values only: rewriting keys could merge two entries into one.
        return {key: _normalize(item, names, depth + 1) for key, item in value.items()}
    return value


def _number(value: Any) -> Decimal | None:
    """A finite number as an exact Decimal, or ``None``.  Bools are not numbers."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, float):
        return Decimal(str(value)) if math.isfinite(value) else None
    return None


def _numeric_string(value: Any, *, strip: bool = False) -> Decimal | None:
    if not isinstance(value, str):
        return None
    text = value.strip() if strip else value
    if not _NUMERIC_STRING.fullmatch(text):
        return None
    try:
        result = Decimal(text)
    except InvalidOperation:  # pragma: no cover - the regex already gated it
        return None
    return result if result.is_finite() else None


def _decimal(value: Any) -> Decimal | None:
    """A number or a numeric string (surrounding space allowed), or ``None``."""

    number = _number(value)
    return number if number is not None else _numeric_string(value, strip=True)


def _strict_equal(
    left: Any, right: Any, coerce: frozenset[str] = frozenset(), depth: int = 0
) -> bool:
    if depth > MAX_DEPTH:
        raise ValueError(f"document is nested deeper than {MAX_DEPTH} levels")
    # bool is a subclass of int in Python, but true and 1 are different JSON.
    if isinstance(left, bool) or isinstance(right, bool):
        if isinstance(left, bool) and isinstance(right, bool):
            return left == right
        if "bool_strings" in coerce:
            boolean, other = (left, right) if isinstance(left, bool) else (right, left)
            # Exact lowercase only; add "casefold"/"strip" to normalize for more.
            return other in ("true", "false") and (other == "true") == boolean
        return False
    left_number, right_number = _number(left), _number(right)
    if left_number is not None or right_number is not None:
        if left_number is not None and right_number is not None:
            return left_number == right_number
        if "numeric_strings" in coerce:
            # The string must be exactly numeric: " 1 " needs normalize strip.
            wanted = left_number if left_number is not None else _numeric_string(left)
            got = right_number if right_number is not None else _numeric_string(right)
            return wanted is not None and got is not None and wanted == got
        return False
    if isinstance(left, (int, float, Decimal)) or isinstance(right, (int, float, Decimal)):
        return False  # a non-finite number is never equal to anything
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _strict_equal(a, b, coerce, depth + 1) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        if not all(isinstance(key, str) for key in (*left, *right)):
            # {1: ...} == {True: ...} in Python; neither is a JSON object.
            raise ValueError("JSON object keys must be strings")
        return left.keys() == right.keys() and all(
            _strict_equal(left[key], right[key], coerce, depth + 1) for key in left
        )
    return bool(left == right)


def _unordered_equal(left: list, right: list, coerce: frozenset[str]) -> bool:
    if len(left) != len(right):
        return False
    if len(left) > MAX_UNORDERED_ITEMS:
        raise ValueError(
            f"'unordered_equals' pairs at most {MAX_UNORDERED_ITEMS} items, "
            f"not {len(left)}; rule a smaller field or compare in order"
        )
    # Bipartite matching, not a greedy pass: with coercion equality is not
    # transitive ("1" == 1 == "1.0", but "1" != "1.0"), so greedy can strand
    # an element that a perfect pairing would have placed.
    candidates = [
        [index for index, item in enumerate(right) if _strict_equal(wanted, item, coerce, 1)]
        for wanted in left
    ]
    owner: dict[int, int] = {}

    def place(row: int, seen: set[int]) -> bool:
        for index in candidates[row]:
            if index in seen:
                continue
            seen.add(index)
            if index not in owner or place(owner[index], seen):
                owner[index] = row
                return True
        return False

    return all(place(row, set()) for row in range(len(left)))


def _within_tolerance(wanted: Decimal, got: Decimal, tolerance: Decimal) -> bool:
    if wanted == got:
        return True
    # Decimal subtraction rounds its result to the context precision, and
    # no fixed precision is safe: 1e100 - (-1) rounds back to 1e100 at any
    # ordinary precision, which would call a difference of 1e100 + 1
    # "within" a tolerance of 1e100.  Round the (non-negative) difference
    # *down* at a precision that can spell the tolerance exactly instead.
    # The tolerance is then on the rounding grid, so a floored difference
    # below it proves the true difference is below it too, one above it
    # proves the opposite, and one exactly on it is within tolerance only
    # when the subtraction was exact.  Precision grows only with the
    # tolerance's own digits, never with the operands' exponent gap.
    high, low = max(wanted, got), min(wanted, got)
    with localcontext() as context:
        context.prec = max(28, len(tolerance.as_tuple().digits) + 2)
        context.rounding = ROUND_FLOOR
        context.Emax = MAX_EMAX
        context.Emin = MIN_EMIN
        context.clamp = 0
        for signal in (Overflow, Underflow, Inexact):
            context.traps[signal] = False
        context.clear_flags()  # localcontext inherits the caller's flags
        difference = context.subtract(high, low)
        inexact = context.flags[Inexact]
    if difference > tolerance:
        return False
    if difference == tolerance:
        return not inexact
    return True

def _type_matches(name: str, value: Any) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    if name == "number":
        return _number(value) is not None
    # integer: a real int, or an integral Decimal (JSON 1.0 read with
    # parse_float=Decimal).  A Python float is never an integer here.
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return (
        isinstance(value, Decimal)
        and value.is_finite()
        and value == value.to_integral_value()
    )


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------


def _label(number: int, field: dict[str, Any]) -> str:
    name = field.get("name")
    return f"field {number} ({name!r})" if isinstance(name, str) and name else f"field {number}"


def _names(value: Any, allowed: set[str], what: str, label: str) -> list[str]:
    if (
        not isinstance(value, list)
        or not all(isinstance(item, str) for item in value)
        or not set(value) <= allowed
    ):
        raise RuleError(f"{label} has unknown {what}; allowed: {sorted(allowed)}")
    if len(set(value)) != len(value):
        raise RuleError(f"{label} repeats a {what[:-1]}")
    return value


def _validated_fields(rules: Any) -> list[dict[str, Any]]:
    if not isinstance(rules, dict):
        raise RuleError("rules must be an object with a 'fields' array")
    unknown = sorted(str(key) for key in rules if key not in _TOP_KEYS)
    if unknown:
        raise RuleError(f"rules have unknown key(s) {unknown}; allowed: {sorted(_TOP_KEYS)}")
    if "version" in rules and not (type(rules["version"]) is int and rules["version"] == 1):
        raise RuleError("rules 'version' must be 1")
    for key in ("name", "description", "$schema"):
        if key in rules and not isinstance(rules[key], str):
            raise RuleError(f"rules {key!r} must be a string")
    fields = rules.get("fields")
    if not isinstance(fields, list):
        raise RuleError("rules must be an object with a 'fields' array")
    if not fields:
        raise RuleError("rules 'fields' is empty; rule at least one field")

    for number, field in enumerate(fields, 1):
        if not isinstance(field, dict):
            raise RuleError(f"field {number} must be an object")
        label = _label(number, field)
        unknown = sorted(str(key) for key in field if key not in _FIELD_KEYS)
        if unknown:
            raise RuleError(
                f"{label} has unknown key(s) {unknown}; allowed: {sorted(_FIELD_KEYS)}"
            )
        if "name" in field and not (isinstance(field["name"], str) and field["name"].strip()):
            raise RuleError(f"{label} 'name' must be a non-empty string")
        if "response" not in field:
            raise RuleError(f"{label} needs a 'response' path")
        response = _parse_path(field["response"])
        request = _parse_path(field["request"]) if "request" in field else None
        if request is not None and "expected" in field:
            raise RuleError(f"{label} has both 'request' and 'expected'; keep one")
        if request is not None and request.wildcards and response.wildcards != request.wildcards:
            raise RuleError(
                f"{label} has {request.wildcards} wildcard(s) in 'request' but "
                f"{response.wildcards} in 'response'; they must match"
            )

        check = field.get("check", "equals")
        if not isinstance(check, str) or check not in CHECKS:
            raise RuleError(f"{label} has unknown check {check!r}")
        severity = field.get("severity", "error")
        if not isinstance(severity, str) or severity not in SEVERITIES:
            raise RuleError(f"{label} has an unknown severity {severity!r}")
        for key in ("required", "redact"):
            if key in field and not isinstance(field[key], bool):
                raise RuleError(f"{label} {key!r} must be true or false")
        if "normalize" in field:
            _names(field["normalize"], NORMALIZERS, "normalizers", label)
        if "coerce" in field:
            _names(field["coerce"], COERCIONS, "coercions", label)
        if "tolerance" in field:
            if check != "number_equals":
                raise RuleError(f"{label} 'tolerance' only applies to 'number_equals'")
            tolerance = _decimal(field["tolerance"])
            if tolerance is None or tolerance < 0:
                raise RuleError(
                    f"{label} 'tolerance' must be a finite number or numeric string, 0 or more"
                )

        if "coerce" in field and check not in _COERCE_CHECKS:
            # Silently ignoring it would be the misspelled-option failure
            # unknown keys are rejected for.
            raise RuleError(
                f"{label} 'coerce' only applies to {sorted(_COERCE_CHECKS)}, "
                f"not '{check}'"
            )
        if check in {"present", "absent"}:
            if "expected" in field:
                raise RuleError(f"{label} '{check}' takes no 'expected' value")
            for key in ("tolerance", "normalize"):
                if key in field:
                    raise RuleError(f"{label} '{check}' takes no {key!r}")
        elif check in {"type_is", "matches"}:
            if request is not None:
                raise RuleError(f"{label} '{check}' takes 'expected', not a 'request' path")
            if "expected" not in field:
                raise RuleError(f"{label} '{check}' needs 'expected'")
            if check == "type_is" and "normalize" in field:
                raise RuleError(f"{label} 'type_is' takes no 'normalize'")
            if check == "type_is" and not (
                isinstance(field["expected"], str) and field["expected"] in TYPE_NAMES
            ):
                raise RuleError(
                    f"{label} 'type_is' expected must be one of {sorted(TYPE_NAMES)}"
                )
            if check == "matches":
                pattern = field["expected"]
                if not isinstance(pattern, str) or len(pattern) > MAX_PATTERN_LENGTH:
                    raise RuleError(
                        f"{label} 'matches' expected must be a regex string of at most "
                        f"{MAX_PATTERN_LENGTH} characters"
                    )
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise RuleError(f"{label} 'matches' regex does not compile: {exc}") from exc
        else:
            if request is None and "expected" not in field:
                raise RuleError(f"{label} needs 'request' or 'expected'")
            if check in {"one_of", "unordered_equals"} and "expected" in field:
                if not isinstance(field["expected"], list):
                    raise RuleError(f"{label} '{check}' expected must be an array")
    return fields


def validate_rules(rules: Any) -> None:
    """Check a rules document and raise :class:`RuleError` if it is malformed.

    Unknown keys, a ``version`` other than 1, empty ``fields``, ``request``
    together with ``expected``, mismatched wildcard counts, a ``tolerance``
    outside ``number_equals`` and unusable ``type_is``/``matches`` values are
    all rejected here, with the field number (and name) in the message.
    """

    _validated_fields(rules)


def make_rules(request: Any, ignore: Iterable[str] = ()) -> dict[str, Any]:
    """Build same-path starter rules from a request document.

    This is a starting point, not a claim that every API should echo every
    field.  Delete server-generated or intentionally omitted fields and edit
    response paths where the API uses a different shape.

    ``ignore`` paths drop a leaf when they equal it or name one of its
    parents, in either syntax; a wildcard in an ignore path covers one
    segment.  Keys dot syntax cannot spell produce a JSON Pointer path.
    Ignoring everything yields an empty ``fields`` array, which
    :func:`validate_rules` then rejects.
    """

    ignored = [_parse_path(item) for item in ignore]

    def is_ignored(segments: tuple[str | int, ...]) -> bool:
        for parsed in ignored:
            if len(parsed.segments) > len(segments):
                continue
            for (kind, value), concrete in zip(parsed.segments, segments):
                if kind == "wildcard":
                    continue
                if kind == "pointer":
                    if isinstance(concrete, int):
                        if not (
                            value.isascii()
                            and value.isdigit()
                            and _index_digits(value) == concrete
                        ):
                            break
                    elif value != concrete:
                        break
                elif type(value) is not type(concrete) or value != concrete:
                    break
            else:
                return True
        return False

    fields = []
    for segments, _ in _leaves(request):
        if is_ignored(segments):
            continue
        path = _render_path(segments)
        fields.append({"name": path, "request": path, "response": path, "check": "equals"})
    return {"version": 1, "fields": fields}


# --------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------


def _passes(field: dict[str, Any], check: str, expected: Any, actual: Any) -> bool:
    normalizers = field.get("normalize", [])
    coerce = frozenset(field.get("coerce", [])) if check in _COERCE_CHECKS else frozenset()
    if check == "type_is":
        return _type_matches(expected, actual)
    if check == "matches":
        # The pattern is the rule author's text, so only the actual value is
        # normalised, and the whole string must match.
        got = _normalize(actual, normalizers)
        return isinstance(got, str) and re.fullmatch(expected, got) is not None

    wanted = _normalize(expected, normalizers)
    got = _normalize(actual, normalizers)
    if check == "equals":
        return _strict_equal(wanted, got, coerce)
    if check == "number_equals":
        wanted_number, got_number = _decimal(wanted), _decimal(got)
        if wanted_number is None or got_number is None:
            return False
        tolerance = _decimal(field["tolerance"]) if "tolerance" in field else Decimal(0)
        return _within_tolerance(wanted_number, got_number, tolerance)
    if check == "unordered_equals":
        return (
            isinstance(wanted, list)
            and isinstance(got, list)
            and _unordered_equal(wanted, got, coerce)
        )
    if check == "one_of":
        return isinstance(wanted, list) and any(
            _strict_equal(item, got, coerce, 1) for item in wanted
        )
    # contains; coercion reaches list members, not dict keys or substrings
    if isinstance(got, list):
        return any(_strict_equal(wanted, item, coerce, 1) for item in got)
    if isinstance(got, dict):
        return isinstance(wanted, str) and wanted in got
    if isinstance(got, str):
        return isinstance(wanted, str) and wanted in got
    return False


def _substituted(parsed: _ParsedPath, captures: tuple[str | int, ...]) -> str:
    """The concrete response path a request match should have had."""

    remaining = iter(captures)
    concrete: list[str | int] = []
    for kind, value in parsed.segments:
        concrete.append(next(remaining) if kind == "wildcard" else value)
    return _render_path(concrete, pointer=parsed.pointer)


def check_contract(
    request: Any, response: Any, rules: dict[str, Any] | None = None
) -> list[Finding]:
    """Check *response* against *request* and return all findings.

    Wildcards pair up by what they captured: a request wildcard needs the
    same number of response wildcards, each request match is checked against
    the response match with identical captures, and a missing partner is
    ``dropped`` at the concrete path it should have had.  Response matches
    with no request partner are not findings.  A literal or concrete request
    value is checked against every response wildcard match, and no match at
    all is ``dropped`` (``absent`` excepted).  ``present`` without a request
    path needs at least one match; ``absent`` reports every response match as
    ``unexpected`` and ignores the request side entirely.  ``required: false``
    skips a rule whose request field is missing; otherwise that is
    ``request_missing``.

    ``normalize`` rewrites string values recursively before comparing, never
    dict keys; for ``matches`` it rewrites the actual value only, and
    ``type_is`` rejects it.  ``coerce`` is only accepted for ``equals``,
    ``unordered_equals``, ``one_of`` and ``contains`` (where it reaches list
    members, not dict keys or substrings).
    """

    if rules is None:
        rules = make_rules(request)
    findings: list[Finding] = []

    for field in _validated_fields(rules):
        request_path = field.get("request")
        response_path = field["response"]
        name = str(field.get("name") or request_path or response_path)
        check = field.get("check", "equals")
        severity = field.get("severity", "error")
        redact = field.get("redact", False)
        parsed_response = _parse_path(response_path)
        parsed_request = _parse_path(request_path) if request_path is not None else None

        def finding(
            code: str,
            message: str,
            *,
            request_at: str | None = request_path,
            response_at: str = response_path,
            expected: Any = MISSING,
            actual: Any = MISSING,
        ) -> None:
            findings.append(
                Finding(
                    code, name, request_at, response_at, severity, message,
                    expected=expected, actual=actual, redact=redact,
                )
            )

        if check == "absent":
            for match in _resolve(response, parsed_response):
                finding(
                    "unexpected",
                    "the response contains a field the rules forbid",
                    response_at=match.path,
                    actual=match.value,
                )
            continue

        # Work out the (request path, expected value, captures) rows to check.
        # captures is None when the value applies to every response match.
        rows: list[tuple[str | None, Any, tuple[str | int, ...] | None]]
        if "expected" in field:
            rows = [(None, field["expected"], None)]
        elif parsed_request is None:  # present, with nothing to compare
            rows = [(None, MISSING, None)]
        else:
            request_matches = _resolve(request, parsed_request)
            if not request_matches:
                if field.get("required", True):
                    finding(
                        "request_missing", "the request does not contain the ruled field"
                    )
                continue
            if parsed_request.wildcards:
                rows = [(m.path, m.value, m.captures) for m in request_matches]
            else:
                rows = [(request_matches[0].path, request_matches[0].value, None)]

        response_matches = _resolve(response, parsed_response)
        for request_at, expected, captures in rows:
            if captures is None:
                partners = response_matches
                missing_at = response_path
            else:
                partners = [m for m in response_matches if m.captures == captures]
                missing_at = _substituted(parsed_response, captures)
            if not partners:
                finding(
                    "dropped",
                    "the ruled field is missing from the response",
                    request_at=request_at,
                    response_at=missing_at,
                    expected=expected,
                )
                continue
            if check == "present":
                continue
            for match in partners:
                if not _passes(field, check, expected, match.value):
                    finding(
                        "changed",
                        f"the response value does not satisfy '{check}'",
                        request_at=request_at,
                        response_at=match.path,
                        expected=expected,
                        actual=match.value,
                    )
    return findings


def assert_contract(
    request: Any,
    response: Any,
    rules: dict[str, Any] | None = None,
    fail_on: str = "error",
) -> list[Finding]:
    """Return every finding, or raise :class:`ContractError` at *fail_on*.

    ``fail_on`` is ``"error"``, ``"warning"`` or ``"never"``; anything else is
    a ``ValueError``.  Findings below the threshold are returned, not raised.
    """

    if not isinstance(fail_on, str) or fail_on not in {"error", "warning", "never"}:
        raise ValueError("fail_on must be 'error', 'warning' or 'never'")
    findings = check_contract(request, response, rules)
    if fail_on != "never":
        failing = [
            item for item in findings if _SEVERITY_RANK[item.severity] >= _SEVERITY_RANK[fail_on]
        ]
        if failing:
            raise ContractError(failing, fail_on=fail_on)
    return findings
