"""pytest fixture for field-echo.

Registered through the ``pytest11`` entry point, so installing field-echo
is enough -- no ``conftest.py`` wiring:

.. code-block:: python

    def test_plan_echoes_the_request(assert_field_echo):
        request = {"approver": "user-42", "limit": 10}
        response = client.post("/plans", json=request).json()
        assert_field_echo(request, response)

The fixture returns a function
``(request, response, rules=None, fail_on="error")`` that returns the
findings, or raises ``ContractError`` (an ``AssertionError`` whose
``findings`` attribute holds those at or over the threshold) -- the same
check the CLI runs.  Documents are plain Python values as decoded
from JSON; field-echo itself makes no network requests.

pytest is not a dependency of field-echo.  This module is only loaded by
pytest, but it stays importable without it so the fixture's logic can be
tested as a plain function.
"""

from __future__ import annotations

from typing import Any, Callable

from .core import assert_contract

try:
    import pytest
except ModuleNotFoundError:  # pragma: no cover - exercised by absence
    pytest = None  # type: ignore[assignment]


def _checker() -> Callable[..., Any]:
    def assert_field_echo(
        request: Any,
        response: Any,
        rules: dict[str, Any] | None = None,
        fail_on: str = "error",
    ) -> Any:
        """Fail the test if *response* dropped or changed a ruled field."""
        return assert_contract(request, response, rules, fail_on=fail_on)

    return assert_field_echo


if pytest is not None:

    @pytest.fixture
    def assert_field_echo() -> Callable[..., Any]:
        """Return the field-echo assertion function (see module docs)."""
        return _checker()
