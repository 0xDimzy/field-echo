"""Strict JSON reading and writing.

The standard library defaults are too forgiving for contract checks:
``json.loads`` accepts ``NaN`` and ``Infinity``, silently keeps the last
of duplicate object keys, and turns every fractional number into a binary
float, so ``0.1`` stops being the number that was in the file.  This module
is the one place field-echo crosses the JSON boundary, and it is strict in
both directions:

* numbers with a fraction or exponent become :class:`decimal.Decimal`,
  exactly as written, and so do integers too long for Python's ``int()``
  string limit (4300 digits) -- exact, instead of a traceback;
* ``NaN``/``Infinity``, duplicate keys, invalid UTF-8, oversized inputs
  and documents nested deeper than a limit are rejected;
* errors name the source and, where the parser knows it, the position,
  but never echo document content back -- an error message should be safe
  to paste into a CI log even when the document was not;
* :func:`dumps_json` writes a finite ``Decimal`` as a JSON number with
  its digits intact, never as a float and never as a string.
"""

from __future__ import annotations

import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO, TextIO

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_DEPTH = 100

# Deepest value dumps_json will write.  Well past anything read_json
# accepts, well short of the recursion limit, so a pathological Python
# object gets a ValueError instead of a RecursionError.
_MAX_DUMP_DEPTH = 400

# json.dumps(..., ensure_ascii=False) passes lone surrogates through raw,
# which then cannot be encoded as UTF-8.  Escape them back to \uXXXX so
# the output is always writable and still round-trips.
_SURROGATE = re.compile("[\ud800-\udfff]")


class InputError(ValueError):
    """Raised when an input document cannot be read or is not strict JSON."""


def parse_json(text: str, *, source: str = "<input>", max_depth: int = DEFAULT_MAX_DEPTH) -> Any:
    """Parse *text* as strict JSON.

    *max_depth* limits nested objects/arrays (a top-level scalar has depth
    0, ``{}`` depth 1, ``{"a": {}}`` depth 2).  The depth check walks the
    document iteratively, so it cannot itself run out of stack.
    """

    if max_depth < 0:
        raise ValueError("max_depth must not be negative")

    def reject_constant(_name: str) -> Any:
        raise InputError(f"{source}: NaN and Infinity are not valid JSON")

    def object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                # Deliberately not naming the key: it is document content.
                raise InputError(f"{source}: duplicate object key")
            result[key] = value
        return result

    def parse_int(digits: str) -> Any:
        # int() refuses over 4300 digits; Decimal keeps every digit and
        # still compares and renders as the integer that was in the file.
        return int(digits) if len(digits.lstrip("-")) <= 4300 else Decimal(digits)

    try:
        document = json.loads(
            text,
            parse_float=Decimal,
            parse_int=parse_int,
            parse_constant=reject_constant,
            object_pairs_hook=object_without_duplicates,
        )
    except json.JSONDecodeError as exc:
        # exc.msg describes the syntax problem only; the document itself
        # lives in exc.doc, which we do not include.
        raise InputError(
            f"{source}: invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from None
    except RecursionError:
        # The C parser recurses before we ever see the document.
        raise InputError(
            f"{source}: document is nested deeper than the limit of {max_depth}"
        ) from None

    _check_depth(document, source=source, max_depth=max_depth)
    return document


def _check_depth(document: Any, *, source: str, max_depth: int) -> None:
    stack: list[tuple[Any, int]] = [(document, 0)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, (dict, list)):
            depth += 1
            if depth > max_depth:
                raise InputError(
                    f"{source}: document is nested deeper than the limit of {max_depth}"
                )
            children = value.values() if isinstance(value, dict) else value
            stack.extend((child, depth) for child in children)


def read_json(
    path: str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    stdin: BinaryIO | TextIO | None = None,
) -> Any:
    """Read strict JSON from *path*, or from stdin when *path* is ``"-"``.

    At most *max_bytes* bytes are accepted; files are measured before they
    are read and the read itself is capped as well, so a file that grows
    in between cannot slip past the limit.  Decoding is strict UTF-8.
    Every failure becomes an :class:`InputError` a person can act on.
    """

    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    if path == "-":
        source = "<stdin>"
        stream: BinaryIO | TextIO = stdin if stdin is not None else (
            getattr(sys.stdin, "buffer", None) or sys.stdin
        )
        data = _read_capped(stream, max_bytes=max_bytes, source=source)
    else:
        source = path
        try:
            handle = Path(path).open("rb")
        except FileNotFoundError:
            raise InputError(f"{path}: no such file") from None
        except IsADirectoryError:
            raise InputError(f"{path}: is a directory, not a JSON file") from None
        except PermissionError:
            raise InputError(f"{path}: permission denied") from None
        except OSError as exc:
            raise InputError(f"{path}: {exc.strerror or exc}") from None
        with handle:
            try:
                size = handle.seek(0, 2)
                handle.seek(0)
            except OSError:
                size = None  # not seekable; the capped read still applies
            if size is not None and size > max_bytes:
                raise InputError(
                    f"{path}: file is {size} bytes, over the {max_bytes}-byte limit"
                )
            data = _read_capped(handle, max_bytes=max_bytes, source=source)

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{source}: not valid UTF-8 (byte {exc.start})") from None
    return parse_json(text, source=source, max_depth=max_depth)


def _read_capped(stream: BinaryIO | TextIO, *, max_bytes: int, source: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        # One byte more than the limit is enough to prove the input is
        # over it, without buffering an arbitrarily large stream.
        chunk = stream.read(min(65536, max_bytes + 1 - total))
        if not chunk:
            return b"".join(chunks)
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        total += len(chunk)
        if total > max_bytes:
            raise InputError(f"{source}: input is over the {max_bytes}-byte limit")
        chunks.append(chunk)


def dumps_json(value: Any, *, indent: int | None = 2) -> str:
    """Serialize *value* as JSON, keeping ``Decimal`` digits exact.

    Accepts finite :class:`~decimal.Decimal`, finite ``float``, ``int``,
    ``str``, ``bool``, ``None``, lists/tuples and dicts with string keys.
    Anything else -- non-finite numbers, non-string keys, sets, bytes,
    reference cycles, nesting past 400 levels -- raises
    :class:`ValueError` or :class:`TypeError` instead of being quietly
    coerced.  Within :func:`parse_json`'s own depth limit the result parses
    back to an equal value (tuples become lists, as in JSON itself).
    ``indent=None`` produces a single line.
    """

    if indent is not None and indent < 0:
        raise ValueError("indent must not be negative")
    return _dump(value, indent=indent, level=0, active=set())


def _quote(text: str) -> str:
    return _SURROGATE.sub(
        lambda match: "\\u%04x" % ord(match.group()),
        json.dumps(text, ensure_ascii=False),
    )


def _int_text(value: int) -> str:
    """``str(int)`` without Python's 4300-digit conversion limit."""

    if -10**4000 < value < 10**4000:
        return str(value)
    sign = "-" if value < 0 else ""
    value = abs(value)
    chunks = []
    while value:
        value, chunk = divmod(value, 10**1000)
        chunks.append(chunk)
    return sign + str(chunks[-1]) + "".join(
        f"{chunk:01000d}" for chunk in reversed(chunks[:-1])
    )


def _dump(value: Any, *, indent: int | None, level: int, active: set[int]) -> str:
    if level > _MAX_DUMP_DEPTH:
        raise ValueError(f"value is nested deeper than {_MAX_DUMP_DEPTH} levels")
    if value is None:
        return "null"
    if isinstance(value, bool):  # before int: bool is a subclass
        return "true" if value else "false"
    if isinstance(value, int):
        return _int_text(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("non-finite Decimal is not valid JSON")
        # str(Decimal) is a valid JSON number and preserves the digits,
        # including trailing zeros and exponents: 1.10, 1E+2, -0.0.
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite float is not valid JSON")
        return repr(value)
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, (list, tuple, dict)):
        if id(value) in active:
            raise ValueError("circular reference is not valid JSON")
        active.add(id(value))
        try:
            if isinstance(value, dict):
                items = []
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise TypeError(
                            f"JSON object keys must be strings, not {type(key).__name__}"
                        )
                    items.append(
                        f"{_quote(key)}: "
                        f"{_dump(item, indent=indent, level=level + 1, active=active)}"
                    )
                opening, closing = "{", "}"
            else:
                items = [
                    _dump(item, indent=indent, level=level + 1, active=active)
                    for item in value
                ]
                opening, closing = "[", "]"
        finally:
            active.discard(id(value))
        if not items:
            return opening + closing
        if indent is None:
            return opening + ", ".join(items) + closing
        inner = " " * (indent * (level + 1))
        outer = " " * (indent * level)
        body = ",\n".join(inner + item for item in items)
        return f"{opening}\n{body}\n{outer}{closing}"
    raise TypeError(f"{type(value).__name__} is not JSON-serializable here")
